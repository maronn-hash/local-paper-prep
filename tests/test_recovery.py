"""Recovery configuration preservation and mocked Windows launch regression tests."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import logging
import tempfile
import unittest
from unittest.mock import patch
import yaml

from paperprep.config import CPU_RECOVERY, GPU_LIGHTWEIGHT, load_config
from paperprep.recovery import create_cpu_config, create_launch_config, verify_gpu_placement, main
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

    def test_gpu_profile_preserves_cpu_and_original_settings(self):
        original = self.path.read_bytes()
        cpu = create_cpu_config(self.path)
        cpu_before = cpu.read_bytes()
        gpu = create_launch_config(self.path, gpu=True)
        config = load_config(gpu)
        self.assertEqual(gpu.name, "custom.gpu.yaml")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(cpu.read_bytes(), cpu_before)
        self.assertEqual(config["sources"], self.raw["sources"])
        self.assertEqual(config["data_dir"], self.root / "saved-data")
        for key, value in GPU_LIGHTWEIGHT.items():
            self.assertEqual(config["llm"][key], value)
        self.assertIsNone(config["llm"]["num_gpu"])

    def test_gpu_reuses_config_and_refuses_modified_runtime(self):
        target = create_launch_config(self.path, gpu=True)
        original = target.read_bytes()
        self.assertEqual(create_launch_config(self.path, gpu=True), target)
        self.assertEqual(target.read_bytes(), original)
        data = yaml.safe_load(target.read_text(encoding="utf-8"))
        data["llm"]["num_gpu"] = 0
        target.write_text(yaml.safe_dump(data), encoding="utf-8")
        modified = target.read_bytes()
        with self.assertRaisesRegex(ValueError, "編集されています"):
            create_launch_config(self.path, gpu=True)
        self.assertEqual(target.read_bytes(), modified)

    def test_gpu_detection_requires_requested_model_and_positive_vram(self):
        config = load_config(create_launch_config(self.path, gpu=True))
        failures = [None, {}, {"models": None}, {"models": []}, {"models": [None]},
                    {"models": [{"name": "other:8b", "size_vram": 12345}]}]
        failures += [{"models": [{"name": "qwen3:1.7b", "size_vram": x}]}
                     for x in (None, 0, -1, True, "12345")]
        for response in failures:
            with self.subTest(response=response), patch.object(OllamaClient, "request", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "GPUメモリ使用を確認できません"):
                    verify_gpu_placement(config)
        output = StringIO()
        with patch.object(OllamaClient, "request", return_value={"models": [
            {"model": "qwen3:1.7b", "size_vram": 1024**2}]}), redirect_stdout(output):
            verify_gpu_placement(config)
        self.assertIn("1 MiB", output.getvalue())

    def test_gpu_launcher_checks_generation_then_placement_before_gui(self):
        events = []
        with patch("paperprep.recovery.sys.platform", "win32"), \
             patch("paperprep.ollama_client.build_opener"), \
             patch("paperprep.windows_setup.prepare_ollama", side_effect=lambda c: events.append("generate")), \
             patch.object(OllamaClient, "request", side_effect=lambda *a, **k:
                          events.append("placement") or {"models": [{"name": "qwen3:1.7b", "size_vram": 42}]}), \
             patch("paperprep.recovery.subprocess.Popen", side_effect=lambda *a, **k: events.append("gui")) as launch:
            self.assertEqual(main(["--gpu", "--config", str(self.path)]), 0)
        self.assertEqual(events, ["generate", "placement", "gui"])
        self.assertEqual(Path(launch.call_args.args[0][-1]), self.root / "custom.gpu.yaml")

    def test_cpu_fallback_is_not_reported_as_gpu_success(self):
        with patch("paperprep.recovery.sys.platform", "win32"), \
             patch("paperprep.ollama_client.build_opener"), \
             patch("paperprep.windows_setup.prepare_ollama"), \
             patch.object(OllamaClient, "request", return_value={"models": [{"name": "qwen3:1.7b", "size_vram": 0}]}), \
             patch("paperprep.recovery.subprocess.Popen") as launch:
            self.assertEqual(main(["--gpu", "--config", str(self.path)]), 1)
        launch.assert_not_called()
        self.assertFalse((self.root / "custom.cpu.yaml").exists())

    def test_gpu_inference_failure_does_not_launch_gui(self):
        with patch("paperprep.recovery.sys.platform", "win32"), \
             patch("paperprep.windows_setup.prepare_ollama", side_effect=LLMError("GPU failure")), \
             patch("paperprep.recovery.verify_gpu_placement") as placement, \
             patch("paperprep.recovery.subprocess.Popen") as launch:
            self.assertEqual(main(["--gpu", "--config", str(self.path)]), 1)
        placement.assert_not_called()
        launch.assert_not_called()

    def test_gpu_verification_error_does_not_launch_gui(self):
        with patch("paperprep.recovery.sys.platform", "win32"), \
             patch("paperprep.ollama_client.build_opener"), \
             patch("paperprep.windows_setup.prepare_ollama"), \
             patch.object(OllamaClient, "request", side_effect=LLMError("unavailable")), \
             patch("paperprep.recovery.subprocess.Popen") as launch:
            self.assertEqual(main(["--gpu", "--config", str(self.path)]), 1)
        launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
