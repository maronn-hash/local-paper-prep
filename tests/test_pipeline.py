from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import io
import json
import os
import tempfile
import threading
import unittest

from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
from reportlab.lib import colors

from paperprep.config import DEFAULTS, load_config
from paperprep.extract import language_hint
from paperprep.jobs import split_text, build_handoff
from paperprep.network import Client
from paperprep.pipeline import run
from paperprep.sources import feed_entries, discover
from paperprep.store import Store, run_lock

ROOT = Path(__file__).resolve().parents[1]

def make_pdf(text="Original English research document. Revenue increased to 120 million.", table=False, blank=False):
    out = io.BytesIO()
    c = canvas.Canvas(out)
    if not blank:
        c.drawString(50, 750, text)
    if table:
        t = Table([["Metric", "FY2025", "FY2026"], ["Sales (JPY million)", "100", "120"]], colWidths=130)
        t.setStyle(TableStyle([("GRID", (0,0),(-1,-1),1,colors.black)]))
        t.wrapOn(c,400,300)
        t.drawOn(c,50,500)
    c.showPage()
    c.save()
    return out.getvalue()

class FixtureHandler(BaseHTTPRequestHandler):
    pdf = make_pdf(table=True)

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/report.pdf"):
            body, mime = self.pdf, "application/pdf"
        elif self.path == "/download":
            body, mime = self.pdf, "application/pdf"
        elif self.path == "/static":
            body, mime = b'<a href="/report.pdf">Quarterly earnings</a>', "text/html"
        elif self.path == "/dynamic":
            body, mime = b'''<html><body><script>setTimeout(() => {
             document.body.innerHTML = '<a id="ready" href="/report.pdf">Quarterly earnings</a>';
             }, 50);</script></body></html>''', "text/html"
        elif self.path == "/buttons":
            body, mime = b'<a class="download" href="/download" download>Quarterly earnings</a>', "text/html"
        else:
            body, mime = b"not a PDF", "text/html"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if self.path == "/download":
            self.send_header("Content-Disposition", 'attachment; filename="quarter.pdf"')
        self.end_headers()
        self.wfile.write(body)

class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        (self.base / "inbox").mkdir()
        self.config = DEFAULTS | {"base_dir": self.base, "data_dir": self.base / "data",
            "ocr": "off", "max_chars": 256, "request_interval_seconds": 0,
            "sources": [{"id": "test", "type": "local", "path": "inbox", "kind": "earnings"}]}

    def tearDown(self):
        self.temp.cleanup()

    def input(self, content=None):
        path = self.base / "inbox" / "sample.pdf"
        path.write_bytes(content or make_pdf())
        return path

    def versions(self):
        store = Store(self.config["data_dir"])
        try:
            return [dict(r) for r in store.versions()]
        finally:
            store.close()

    def test_end_to_end_preserves_pages_table_and_english(self):
        self.input(make_pdf(table=True))
        result = run(self.config)
        self.assertEqual(result["ready"], 1)
        folder = Path(self.versions()[0]["directory"])
        doc = json.loads((folder / "document.json").read_text())
        self.assertEqual(doc["pages"][0]["page"], 1)
        self.assertIn("Revenue increased", doc["pages"][0]["text"])
        self.assertEqual(doc["pages"][0]["tables"][0]["rows"][1][-1], "120")
        jobs = [json.loads(s) for s in (folder / "llm_requests.jsonl").read_text().splitlines()]
        self.assertEqual(jobs[0]["target_language"], "ja")
        self.assertEqual(jobs[0]["status"], "awaiting_llm")
        self.assertIn("translation_ja", jobs[0]["response_schema"]["required"])
        self.assertIn("source_quote", jobs[0]["response_schema"]["properties"]["evidence"]["items"]["properties"])
        self.assertFalse((folder / "translation_ja.txt").exists())

    def test_same_content_is_not_reprocessed(self):
        self.input()
        run(self.config)
        with patch("paperprep.pipeline.extract_pdf", side_effect=AssertionError("must not re-extract")):
            result = run(self.config)
        self.assertEqual(result["unchanged"], 1)
        self.assertEqual(len(self.versions()), 1)

    def test_same_url_changed_content_preserves_two_versions(self):
        path = self.input()
        run(self.config)
        old = self.versions()[0]
        path.write_bytes(make_pdf("Revised document. Operating profit increased to 220 million."))
        self.assertEqual(run(self.config)["ready"], 1)
        rows = self.versions()
        self.assertEqual(len(rows), 2)
        self.assertEqual(sum(r["is_current"] for r in rows), 1)
        self.assertTrue((Path(old["directory"]) / "original.pdf").is_file())

    def test_failed_extraction_is_retried(self):
        self.input()
        with patch("paperprep.pipeline.extract_pdf", side_effect=ValueError("temporary parse failure")):
            self.assertEqual(run(self.config)["errors"], 1)
        self.assertEqual(run(self.config)["ready"], 1)
        self.assertEqual(self.versions()[0]["status"], "ready")

    def test_force_failure_removes_stale_handoff(self):
        self.input()
        run(self.config)
        folder = Path(self.versions()[0]["directory"])
        with patch("paperprep.pipeline.extract_pdf", side_effect=ValueError("failure")):
            run(self.config, force=True)
        self.assertFalse((folder / "llm_requests.jsonl").exists())

    def test_blank_page_not_marked_ready(self):
        self.input(make_pdf(blank=True))
        self.assertEqual(run(self.config)["needs_review"], 1)
        folder = Path(self.versions()[0]["directory"])
        self.assertIn("insufficient_text", (folder / "metadata.json").read_text())

    def test_ocr_failure_is_visible(self):
        self.input(make_pdf(blank=True))
        self.config["ocr"] = "auto"
        with patch("paperprep.extract.ocr_page", side_effect=RuntimeError("missing language data")):
            self.assertEqual(run(self.config)["needs_review"], 1)
        folder = Path(self.versions()[0]["directory"])
        self.assertIn("missing language data", (folder / "metadata.json").read_text())

    def test_split_does_not_lose_or_reorder_characters(self):
        text = ("First sentence. Second sentence.\n\n日本語の原文です。" * 50) + "x" * 1300
        parts = list(split_text(text, 256))
        self.assertEqual("".join(p[2] for p in parts), text)
        self.assertTrue(all(end - start <= 256 for start, end, _ in parts))

    def test_oversized_table_preserved_and_requires_review(self):
        rows = [["Header", "x" * 1000]]
        doc = {"warnings": [], "pages": [{"page": 1, "text": "test", "language_hint": "en_candidate",
                 "tables": [{"id": "t1", "rows": rows}]}]}
        metadata = {"document_id": "doc", "sha256": "hash", "title": "test", "kind": "paper"}
        chunks, jobs, _, review = build_handoff(doc, metadata, 256)
        self.assertTrue(review)
        self.assertEqual(chunks[-1]["table_rows"], rows)
        self.assertTrue(jobs[-1]["requires_review"])

    def test_japanese_and_english_fixtures(self):
        source = ROOT / "examples/earnings/bilingual_earnings.pdf"
        self.input(source.read_bytes())
        run(self.config)
        folder = Path(self.versions()[0]["directory"])
        doc = json.loads((folder / "document.json").read_text())
        self.assertIn("百万円", doc["pages"][1]["text"])
        self.assertEqual(doc["pages"][1]["language_hint"], "ja")
        self.assertIn("Unit: JPY million", doc["pages"][0]["text"])

    def test_download_html_and_update(self):
        self.config["sources"] = [{"id": "web", "type": "html", "url": self.url + "/static", "kind": "earnings"}]
        self.assertEqual(run(self.config)["ready"], 1)
        self.assertEqual(run(self.config)["unchanged"], 1)

    def test_non_pdf_response_fails_without_checkpoint(self):
        self.config["sources"] = [{"id": "web", "type": "pdf", "url": self.url + "/not-pdf"}]
        self.assertEqual(run(self.config)["errors"], 1)
        store = Store(self.config["data_dir"])
        self.assertIsNone(store.checkpoint("web"))
        store.close()

    def test_feed_atom_and_rss_pdf_enclosure(self):
        atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2601.12345v2</id>
        <title>Study</title><updated>2026-11-30T00:00:00Z</updated>
        <link href="http://arxiv.org/pdf/2601.12345v2" type="application/pdf"/></entry></feed>'''
        self.assertEqual(feed_entries(atom)[0]["url"], "http://arxiv.org/pdf/2601.12345v2")
        rss = b'<rss><channel><item><title>Report</title><guid>r1</guid><enclosure url="https://example.org/a.pdf" type="application/pdf"/></item></channel></rss>'
        self.assertEqual(feed_entries(rss)[0]["key"], "r1")
        with self.assertRaises(ValueError):
            feed_entries(b'<!DOCTYPE x><rss/>')

    def test_arxiv_overflow_does_not_advance_checkpoint(self):
        stamp = datetime.now(timezone.utc).isoformat()
        xml = ('<feed xmlns="http://www.w3.org/2005/Atom">' + ''.join(
            f'<entry><id>https://arxiv.org/abs/2601.0000{i}v2</id><title>Study {i}</title><updated>{stamp}</updated><link href="https://arxiv.org/pdf/2601.0000{i}v2" type="application/pdf"/></entry>'
            for i in range(2)) + '</feed>').encode()
        self.config["sources"] = [{"id": "arxiv", "type": "arxiv", "query": "test", "max_items": 1}]
        def fake_get(_self, url, max_mb=None):
            return xml if "api/query" in url else make_pdf()
        with patch.object(Client, "get", fake_get):
            result = run(self.config)
        self.assertEqual(result["ready"], 1)
        self.assertEqual(result["errors"], 1)
        store = Store(self.config["data_dir"])
        self.assertIsNone(store.checkpoint("arxiv"))
        store.close()

    def test_arxiv_versions_share_logical_key(self):
        from paperprep.sources import item_from
        source = {"id": "arxiv"}
        a = item_from(source, "https://arxiv.org/pdf/2601.00001v1")
        b = item_from(source, "https://arxiv.org/pdf/2601.00001v2")
        self.assertEqual(a.key, b.key)

    def test_config_paths_are_relative_to_config_and_off_is_accepted(self):
        p = self.base / "test.yaml"
        p.write_text('settings:\n  ocr: off\n  data_dir: result\nsources: []\n')
        config = load_config(p)
        self.assertEqual(config["ocr"], "off")
        self.assertEqual(config["data_dir"], self.base / "result")

    def test_dashboard_escapes_titles(self):
        self.config["sources"] = [{"id": "web", "type": "pdf", "url": self.url + "/report.pdf",
                                   "title": '<script>alert("x")</script>'}]
        run(self.config)
        html = (self.config["data_dir"] / "index.html").read_text()
        self.assertNotIn('<script>alert', html)
        self.assertIn('&lt;script&gt;', html)

    def test_process_lock_releases(self):
        with run_lock(self.base):
            with self.assertRaises(RuntimeError):
                with run_lock(self.base):
                    pass
        with run_lock(self.base):
            pass

    @unittest.skipUnless(os.environ.get("RUN_BROWSER_TESTS") == "1", "set RUN_BROWSER_TESTS=1 to enable")
    def test_browser_dynamic_links_and_click_download(self):
        for path, options in [("/dynamic", {"wait_selector": "#ready"}),
                              ("/buttons", {"download_selector": ".download"})]:
            source = {"id": path, "type": "browser", "url": self.url + path, **options}
            if os.environ.get("BROWSER_EXECUTABLE"):
                source["executable_path"] = os.environ["BROWSER_EXECUTABLE"]
            self.config["sources"] = [source]
            result = run(self.config)
            self.assertEqual(result["ready"], 1, result)

if __name__ == "__main__":
    unittest.main()
