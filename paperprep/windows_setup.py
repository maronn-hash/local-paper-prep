"""Explicit Windows setup: install/start Ollama and prepare the configured model.

No pipeline run or daily job imports this module to install software.
Official installer contract:
https://github.com/ollama/ollama/blob/main/scripts/install.ps1
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .config import load_config
from .ollama_client import OllamaClient, LLMError

INSTALLER_URL = "https://ollama.com/download/OllamaSetup.exe"


def find_ollama():
    found = shutil.which("ollama.exe") or shutil.which("ollama")
    if found:
        return Path(found).resolve()
    folders = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        folders.append(Path(local) / "Programs" / "Ollama")
    # Read the registered install directory for existing custom installations.
    if sys.platform == "win32":
        import winreg
        subkey = (r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
                  r"\{44E83376-CE68-45EB-8FC1-393500EB558C}_is1")
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
                        location, _ = winreg.QueryValueEx(key, "InstallLocation")
                        folders.append(Path(os.path.expandvars(location)))
                except OSError:
                    pass
    return next((folder / "ollama.exe" for folder in folders if (folder / "ollama.exe").is_file()), None)


def signature_is_trusted(signature):
    return (signature.get("status") == "Valid" and
            re.search(r"(?:^|,\s*)O=Ollama Inc\.(?:,|$)", signature.get("subject", "")) is not None)


def verify_installer(path):
    # Pass the filename as an environment value, never interpolate it into code.
    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$s=Get-AuthenticodeSignature -LiteralPath $env:PAPERPREP_INSTALLER;"
        "@{status=[string]$s.Status;subject=[string]$s.SignerCertificate.Subject}"
        "|ConvertTo-Json -Compress"
    )
    env = os.environ.copy()
    env["PAPERPREP_INSTALLER"] = str(path)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, check=True,
    )
    if not signature_is_trusted(json.loads(result.stdout.lstrip("\ufeff"))):
        raise RuntimeError("Ollama公式インストーラーの署名を確認できません。インストールを中止しました。")


def download_installer(path):
    request = Request(INSTALLER_URL, headers={"User-Agent": "LocalPaperPrep/0.3.1"})
    size = 0
    last_notice = 0
    with urlopen(request, timeout=120) as response, Path(path).open("wb") as target:
        if urlsplit(response.geturl()).scheme != "https":
            raise RuntimeError("安全なダウンロード先を確認できません。")
        expected = response.headers.get("Content-Length")
        while block := response.read(1024 * 1024):
            if size == 0 and not block.startswith(b"MZ"):
                raise RuntimeError("ダウンロードした内容がWindowsインストーラーではありません。")
            size += len(block)
            if size > 4 * 1024**3:
                raise RuntimeError("インストーラーがサイズ上限を超えました。公式サイトを確認してください。")
            target.write(block)
            if size - last_notice >= 64 * 1024**2:
                print(f"  ダウンロード済み: {size // 1024**2} MB", flush=True)
                last_notice = size
    if not size or (expected and size != int(expected)):
        raise RuntimeError("インストーラーのダウンロードが完了していません。")


def install_ollama():
    print("Ollamaが見つからないため、公式インストーラーを取得します。", flush=True)
    with tempfile.TemporaryDirectory(prefix="paperprep-ollama-") as folder:
        installer = Path(folder) / "OllamaSetup.exe"
        download_installer(installer)
        print("署名を確認しています…", flush=True)
        verify_installer(installer)
        print("Ollamaをインストールしています…", flush=True)
        result = subprocess.run(
            [str(installer), "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"],
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Ollamaのインストールが完了しませんでした（終了コード {result.returncode}）。"
                               "Windowsの表示を確認し、必要な場合は再起動してセットアップを再実行してください。")
    executable = find_ollama()
    if executable is None:
        raise RuntimeError("導入後のollama.exeが見つかりません。Windowsを再起動して再実行してください。")
    return executable


def server_ready(client):
    try:
        result = client.request("/api/tags", timeout=2)
        return isinstance(result.get("models"), list)
    except LLMError:
        return False


def ollama_environment(llm):
    # OllamaClient validates that the endpoint is loopback before this is called.
    env = os.environ.copy()
    env["OLLAMA_HOST"] = llm["base_url"]
    env["OLLAMA_NO_CLOUD"] = "1"
    return env


def start_server(executable, client, log_dir, wait_seconds=60):
    if server_ready(client):
        print("起動済みのOllamaを利用します。", flush=True)
        return
    address = urlsplit(client.base_url)
    if address.scheme != "http":
        raise RuntimeError("HTTPSの接続先は自動起動できません。対象のOllamaを起動してから再実行してください。")
    # The installer may have launched the desktop app. Probe first, then start the
    # CLI server without stopping or reconfiguring any existing process.
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
             if sys.platform == "win32" else 0)
    with (log_dir / "ollama-setup-server.log").open("ab") as log:
        process = subprocess.Popen([str(executable), "serve"], env=ollama_environment(client.config),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True)
    print("Ollamaの起動を待っています…", flush=True)
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if server_ready(client):
            return
        # A competing desktop app can claim the port while this process exits.
        if process.poll() is not None:
            if server_ready(client):
                return
            raise RuntimeError(f"Ollamaが起動できませんでした。{log_dir / 'ollama-setup-server.log'} を確認してください。")
        time.sleep(1)
    raise RuntimeError("Ollamaの起動確認がタイムアウトしました。ログを確認して再実行してください。"
                       "起動中のサーバーは終了していません。")


def prepare_ollama(config):
    llm = config["llm"]
    client = OllamaClient(llm)
    model = llm["model"]
    if (not isinstance(model, str) or not model.strip() or model.startswith("-")
            or any(c.isspace() for c in model) or "cloud" in model.lower()):
        raise ValueError("llm.modelにローカルモデル名を指定してください。")
    executable = find_ollama()
    if executable is None:
        executable = install_ollama()
    else:
        print(f"導入済みのOllamaを利用します: {executable}", flush=True)
    start_server(executable, client, config["data_dir"])
    models = client.request("/api/tags", timeout=10).get("models", [])
    aliases = {model, model + ":latest"} if ":" not in model else {model}
    available = any(entry.get("name") in aliases or entry.get("model") in aliases for entry in models)
    if not available:
        print(f"モデル {model} をダウンロードします。数GBの通信が発生する場合があります。", flush=True)
        subprocess.run([str(executable), "pull", model], env=ollama_environment(llm), check=True)
    else:
        print(f"取得済みのモデル {model} を利用します。", flush=True)
    print("Ollamaで短い文章生成を確認しています…", flush=True)
    identity = client.smoke_test()
    print("Ollama文章生成OK: " + json.dumps(identity, ensure_ascii=False), flush=True)
    return identity


def main(argv=None):
    parser = argparse.ArgumentParser(description="Windows用Ollama導入・起動・モデル準備")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("このセットアップはWindows専用です。", file=sys.stderr)
        return 1
    try:
        prepare_ollama(load_config(args.config))
        print("準備が完了しました。start_windows.cmdで操作画面を開けます。")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"セットアップを完了できませんでした: {exc}", file=sys.stderr)
        print("表示された原因を確認して再実行してください。既存のPDF・設定・モデルは削除していません。",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

