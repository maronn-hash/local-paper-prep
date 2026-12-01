"""Setup orchestration tests; Windows installers/servers are never executed here."""
from io import BytesIO
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from paperprep.config import LLM_DEFAULTS
from paperprep.ollama_client import LLMError
from paperprep import windows_setup as setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = {"llm": dict(LLM_DEFAULTS), "data_dir": self.root / "data"}
        self.exe = self.root / "Programs" / "Ollama" / "ollama.exe"
        self.client = Mock()
        self.client.config = self.config["llm"]
        self.client.base_url = self.config["llm"]["base_url"]
        self.client.smoke_test.return_value = {"model": "qwen3:8b", "digest": "test-digest", "inference": "ok"}

    def tearDown(self):
        self.temp.cleanup()

    def test_signature_requires_valid_status_and_exact_publisher(self):
        self.assertTrue(setup.signature_is_trusted(
            {"status": "Valid", "subject": "CN=Ollama Inc., O=Ollama Inc., C=US"}))
        for status, subject in [
            ("NotSigned", "O=Ollama Inc."),
            ("HashMismatch", "O=Ollama Inc."),
            ("Valid", "O=Not Ollama Inc."),
            ("Valid", "O=Ollama Inc. Other"),
        ]:
            self.assertFalse(setup.signature_is_trusted({"status": status, "subject": subject}))

    def test_signature_filename_is_passed_as_data(self):
        path = self.root / "Ollama ' installer.exe"
        response = Mock(stdout=json.dumps({"status": "Valid", "subject": "O=Ollama Inc."}))
        with patch.object(setup.subprocess, "run", return_value=response) as run:
            setup.verify_installer(path)
        args, options = run.call_args
        self.assertNotIn(str(path), args[0][-1])
        self.assertEqual(options["env"]["PAPERPREP_INSTALLER"], str(path))
        self.assertNotIn("-ExecutionPolicy", args[0])

    def test_installer_signature_failure_prevents_execution(self):
        with patch.object(setup, "download_installer"), \
             patch.object(setup, "verify_installer", side_effect=RuntimeError("invalid signature")), \
             patch.object(setup.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "invalid signature"):
                setup.install_ollama()
        run.assert_not_called()

    def test_nonzero_installer_exit_is_not_success(self):
        with patch.object(setup, "download_installer"), patch.object(setup, "verify_installer"), \
             patch.object(setup.subprocess, "run", return_value=Mock(returncode=5)), \
             patch.object(setup, "find_ollama") as find:
            with self.assertRaisesRegex(RuntimeError, "終了コード 5"):
                setup.install_ollama()
        find.assert_not_called()

    def test_html_download_is_rejected(self):
        response = BytesIO(b"<html>not an installer</html>")
        response.geturl = lambda: setup.INSTALLER_URL
        response.headers = {}
        with patch.object(setup, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "Windowsインストーラー"):
                setup.download_installer(self.root / "OllamaSetup.exe")

    def test_truncated_download_is_rejected(self):
        response = BytesIO(b"MZexample")
        response.geturl = lambda: setup.INSTALLER_URL
        response.headers = {"Content-Length": "999"}
        with patch.object(setup, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "完了していません"):
                setup.download_installer(self.root / "OllamaSetup.exe")

    def test_default_install_found_without_path_refresh(self):
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"MZtest")
        with patch.object(setup.shutil, "which", return_value=None), \
             patch.dict(setup.os.environ, {"LOCALAPPDATA": str(self.root)}):
            self.assertEqual(setup.find_ollama(), self.exe)

    def test_running_server_is_reused(self):
        with patch.object(setup, "server_ready", return_value=True), \
             patch.object(setup.subprocess, "Popen") as popen:
            setup.start_server(self.exe, self.client, self.root)
        popen.assert_not_called()

    def test_server_start_waits_for_readiness(self):
        process = Mock()
        process.poll.return_value = None
        with patch.object(setup, "server_ready", side_effect=[False, False, True]), \
             patch.object(setup.subprocess, "Popen", return_value=process) as popen, \
             patch.object(setup.time, "sleep"):
            setup.start_server(self.exe, self.client, self.root)
        args, options = popen.call_args
        self.assertEqual(args[0], [str(self.exe), "serve"])
        self.assertEqual(options["env"]["OLLAMA_HOST"], "http://127.0.0.1:11434")
        self.assertEqual(options["env"]["OLLAMA_NO_CLOUD"], "1")

    def test_failed_start_stops_before_model_download(self):
        with patch.object(setup, "OllamaClient", return_value=self.client), \
             patch.object(setup, "find_ollama", return_value=self.exe), \
             patch.object(setup, "start_server", side_effect=RuntimeError("startup failed")), \
             patch.object(setup.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                setup.prepare_ollama(self.config)
        run.assert_not_called()
        self.client.smoke_test.assert_not_called()

    def test_server_timeout_is_not_reported_as_ready(self):
        with patch.object(setup, "server_ready", return_value=False), \
             patch.object(setup.subprocess, "Popen"):
            with self.assertRaisesRegex(RuntimeError, "タイムアウト"):
                setup.start_server(self.exe, self.client, self.root, wait_seconds=0)

    def test_existing_model_avoids_install_and_pull(self):
        self.client.request.return_value = {"models": [{"name": "qwen3:8b"}]}
        with patch.object(setup, "OllamaClient", return_value=self.client), \
             patch.object(setup, "find_ollama", return_value=self.exe), \
             patch.object(setup, "install_ollama") as install, \
             patch.object(setup, "start_server"), patch.object(setup.subprocess, "run") as run:
            identity = setup.prepare_ollama(self.config)
        install.assert_not_called()
        run.assert_not_called()
        self.assertEqual(identity["digest"], "test-digest")

    def test_missing_ollama_and_model_are_prepared_in_order(self):
        calls = []
        self.client.request.return_value = {"models": []}
        self.client.smoke_test.side_effect = lambda: calls.append("generate") or {"model": "qwen3:8b"}
        with patch.object(setup, "OllamaClient", return_value=self.client), \
             patch.object(setup, "find_ollama", return_value=None), \
             patch.object(setup, "install_ollama", side_effect=lambda: calls.append("install") or self.exe), \
             patch.object(setup, "start_server", side_effect=lambda *a: calls.append("start")), \
             patch.object(setup.subprocess, "run", side_effect=lambda *a, **k: calls.append("pull")) as run:
            setup.prepare_ollama(self.config)
        self.assertEqual(calls, ["install", "start", "pull", "generate"])
        self.assertEqual(run.call_args.args[0], [str(self.exe), "pull", "qwen3:8b"])
        self.assertTrue(run.call_args.kwargs["check"])

    def test_invalid_endpoint_and_cloud_model_rejected_before_install(self):
        for update in [{"base_url": "https://example.com"}, {"model": "qwen3:cloud"}, {"model": "--help"}]:
            config = self.config | {"llm": self.config["llm"] | update}
            with patch.object(setup, "find_ollama") as find:
                with self.assertRaises((LLMError, ValueError)):
                    setup.prepare_ollama(config)
            find.assert_not_called()

    def test_unresponsive_api_is_not_ready(self):
        self.client.request.side_effect = LLMError("offline")
        self.assertFalse(setup.server_ready(self.client))

    def test_model_presence_without_working_inference_is_not_success(self):
        self.client.request.return_value = {"models": [{"name": "qwen3:8b"}]}
        self.client.smoke_test.side_effect = LLMError("inference crashed")
        with patch.object(setup, "OllamaClient", return_value=self.client), \
             patch.object(setup, "find_ollama", return_value=self.exe), \
             patch.object(setup, "start_server"):
            with self.assertRaisesRegex(LLMError, "inference crashed"):
                setup.prepare_ollama(self.config)


if __name__ == "__main__":
    unittest.main()

