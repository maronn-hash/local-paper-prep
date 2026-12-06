from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import logging

from .dashboard import build_dashboard
from .extract import extract_pdf
from .jobs import build_handoff
from .network import Client
from .sources import discover
from .store import Store, atomic_write, write_json, now, run_lock
from .cancellation import check_cancelled
from .timing import stage, timing_run, timed_items

def process_item(item, source, config, store, client, force=False):
    with stage("download", item.title):
        if item.content is not None:
            content = item.content
        elif item.local_path:
            if item.local_path.stat().st_size > config["max_download_mb"] * 1024 * 1024:
                raise ValueError("PDFサイズの上限を超えました")
            content = item.local_path.read_bytes()
        else:
            content = client.get(item.url)
    if not content.lstrip().startswith(b"%PDF-"):
        raise ValueError("取得結果がPDFではありません（HTMLやログインページの可能性があります）")
    if len(content) > config["max_download_mb"] * 1024 * 1024:
        raise ValueError("PDFサイズの上限を超えました")
    sha = hashlib.sha256(content).hexdigest()
    doc_id = hashlib.sha256((item.source_id + "\0" + item.key).encode()).hexdigest()[:24]
    store.observe(doc_id, item, sha)
    previous = store.version(doc_id, sha)
    directory = store.root / "documents" / doc_id / sha
    if previous and previous["status"] != "error" and not force:
        expected = ["original.pdf", "document.json", "llm_requests.jsonl", "metadata.json", "aggregate_request.json"]
        if all((directory / name).is_file() for name in expected):
            return "unchanged"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "llm_status.json").unlink(missing_ok=True)
    atomic_write(directory / "original.pdf", content)
    metadata = {"schema_version": "1.0", "document_id": doc_id, "sha256": sha,
                "source_id": item.source_id, "logical_key": item.key, "title": item.title,
                "source_url": item.url, "published_at": item.published, "updated_at": item.updated,
                "retrieved_at": now(), "kind": item.kind, "source_metadata": item.metadata,
                "translation_status": "not_started", "summary_status": "not_started",
                "extraction_settings": {k: config[k] for k in ["ocr", "ocr_languages", "ocr_dpi", "max_chars"]}}
    try:
        document = extract_pdf(directory / "original.pdf", directory, config, source.get("columns", 1))
        document["document_id"] = doc_id
        document["version_sha256"] = sha
        chunks, jobs, aggregate, review = build_handoff(document, metadata, config["max_chars"])
        status = "needs_review" if review else "ready"
        metadata.update(language_hint=document["language_hint"], page_count=document["page_count"],
                        warnings=document["warnings"], chunk_count=len(chunks), preprocessing_status=status)
        if any(c.get("oversized") for c in chunks):
            metadata["warnings"].append("oversized_table_requires_model_context_check")
        write_json(directory / "document.json", document)
        write_json(directory / "chunks.json", chunks)
        write_json(directory / "aggregate_request.json", aggregate)
        atomic_write(directory / "llm_requests.jsonl", "".join(json.dumps(j, ensure_ascii=False) + "\n" for j in jobs))
        markdown = f"# {item.title}\n\n翻訳・要約は未実行です。以下は抽出した原文です。\n\n"
        for page in document["pages"]:
            markdown += f"## PDF page {page['page']}\n\n{page['text']}\n\n"
            for table in page["tables"]:
                markdown += f"- 表 {table['id']}: [{table['csv_path']}]({table['csv_path']})\n"
        atomic_write(directory / "extracted.md", markdown)
        write_json(directory / "metadata.json", metadata)
        store.save_version(doc_id, sha, status, directory, metadata)
        return status
    except Exception as exc:
        metadata.update(preprocessing_status="error", error=str(exc))
        write_json(directory / "metadata.json", metadata)
        # Failed reprocessing must not leave old requests looking runnable.
        for name in ["llm_requests.jsonl", "aggregate_request.json"]:
            (directory / name).unlink(missing_ok=True)
        store.save_version(doc_id, sha, "error", directory, metadata, str(exc))
        raise

def run(config, force=False):
    root = config["data_dir"]
    with run_lock(root), timing_run(root, "run" if config.get("llm", {}).get("enabled") else "prepare") as timing:
        store = Store(root)
        client = Client(config.copy())
        result = {"ready": 0, "needs_review": 0, "unchanged": 0, "errors": 0, "sources": []}
        try:
            for source in config["sources"]:
                check_cancelled()
                if not source.get("enabled", True):
                    continue
                started = now()
                success = True
                seen = set()
                try:
                    for item in timed_items(discover(source, config, client, store.checkpoint(source["id"])), source["id"]):
                        check_cancelled()
                        if item.key in seen:
                            continue
                        seen.add(item.key)
                        try:
                            with stage("prepare", item.title):
                                status = process_item(item, source, config, store, client, force)
                            result[status] += 1
                            logging.info("%s %s: %s", source["id"], status, item.title)
                        except Exception as exc:
                            success = False
                            result["errors"] += 1
                            store.event(source["id"], "error", f"{item.url}: {exc}")
                            logging.error("%s: %s", item.title, exc)
                except Exception as exc:
                    success = False
                    result["errors"] += 1
                    store.event(source["id"], "error", exc)
                    logging.error("取得元 %s: %s", source["id"], exc)
                if success:
                    store.mark_success(source["id"], started)
                result["sources"].append({"id": source["id"], "success": success, "items": len(seen)})
            if config.get("llm", {}).get("enabled", False):
                check_cancelled()
                from .summarize import summarize_store
                result["llm"] = summarize_store(store, config, force)
                result["errors"] += result["llm"]["errors"]
            write_json(root / "last_run.json", result | {"finished_at": now()})
            with stage("report"):
                build_dashboard(store)
            timing.data["errors"] = result["errors"]
            return result
        finally:
            store.close()
