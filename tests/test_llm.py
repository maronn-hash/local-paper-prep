"""HTTP contract/integration tests; responses here are mock data, never real translations."""
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import json
import tempfile
import threading
import unittest

from paperprep.config import DEFAULTS, LLM_DEFAULTS
from paperprep.jobs import FIELDS
from paperprep.ollama_client import OllamaClient, LLMError, LLMRuntimeError, LLMResponseError
from paperprep.sources import Item
from paperprep.store import Store, write_json
from paperprep.summarize import (summarize_store, summarize_facts, validate_unit, validate_reduction,
    make_units, UNIT_SCHEMA, UNIT_SYSTEM, reduce_schema)

class MockOllama(BaseHTTPRequestHandler):
    calls = Counter()
    mode = "normal"
    fail_unit = None
    model_digest = "local-weight-digest"
    bodies = []

    def log_message(self, *args):
        pass

    def reply(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        entry = {"name": "qwen3:8b", "digest": self.model_digest, "size": 5000000000}
        if self.mode == "cloud":
            entry["remote_host"] = "https://ollama.com"
        self.reply({"models": [] if self.mode == "missing" else [entry]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            self.reply({"capabilities": ["completion", "thinking"], "model_info": {"qwen3.context_length": 32768}})
            return
        data = json.loads(body["messages"][-1]["content"])
        type(self).bodies.append(body)
        key = data.get("unit_id", "reduce")
        type(self).calls[key] += 1
        if self.mode in {"crash", "crash_json"}:
            self.reply({"error": "llama-server process has terminated: exit status 0xe06d7363: NTSTATUS 0xe06d7363"},
                       500 if self.mode == "crash" else 200)
            return
        if self.fail_unit == key:
            self.reply({"error": "temporary failure"}, 500)
            return
        if data.get("task") == "health_check":
            value = {"ok": self.mode != "bad_health"}
        elif "source_text" in data:
            value = {"translation_ja": "日本語訳（テストの固定応答）：" + data["source_text"],
                "facts": [{"text_ja": "資料に記載された対象範囲についての説明です。", "source_quote": data["source_text"][:200]}],
                "uncertainties": []}
            if self.mode == "wrong_quote":
                value["facts"][0]["source_quote"] = "THIS DOES NOT EXIST IN SOURCE"
            if self.mode == "wrong_number":
                value["translation_ja"] += " 999999"
            if self.mode == "wrong_fact_number":
                value["facts"][0]["text_ja"] = "売上高は121でした。"
            if self.mode == "bad_schema":
                del value["facts"]
        else:
            value = {"items": [{"section": data["sections"][0], "text_ja": "資料の要点を整理した結果です。",
                                 "evidence_ids": data["items"][0]["evidence_ids"][:1]}]}
            if self.mode == "bad_reference":
                value["items"][0]["evidence_ids"] = ["does-not-exist"]
        self.reply({"message": {"content": json.dumps(value, ensure_ascii=False)},
                    "done": True, "done_reason": "length" if self.mode == "truncated" else "stop",
                    "prompt_eval_count": 1000})

class LLMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockOllama)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        MockOllama.mode, MockOllama.fail_unit = "normal", None
        MockOllama.calls = Counter()
        MockOllama.bodies = []
        MockOllama.model_digest = "local-weight-digest"
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root)
        self.config = DEFAULTS | {"data_dir": self.root, "llm": LLM_DEFAULTS | {
            "base_url": self.url, "retries": 0, "timeout_seconds": 5, "unit_chars": 500}}
        self.docdir = self.root / "documents" / "testdoc" / "testsha"
        self.docdir.mkdir(parents=True)
        self.metadata = {"title": "Integration test", "kind": "paper", "document_id": "testdoc", "sha256": "testsha"}
        self.document = {"pages": [{"page": 1, "text": "This is a fictional original source for testing. " * 35,
                                    "tables": [], "warnings": []}], "warnings": []}
        write_json(self.docdir / "metadata.json", self.metadata)
        write_json(self.docdir / "document.json", self.document)
        self.store.observe("testdoc", Item("test", "testdoc", "Integration test", "https://example.com/test.pdf", "paper"), "testsha")
        self.store.save_version("testdoc", "testsha", "ready", self.docdir, self.metadata)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def state(self):
        return json.loads((self.docdir / "llm_status.json").read_text())

    def test_end_to_end_http_generates_linked_report_and_reuses_cache(self):
        result = summarize_store(self.store, self.config)
        self.assertEqual(result["completed"], 1, result)
        state = self.state()
        report = self.docdir / state["report_path"]
        self.assertTrue(report.is_file())
        self.assertIn("原文と日本語訳", report.read_text())
        self.assertTrue((report.parent / "translation_ja.md").is_file())
        self.assertEqual(state["completed_units"], state["total_units"])
        calls = MockOllama.calls.copy()
        self.assertEqual(summarize_store(self.store, self.config)["completed"], 1)
        self.assertEqual(calls, MockOllama.calls)

    def test_resume_after_second_unit_fails(self):
        MockOllama.fail_unit = "u00002"
        self.assertEqual(summarize_store(self.store, self.config)["errors"], 1)
        self.assertEqual(self.state()["state"], "error")
        self.assertEqual(self.state()["completed_units"], 1)
        self.assertEqual(MockOllama.calls["u00001"], 1)
        MockOllama.fail_unit = None
        self.assertEqual(summarize_store(self.store, self.config)["completed"], 1)
        self.assertEqual(MockOllama.calls["u00001"], 1)
        self.assertEqual(MockOllama.calls["u00002"], 2)

    def test_changed_model_digest_invalidates_cache(self):
        summarize_store(self.store, self.config)
        old = self.state()["run_id"]
        MockOllama.model_digest = "new-local-weights"
        summarize_store(self.store, self.config)
        self.assertNotEqual(old, self.state()["run_id"])
        self.assertEqual(MockOllama.calls["u00001"], 2)

    def test_changed_input_invalidates_cache(self):
        summarize_store(self.store, self.config)
        old = self.state()["run_id"]
        self.document["pages"][0]["text"] += " Additional evidence."
        write_json(self.docdir / "document.json", self.document)
        summarize_store(self.store, self.config)
        self.assertNotEqual(old, self.state()["run_id"])

    def test_truncated_output_is_not_completed(self):
        MockOllama.mode = "truncated"
        self.assertEqual(summarize_store(self.store, self.config)["errors"], 1)
        self.assertEqual(self.state()["state"], "error")
        self.assertFalse(list(self.docdir.rglob("report.html")))

    def test_quote_number_schema_validation_failure(self):
        for mode in ["wrong_quote", "wrong_number", "bad_schema"]:
            MockOllama.mode = mode
            self.assertEqual(summarize_store(self.store, self.config)["errors"], 1, mode)
            self.assertFalse(list(self.docdir.rglob("report.html")))

    def test_bad_summary_reference_is_rejected(self):
        MockOllama.mode = "bad_reference"
        self.assertEqual(summarize_store(self.store, self.config)["errors"], 1)
        self.assertFalse(list(self.docdir.rglob("report.html")))

    def test_missing_and_cloud_models_rejected_before_inference(self):
        for mode in ["missing", "cloud"]:
            MockOllama.mode = mode
            with self.assertRaises(LLMError):
                OllamaClient(self.config["llm"]).check()
        self.assertEqual(sum(MockOllama.calls.values()), 0)

    def test_remote_url_rejected(self):
        for url in ["https://ollama.com", "http://192.168.1.1:11434", "http://127.0.0.1:11434/redirect", "http://user@localhost:11434"]:
            with self.assertRaises(LLMError):
                OllamaClient(self.config["llm"] | {"base_url": url})

    def test_input_budget_checked_before_generation(self):
        client = OllamaClient(self.config["llm"])
        client.check()
        with self.assertRaises(LLMError):
            client.generate(UNIT_SYSTEM, {"source_text": "x" * 100000}, UNIT_SCHEMA, lambda v: None)
        self.assertFalse(MockOllama.calls)

    def test_hierarchical_summary_retains_only_known_evidence_ids(self):
        client = OllamaClient(self.config["llm"])
        client.check()
        facts, evidence = [], {}
        for i in range(60):
            key = f"fact-{i}"
            evidence[key] = {"source_quote": "An original source passage containing specific context. " * 3, "page": 1}
            facts.append({"text_ja": "根拠に基づく要点です。" * 4, "section": FIELDS["paper"][0], "evidence_ids": [key]})
        out = summarize_facts(facts, evidence, FIELDS["paper"], self.root, client, False)
        self.assertGreater(MockOllama.calls["reduce"], 1)
        self.assertTrue(all(set(x["evidence_ids"]) <= set(evidence) for x in out))

    def test_table_split_preserves_rows_and_headers(self):
        rows = [["Metric", "Value"]] + [["Revenue for test row " + str(i), str(i * 100)] for i in range(20)]
        document = {"pages": [{"page": 1, "text": "", "tables": [{"id": "table", "rows": rows}]}]}
        units = make_units(document, self.config["llm"])
        reconstructed = [rows[0]]
        for unit in units:
            chunk_rows = json.loads(unit["source_text"])
            self.assertEqual(chunk_rows[0], rows[0])
            reconstructed.extend(chunk_rows[1:])
        self.assertEqual(rows, reconstructed)

    def test_empty_document_fails_and_warning_is_propagated(self):
        with self.assertRaises(LLMError):
            make_units({"pages": []}, self.config["llm"])
        self.document["warnings"] = ["p1: contains_images_or_charts_not_interpreted"]
        write_json(self.docdir / "document.json", self.document)
        self.assertEqual(summarize_store(self.store, self.config)["completed_with_warnings"], 1)
        self.assertIn("contains_images", " ".join(self.state()["warnings"]))

    def test_corrupt_cache_regenerates_instead_of_using_bad_result(self):
        summarize_store(self.store, self.config)
        path = self.docdir / "llm" / self.state()["run_id"] / "u00001.json"
        cached = json.loads(path.read_text())
        cached["result"] = {"not": "valid"}
        write_json(path, cached)
        self.assertEqual(summarize_store(self.store, self.config)["completed"], 1)
        self.assertEqual(MockOllama.calls["u00001"], 2)

    def test_failed_new_run_does_not_show_old_report_as_current(self):
        summarize_store(self.store, self.config)
        MockOllama.model_digest = "changed"
        MockOllama.mode = "wrong_quote"
        self.assertEqual(summarize_store(self.store, self.config)["errors"], 1)
        self.assertNotIn("report_path", self.state())
        self.assertEqual(len(list(self.docdir.rglob("report.html"))), 1)  # Old result retained privately.

    def test_fact_numeric_value_must_be_in_quoted_source(self):
        unit = {"source_text": "Revenue was 120 million."}
        value = {"translation_ja": "売上高は120 millionでした。", "facts": [{"text_ja": "売上高は121でした。", "source_quote": unit["source_text"]}], "uncertainties": []}
        with self.assertRaises(ValueError):
            validate_unit(value, unit)

    def test_full_pipeline_from_demo_pdfs_to_reports(self):
        from paperprep.config import load_config
        from paperprep.pipeline import run
        config = load_config(Path(__file__).resolve().parents[1] / "config.demo.yaml")
        config["data_dir"] = self.root / "full_pipeline"
        config["llm"] = self.config["llm"]
        result = run(config)
        self.assertEqual(result["errors"], 0, result)
        self.assertEqual(result["llm"]["completed"], 2)
        self.assertEqual(len(list(config["data_dir"].rglob("report.html"))), 2)
        index = (config["data_dir"] / "index.html").read_text()
        self.assertIn("日本語訳・要約を読む", index)
        from paperprep.timing import read_timing
        timing = read_timing(config["data_dir"])
        self.assertEqual(timing["state"], "completed")
        for key in ("discover", "download", "extract", "prepare", "connect", "translate", "summarize", "report"):
            self.assertGreater(timing["stages"][key]["calls"], 0, key)
        self.assertAlmostEqual(sum(s["seconds"] for s in timing["stages"].values()), timing["elapsed_seconds"])
        from paperprep.summarize import summarize_only
        again = summarize_only(config)
        self.assertEqual(again["errors"], 0)
        timing = read_timing(config["data_dir"])
        self.assertGreater(timing["stages"]["translate"]["cache_hits"], 0)
        self.assertGreater(timing["stages"]["summarize"]["cache_hits"], 0)
        self.assertEqual(timing["stages"]["extract"]["calls"], 0)

    def test_validation_retry_includes_feedback_and_recovers(self):
        client = OllamaClient(self.config["llm"] | {"retries": 1})
        client.check()
        original_request = client.request
        requests = []
        def flaky(endpoint, body=None, timeout=None):
            if endpoint == "/api/chat":
                requests.append(body)
                if len(requests) == 1:
                    return {"done": True, "done_reason": "stop", "message": {"content": '{}'}}
            return original_request(endpoint, body, timeout)
        unit = {"unit_id": "retry-unit", "page": 1, "kind": "text", "source_text": "This is an original English statement for a retry test."}
        with patch.object(client, "request", flaky), patch("paperprep.ollama_client.time.sleep"):
            value = client.generate(UNIT_SYSTEM, unit, UNIT_SCHEMA, lambda v: validate_unit(v, unit))
        self.assertIn("translation_ja", value)
        self.assertEqual(len(requests), 2)
        self.assertIn("前回の検証エラー", requests[1]["messages"][0]["content"])

    def test_numeric_validation_handles_dates_and_negative_signs(self):
        from paperprep.summarize import numbers
        self.assertEqual(numbers("2026-11-30"), numbers("2026年11月30日"))
        self.assertEqual(numbers("−１２０"), numbers("-120"))
        self.assertNotEqual(numbers("-120"), numbers("120"))

    def test_numeric_feedback_identifies_bad_fact_and_quote_numbers(self):
        unit = {"source_text": "売上高は120百万円でした。"}
        value = {"translation_ja": unit["source_text"], "facts": [
            {"text_ja": "売上高は121百万円でした。", "source_quote": unit["source_text"]}], "uncertainties": []}
        with self.assertRaises(ValueError) as raised:
            validate_unit(value, unit)
        message = str(raised.exception)
        for expected in ("facts[0]", "引用にない数値=[121]", "引用内=[120]", "換算・計算"):
            self.assertIn(expected, message)
        value["facts"][0]["text_ja"] = unit["source_text"]
        validate_unit(value, unit)

    def test_numeric_retry_supplies_specific_feedback_and_preserves_source(self):
        client = OllamaClient(self.config["llm"] | {"retries": 1})
        client.check()
        unit = {"source_text": "売上高は120百万円でした。"}
        requests = []
        def respond(endpoint, body=None, timeout=None):
            requests.append(body)
            value = {"translation_ja": unit["source_text"], "facts": [
                {"text_ja": "売上高は121百万円でした。" if len(requests) == 1 else unit["source_text"],
                 "source_quote": unit["source_text"]}], "uncertainties": []}
            return {"done": True, "done_reason": "stop", "message": {"content": json.dumps(value)}}
        with patch.object(client, "request", side_effect=respond), patch("paperprep.ollama_client.time.sleep"):
            result = client.generate(UNIT_SYSTEM, unit, UNIT_SCHEMA, lambda v: validate_unit(v, unit))
        self.assertEqual(len(requests), 2)
        self.assertIn("引用にない数値=[121]", requests[1]["messages"][0]["content"])
        self.assertIn("引用内=[120]", requests[1]["messages"][0]["content"])
        self.assertEqual(requests[0]["messages"][-1], requests[1]["messages"][-1])
        validate_unit(result, unit)

    def test_no_room_for_retry_feedback_does_not_repeat_identical_request(self):
        client = OllamaClient(self.config["llm"] | {"retries": 2})
        client.check()
        data, schema = {"source_text": "source"}, {"type": "object"}
        client.config["input_budget_bytes"] = len(json.dumps(client.messages("instruction", data, schema), ensure_ascii=False).encode())
        response = {"done": True, "done_reason": "stop", "message": {"content": '{}'}}
        with patch.object(client, "request", return_value=response) as request, patch("paperprep.ollama_client.time.sleep"):
            with self.assertRaisesRegex(LLMResponseError, "修正指示を追加する入力容量が不足"):
                client.generate("instruction", data, schema, lambda v: (_ for _ in ()).throw(ValueError("数字が違います")))
        self.assertEqual(request.call_count, 1)

    def test_rejected_numbers_save_page_and_output_but_not_report(self):
        MockOllama.mode = "wrong_fact_number"
        result = summarize_store(self.store, self.config)
        self.assertEqual(result["errors"], 1)
        self.assertIn("PDF p.1 / u00001", self.state()["error"])
        files = list(self.docdir.rglob("u00001.error.json"))
        self.assertEqual(len(files), 1)
        detail = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(detail["state"], "rejected")
        self.assertEqual(detail["input"]["page"], 1)
        self.assertIn("121", detail["rejected_response"]["facts"][0]["text_ja"])
        self.assertFalse(list(self.docdir.rglob("report.html")))
        self.assertFalse(list(self.docdir.rglob("u00001.json")))
        MockOllama.mode = "normal"
        self.assertEqual(summarize_store(self.store, self.config)["completed"], 1)
        self.assertFalse(files[0].exists())

    def test_diagnostic_write_failure_preserves_original_numeric_error(self):
        from paperprep.summarize import cached_call
        client = OllamaClient(self.config["llm"])
        client.identity = {"model": "test", "digest": "test"}
        error = LLMResponseError("要点の数値が根拠引用に存在しません", {"facts": []})
        with patch.object(client, "generate", side_effect=error), patch("paperprep.summarize.write_json", side_effect=OSError("locked")):
            with self.assertRaisesRegex(LLMError, "要点の数値が根拠引用に存在しません"):
                cached_call(self.root / "failed.json", client, "system", {"page": 7, "unit_id": "u7"}, {}, lambda v: None)

    def test_doctor_runs_inference_with_selected_cpu_options(self):
        client = OllamaClient(self.config["llm"] | {"num_gpu": 0, "num_ctx": 8192, "num_predict": 2048})
        self.assertEqual(client.smoke_test()["inference"], "ok")
        body = MockOllama.bodies[-1]
        self.assertEqual(body["options"]["num_gpu"], 0)
        self.assertEqual(body["options"]["num_ctx"], 8192)
        self.assertFalse(body["think"])

    def test_auto_gpu_selection_is_not_overridden(self):
        OllamaClient(self.config["llm"]).smoke_test()
        self.assertNotIn("num_gpu", MockOllama.bodies[-1]["options"])

    def test_crash_stops_without_prompt_retries_for_http_and_json_errors(self):
        for mode in ("crash", "crash_json"):
            MockOllama.mode = mode
            MockOllama.bodies = []
            client = OllamaClient(self.config["llm"] | {"retries": 2})
            with patch("paperprep.ollama_client.time.sleep") as sleep:
                with self.assertRaisesRegex(LLMRuntimeError, "異常終了.*0xe06d7363"):
                    client.smoke_test()
            self.assertEqual(len(MockOllama.bodies), 1)
            sleep.assert_not_called()

    def test_invalid_or_truncated_health_response_is_not_success(self):
        for mode in ("bad_health", "truncated"):
            MockOllama.mode = mode
            with self.assertRaises(LLMError):
                OllamaClient(self.config["llm"]).smoke_test()

    def test_cpu_crash_message_does_not_loop_back_to_same_recovery(self):
        MockOllama.mode = "crash"
        with self.assertRaisesRegex(LLMRuntimeError, "CPU設定でも失敗"):
            OllamaClient(self.config["llm"] | {"num_gpu": 0}).smoke_test()

    def test_crash_is_saved_as_error_without_completed_report(self):
        MockOllama.mode = "crash"
        self.config["llm"]["retries"] = 2
        self.assertEqual(summarize_store(self.store, self.config)["errors"], 1)
        self.assertEqual(self.state()["state"], "error")
        self.assertIn("異常終了", self.state()["error"])
        self.assertEqual(len(MockOllama.bodies), 1)
        self.assertFalse(list(self.docdir.rglob("report.html")))

if __name__ == "__main__":
    unittest.main()
