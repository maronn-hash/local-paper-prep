"""Saved extraction can be inspected even without a successful LLM run."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from paperprep.extracted_view import load_extracted_pages, page_notes, page_tables


class ExtractionViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="抽出文 日本語 ")
        self.base = Path(self.temp.name)
        self.folder = self.base / "document"
        self.folder.mkdir()
        self.path = self.folder / "document.json"
        self.row = {"title": "確認用資料", "directory": str(self.folder), "status": "needs_review",
                    "doc_id": "doc", "sha": "version", "llm": {"state": "error"}}
        self.pages = [
            {"page": 1, "text": "売上高  120億円\nRevenue: 120\n", "method": "embedded_text",
             "tables": [{"rows": [["項目", "金額"], ["売上", "120"], [None, ""]]}], "warnings": []},
            {"page": 2, "text": "", "method": "ocr", "tables": [],
             "warnings": ["insufficient_text", "ocr_requires_visual_check"]},
        ]
        self.write_document()

    def tearDown(self):
        self.temp.cleanup()

    def write_document(self, **updates):
        document = {"document_id": "doc", "version_sha256": "version", "pages": self.pages} | updates
        self.path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    def test_can_read_before_or_after_failed_inference_without_changing_files(self):
        before = self.path.read_bytes()
        for state in ({}, {"state": "error"}, {"state": "completed"}):
            pages = load_extracted_pages(self.row | {"llm": state})
            self.assertEqual(pages, self.pages)
            self.assertEqual(pages[0]["text"], "売上高  120億円\nRevenue: 120\n")
        self.assertEqual(self.path.read_bytes(), before)

    def test_missing_extraction_explains_required_action(self):
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "取得・抽出だけ"):
            load_extracted_pages(self.row)

    def test_failed_reextraction_does_not_present_old_text_as_success(self):
        with self.assertRaisesRegex(ValueError, "抽出に失敗"):
            load_extracted_pages(self.row | {"status": "error"})

    def test_bad_data_or_other_version_cannot_open(self):
        for updates in ({"pages": []}, {"pages": "bad"}, {"pages": [{"page": 1, "text": 123}]},
                        {"pages": [self.pages[0], self.pages[0]]}, {"version_sha256": "old"},
                        {"document_id": "other"}):
            self.write_document(**updates)
            with self.assertRaisesRegex(ValueError, "読み込めません"):
                load_extracted_pages(self.row)
        self.path.write_text("{incomplete", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "読み込めません"):
            load_extracted_pages(self.row)

    def test_outside_symlink_is_rejected(self):
        outside = self.base / "other.json"
        self.path.rename(outside)
        try:
            self.path.symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation is not permitted")
        with self.assertRaises(ValueError):
            load_extracted_pages(self.row)

    def test_tables_and_warnings_keep_values_and_explain_limitations(self):
        self.assertIn("売上\t120", page_tables(self.pages[0]))
        self.assertIn("構造化して抽出できた表はありません", page_tables(self.pages[1]))
        self.assertIn("基準未満", page_notes(self.pages[1]))
        self.assertIn("保証するものではありません", page_notes(self.pages[0]))
        self.assertIn("OCRに失敗しました：missing", page_notes({"warnings": ["ocr_failed: missing"]}))

    def test_app_opens_separate_viewer_without_starting_llm(self):
        from paperprep.gui import App
        app = App.__new__(App)
        app.root = Mock()
        app.selected_row = Mock(return_value=self.row)
        app.worker = Mock()
        with patch("paperprep.extracted_view.ExtractionWindow") as window:
            app.open_extracted()
        self.assertEqual(window.call_args.args[2], self.pages)
        app.worker.start.assert_not_called()

    @unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"),
                     "Tkinter viewer requires an X display")
    def test_window_navigation_readonly_copy_and_independent_close(self):
        import tkinter as tk
        from paperprep.extracted_view import ExtractionWindow
        root = tk.Tk()
        root.withdraw()
        try:
            viewer = ExtractionWindow(root, self.row, self.pages, Mock())
            root.update()
            self.assertEqual(viewer.texts["body"].get("1.0", "end-1c"), self.pages[0]["text"])
            self.assertEqual(viewer.texts["body"].cget("state"), "disabled")
            self.assertIsNone(root.grab_current())
            viewer.copy_body()
            self.assertEqual(root.clipboard_get(), self.pages[0]["text"])
            viewer.move(1)
            self.assertEqual(viewer.texts["body"].get("1.0", "end-1c"), "")
            self.assertIn("本文は空", viewer.status.get())
            self.assertTrue(viewer.next.instate(["disabled"]))
            viewer.move(-1)
            self.assertTrue(viewer.previous.instate(["disabled"]))
            viewer.window.destroy()
            self.assertTrue(root.winfo_exists())
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
