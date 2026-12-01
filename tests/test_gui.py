"""Desktop regression tests; no Ollama model or external network required."""
from copy import deepcopy
from pathlib import Path
import json
import queue
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from paperprep.cancellation import Cancelled, cancellation_scope, check_cancelled
from paperprep.gui_support import ConfigFile, Worker, import_pdf, result_file, document_rows
from paperprep.store import Store


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="paperprep GUI 日本語 ")
        self.base = Path(self.temp.name)
        self.config_path = self.base / "config.yaml"
        self.config_path.write_text(
            "settings:\n  data_dir: data\n  ocr: off\nllm:\n  model: qwen3:8b\n"
            "sources:\n  - id: papers\n    type: local\n    kind: paper\n"
            "    path: inbox/papers\n    columns: 2\n    custom_field: keep-me\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_import_conflict_keeps_original_and_reuses_identical_pdf(self):
        a, b = self.base / "one", self.base / "two"
        a.mkdir(); b.mkdir()
        (a / "report.pdf").write_bytes(b"%PDF-1.7\nfirst")
        (b / "report.pdf").write_bytes(b"%PDF-1.7\nsecond")
        folder = self.base / "inbox"
        first, _ = import_pdf(a / "report.pdf", folder)
        second, copied = import_pdf(b / "report.pdf", folder)
        self.assertTrue(copied)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), b"%PDF-1.7\nfirst")
        again, copied = import_pdf(b / "report.pdf", folder)
        self.assertFalse(copied)
        self.assertEqual(again, second)

    def test_import_normalizes_uppercase_extension_for_linux_glob(self):
        source = self.base / "資料.PDF"
        source.write_bytes(b"%PDF-1.7\nsample")
        result, _ = import_pdf(source, self.base / "inbox")
        self.assertEqual(result.suffix, ".pdf")

    def test_import_rejects_html_and_oversized_file(self):
        path = self.base / "bad.pdf"
        path.write_text("<html>not pdf</html>")
        with self.assertRaises(ValueError):
            import_pdf(path, self.base / "inbox")
        path.write_bytes(b"%PDF-" + b"x" * 100)
        with self.assertRaises(ValueError):
            import_pdf(path, self.base / "inbox", max_mb=0.00001)

    def test_config_preserves_advanced_fields_and_creates_backup(self):
        config = ConfigFile(self.config_path)
        before = self.config_path.read_bytes()
        raw = deepcopy(config.raw)
        raw["llm"]["model"] = "test-model"
        config.save(raw)
        self.assertEqual(config.config["sources"][0]["custom_field"], "keep-me")
        self.assertEqual(config.config["sources"][0]["columns"], 2)
        self.assertEqual(self.config_path.with_suffix(".yaml.bak").read_bytes(), before)
        self.assertEqual(config.config["llm"]["model"], "test-model")

    def test_config_invalid_settings_do_not_replace_file(self):
        config = ConfigFile(self.config_path)
        before = self.config_path.read_bytes()
        raw = deepcopy(config.raw)
        raw["llm"]["timeout_seconds"] = -1
        with self.assertRaises(ValueError):
            config.save(raw)
        self.assertEqual(self.config_path.read_bytes(), before)

    def test_config_external_edit_refused(self):
        config = ConfigFile(self.config_path)
        self.config_path.write_text("# edited elsewhere\nsources: []\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "外部"):
            config.save(config.raw)
        self.assertIn("edited elsewhere", self.config_path.read_text())

    def options_app(self):
        from paperprep.gui import App
        app = App.__new__(App)
        app.settings = ConfigFile(self.config_path)
        app.worker = Mock(active=False)
        app.fields = {key: Mock(get=Mock(return_value=str(app.settings.config["llm"][key])))
                      for key in ("model", "base_url", "timeout_seconds")}
        app.cpu_only = Mock(get=Mock(return_value=False))
        app.llm_enabled = Mock(get=Mock(return_value=True))
        app.status = Mock()
        app.sync_config = Mock()
        return app

    def test_gui_lightweight_save_keeps_sources_and_backup(self):
        app = self.options_app()
        before = self.config_path.read_bytes()
        sources = deepcopy(app.settings.config["sources"])
        app.save_options(recovery=True)
        self.assertEqual(app.settings.config["llm"]["model"], "qwen3:1.7b")
        self.assertEqual(app.settings.config["llm"]["num_gpu"], 0)
        self.assertEqual(app.settings.config["sources"], sources)
        self.assertEqual(self.config_path.with_suffix(".yaml.bak").read_bytes(), before)
        app.save_options()  # Checkbox is cleared in this mock: return to automatic selection.
        self.assertIsNone(app.settings.config["llm"]["num_gpu"])

    def test_unsaved_cpu_selection_cannot_start_worker(self):
        app = self.options_app()
        app.cpu_only.get.return_value = True
        with self.assertRaisesRegex(ValueError, "未保存"):
            app.start("doctor")
        app.worker.start.assert_not_called()

    def test_cancel_is_not_swallowed_and_scope_is_restored(self):
        stop = self.base / "stop"
        with cancellation_scope(stop):
            check_cancelled()
            stop.touch()
            with self.assertRaises(Cancelled):
                try:
                    check_cancelled()
                except Exception:
                    self.fail("Cancellation must bypass per-document error handling")
        check_cancelled()

    def test_result_rejects_stale_or_outside_report(self):
        folder = self.base / "document"; folder.mkdir()
        (self.base / "outside.html").write_text("outside")
        row = {"directory": str(folder), "llm": {"state": "completed", "report_path": "../outside.html"}}
        with self.assertRaises(ValueError):
            result_file(row, "report.html")
        row["llm"] = {"state": "error", "report_path": "../outside.html"}
        with self.assertRaises(ValueError):
            result_file(row, "summary_ja.md")

    def test_result_export_path_uses_completed_run(self):
        folder = self.base / "document" / "llm" / "run"; folder.mkdir(parents=True)
        (folder / "report.html").write_text("report")
        (folder / "summary_ja.md").write_text("summary")
        row = {"directory": str(folder.parent.parent), "llm": {
            "state": "completed_with_warnings", "report_path": "llm/run/report.html"}}
        self.assertEqual(result_file(row, "summary_ja.md"), folder / "summary_ja.md")

    def test_reading_empty_results_does_not_create_catalog(self):
        self.assertEqual(document_rows(self.base / "nothing"), [])
        self.assertFalse((self.base / "nothing").exists())

    def make_catalog(self):
        root = self.base / "data"
        store = Store(root)
        store.db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)",
            ("doc", "test", "key", "日本語の資料", "file:///test", "paper", "new", "now"))
        for sha in ("old", "new"):
            directory = root / sha; directory.mkdir()
            store.db.execute("INSERT INTO versions VALUES(?,?,?,?,?,?,?)",
                ("doc", sha, "ready", str(directory), "now", "{}", None))
        store.db.commit()
        store.close()
        return root

    def test_catalog_returns_only_current_version(self):
        rows = document_rows(self.make_catalog())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sha"], "new")
        self.assertEqual(rows[0]["title"], "日本語の資料")

    def wait_worker(self, worker):
        logs = ""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                kind, value = worker.events.get(timeout=0.1)
            except queue.Empty:
                continue
            if kind == "done":
                worker.active = False
                return value, logs
            logs += value
        self.fail("Worker did not finish within 15 seconds")

    def test_worker_real_cli_utf8_paths_and_duplicate_launch_guard(self):
        self.make_catalog()
        worker = Worker()
        worker.start(["status", "--config", str(self.config_path)], self.base)
        with self.assertRaises(RuntimeError):
            worker.start(["status"], self.base)
        code, logs = self.wait_worker(worker)
        self.assertEqual(code, 0, logs)
        self.assertIn("日本語の資料", logs)

    def test_worker_cancel_before_work_preserves_config(self):
        worker = Worker()
        before = self.config_path.read_bytes()
        worker.start(["run", "--config", str(self.config_path)], self.base)
        worker.stop()
        code, logs = self.wait_worker(worker)
        self.assertEqual(code, 130, logs)
        self.assertIn("停止しました", logs)
        self.assertEqual(self.config_path.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "Windows pythonw launcher")
    def test_pythonw_parent_uses_console_worker_with_captured_logs(self):
        self.make_catalog()
        worker = Worker()
        with patch("paperprep.gui_support.sys.executable", str(Path(sys.executable).with_name("pythonw.exe"))):
            worker.start(["status", "--config", str(self.config_path)], self.base)
        code, logs = self.wait_worker(worker)
        self.assertEqual(code, 0, logs)
        self.assertIn("日本語の資料", logs)

    @unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"),
                     "Tkinter GUI requires an X display; run on a desktop or under Xvfb")
    def test_gui_import_and_result_list(self):
        import tkinter as tk
        from paperprep.gui import App
        root = tk.Tk()
        root.withdraw()
        try:
            app = App(root, self.config_path)
            root.update()
            self.assertEqual(len(app.tabs.tabs()), 4)
            self.assertIsNotNone(app.settings)
            source = self.base / "sample.pdf"
            source.write_bytes(b"%PDF-1.7\nsample")
            with patch("paperprep.gui.filedialog.askopenfilenames", return_value=(str(source),)):
                app.add_pdfs()
            self.assertTrue((self.base / "inbox" / "papers" / "sample.pdf").is_file())
            self.make_catalog()
            app.refresh_results()
            self.assertEqual(len(app.documents.get_children()), 1)
            self.assertIn("日本語の資料", app.documents.item("doc", "values"))
            app.worker.active = True
            with self.assertRaises(ValueError):
                app.reload()
            app.worker.active = False
            app.close()
        finally:
            try: root.destroy()
            except tk.TclError: pass


if __name__ == "__main__":
    unittest.main()

