"""Recovery configuration preservation and mocked Windows launch regression tests."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import logging
import tempfile
import unittest
from unittest.mock import patch
import yaml

from paperprep.config import CPU_RECOVERY, load_config
from paperprep.recovery import create_cpu_config, main
from paperprep.ollama_client import LLMError, OllamaClient
from paperprep.summarize import UNIT_SCHEMA, UNIT_SYSTEM, make_units


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="復旧 日本語 ")
        self.root = Path(self.temp.name)
        self.path = self.root / "custom.yaml"
        self.raw = {"settings": {"data_dir": "saved-data", "ocr": "off"},
                    "llm": {"model": "qwen3:8b", "temperature": 0.1},
                    "sources": [{"id": "keep", "type": "local", "kind": "earnings",
                                 "path": "my-pdfs", "custom_field": "preserve"}]}
        self.path.write_text(yaml.safe_dump(self.raw), encoding="utf-8")

    def tearDown(self):
        logging.shutdown()  # Release the CLI log before removing its directory on Windows.
        self.temp.cleanup()

    def test_recovery_preserves_original_paths_sources_and_other_settings(self):
        before = self.path.read_bytes()
        target = create_cpu_config(self.path)
        config = load_config(target)
        self.assertEqual(target.parent, self.path.parent)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(config["sources"], self.raw["sources"])
        self.assertEqual(config["data_dir"], self.root / "saved-data")
        self.assertEqual(config["llm"]["temperature"], 0.1)
        for k, v in CPU_RECOVERY.items():
            self.assertEqual(config["llm"][k], v)

    def test_repeated_recovery_does_not_overwrite_existing_file(self):
        target = create_cpu_config(self.path)
        target.write_text(target.read_text() + "\n# preserve user comment\n")
        before = target.read_bytes()
        self.assertEqual(create_cpu_config(self.path), target)
        self.assertEqual(target.read_bytes(), before)

    def test_modified_recovery_runtime_is_not_silently_replaced(self):
        target = create_cpu_config(self.path)
        raw = yaml.safe_load(target.read_text())
        raw["llm"]["num_gpu"] = None
        target.write_text(yaml.safe_dump(raw))
        before = target.read_bytes()
        with self.assertRaisesRegex(ValueError, "編集されています"):
            create_cpu_config(self.path)
        self.assertEqual(target.read_bytes(), before)

    def test_invalid_gpu_options_rejected_before_runtime(self):
        for value in (True, "0", -2, 0.5):
            self.raw["llm"]["num_gpu"] = value
            self.path.write_text(yaml.safe_dump(self.raw))
            with self.assertRaisesRegex(ValueError, "num_gpu"):
                load_config(self.path)

    def test_cpu_profile_fits_japanese_translation_unit(self):
        llm = load_config(create_cpu_config(self.path))["llm"]
        client = OllamaClient(llm)
        units = make_units({"pages": [{"page": 1, "text": "あ" * 1100, "tables": []}]}, llm)
        self.assertTrue(all(client.fits(UNIT_SYSTEM, unit, UNIT_SCHEMA) for unit in units))

    def test_recovery_launches_gui_only_after_working_inference(self):
        events = []
        with patch("paperprep.recovery.sys.platform", "win32"), \
             patch("paperprep.windows_setup.prepare_ollama", side_effect=lambda cfg: events.append("ready")), \
             patch("paperprep.recovery.subprocess.Popen", side_effect=lambda *a, **kw: events.append("gui")) as launch:
            self.assertEqual(main(["--config", str(self.path)]), 0)
        self.assertEqual(events, ["ready", "gui"])
        self.assertEqual(Path(launch.call_args.args[0][-1]), self.root / "custom.cpu.yaml")

    def test_failed_inference_does_not_launch_gui_or_delete_settings(self):
        before = self.path.read_bytes()
        with patch("paperprep.recovery.sys.platform", "win32"), \
             patch("paperprep.windows_setup.prepare_ollama", side_effect=LLMError("GPU failure")), \
             patch("paperprep.recovery.subprocess.Popen") as launch:
            self.assertEqual(main(["--config", str(self.path)]), 1)
        launch.assert_not_called()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue((self.root / "custom.cpu.yaml").is_file())

    def test_cli_doctor_failure_is_nonzero_not_connection_ok(self):
        from paperprep.cli import main as cli
        output = StringIO()
        with patch("paperprep.ollama_client.OllamaClient.smoke_test", side_effect=LLMError("crash")), \
             redirect_stdout(output):
            self.assertEqual(cli(["doctor", "--config", str(self.path)]), 1)
        self.assertNotIn("文章生成OK", output.getvalue())


if __name__ == "__main__":
    unittest.main()
