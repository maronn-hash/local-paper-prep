import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from paperprep.cancellation import Cancelled
from paperprep.timing import (stage, timing_run, timed_items, cache_hit,
                              read_timing, display_times)


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.clock = 0.0
        clock = patch("paperprep.timing.time.monotonic", side_effect=lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def test_nested_ocr_is_not_double_counted_and_live_time_is_read_only(self):
        with timing_run(self.root, "prepare"):
            with stage("extract", "sample.pdf"):
                self.clock = 2
                with stage("ocr"):
                    self.clock = 7
                    saved = read_timing(self.root)
                    elapsed, rows = display_times(saved, live=True)
                    self.assertEqual(elapsed, 7)
                    self.assertEqual(dict(rows)["ocr"]["seconds"], 5)
                    self.assertEqual(saved["stages"]["ocr"]["seconds"], 0)
                    self.assertEqual(saved["detail"], "sample.pdf")
                self.clock = 10
        result = read_timing(self.root)
        self.assertEqual(result["stages"]["extract"]["seconds"], 5)
        self.assertEqual(result["stages"]["ocr"]["seconds"], 5)
        self.assertEqual(sum(s["seconds"] for s in result["stages"].values()), 10)
        self.assertEqual(result["state"], "completed")
        self.clock = 100
        self.assertEqual(display_times(result, live=True)[0], 10)

    def test_failure_and_cancellation_preserve_elapsed_and_reset_context(self):
        for exception, expected in [(ValueError("failure"), "error"), (Cancelled(), "cancelled")]:
            with self.assertRaises(type(exception)):
                with timing_run(self.root, "summarize"):
                    with stage("translate"):
                        self.clock += 12
                        raise exception
            record = read_timing(self.root)
            self.assertEqual(record["state"], expected)
            self.assertEqual(record["elapsed_seconds"], 12)
            self.assertEqual(record["stages"]["translate"]["errors"], int(expected == "error"))
        with stage("translate"):
            self.clock += 10
        self.assertEqual(read_timing(self.root), record)

    def test_iterator_measures_fetch_only_and_cache_hits_are_separate(self):
        def items():
            self.clock += 3
            yield "one"
            self.clock += 4
            yield "two"
        with timing_run(self.root, "run") as timing:
            for item in timed_items(items(), "local"):
                with stage("translate", item):
                    cache_hit()
                    self.clock += 5
            timing.data["errors"] = 1
        record = read_timing(self.root)
        self.assertEqual(record["stages"]["discover"]["seconds"], 7)
        self.assertEqual(record["stages"]["translate"]["seconds"], 10)
        self.assertEqual(record["stages"]["translate"]["cache_hits"], 2)
        self.assertEqual(record["stages"]["discover"]["errors"], 0)
        self.assertEqual(record["state"], "completed_with_errors")

    def test_persistence_failure_does_not_mask_processing_error(self):
        with patch("paperprep.timing.write_json", side_effect=PermissionError("locked")):
            with self.assertRaisesRegex(ValueError, "original"):
                with timing_run(self.root, "run"):
                    with stage("extract"):
                        raise ValueError("original")

    def test_new_run_resets_old_totals_and_stale_running_does_not_grow(self):
        with timing_run(self.root, "prepare"):
            self.clock = 20
        old = read_timing(self.root)
        with timing_run(self.root, "summarize"):
            saved = read_timing(self.root)
            self.clock = 50
            self.assertEqual(display_times(saved, live=False)[0], 0)
            self.assertNotEqual(saved["run_id"], old["run_id"])
        self.assertEqual(read_timing(self.root)["elapsed_seconds"], 30)

    @unittest.skipIf(sys.platform.startswith("linux") and not os.environ.get("DISPLAY"), "requires Tk display")
    def test_timing_tab_clears_previous_record_and_displays_new_run(self):
        import tkinter as tk
        from paperprep.timing_view import TimingView
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        panel = TimingView(root)
        with timing_run(self.root, "prepare"):
            with stage("extract"):
                self.clock = 4
        panel.refresh(self.root)
        self.assertIn("完了", panel.headline.get())
        self.assertIn("extract", panel.table.get_children())
        panel.begin(self.root)
        panel.refresh(self.root, active=True)
        self.assertEqual(panel.table.get_children(), ())
        with timing_run(self.root, "summarize"):
            with stage("translate", "sample / 1/2"):
                self.clock += 5
                panel.refresh(self.root, active=True)
                self.assertIn("翻訳", panel.headline.get())
                self.assertEqual(panel.detail.get(), "sample / 1/2")
        panel.refresh(self.root)
        self.assertNotIn("extract", panel.table.get_children())
        self.assertIn("翻訳", panel.detail.get())


if __name__ == "__main__":
    unittest.main()
