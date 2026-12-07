"""Separate, reversible lightweight CPU and GPU launch profiles for Windows."""
import argparse
from copy import deepcopy
from pathlib import Path
import subprocess
import sys

from .config import CPU_RECOVERY, GPU_LIGHTWEIGHT, load_config
from .gui_support import ConfigFile
from .ollama_client import OllamaClient


def create_cpu_config(source):
    return create_launch_config(source, gpu=False)


def create_launch_config(source, gpu=False):
    """Keep relative paths valid and never replace the user's original config."""
    settings = ConfigFile(source)
    profile = GPU_LIGHTWEIGHT if gpu else CPU_RECOVERY
    target = settings.path.with_name(settings.path.stem + (".gpu.yaml" if gpu else ".cpu.yaml"))
    if target.exists():
        existing = load_config(target)
        if any(existing["llm"].get(k) != v for k, v in profile.items()):
            raise ValueError(f"{target.name} は編集されています。別名で保存してから再実行してください。")
        return target
    import yaml
    raw = deepcopy(settings.raw)
    raw["llm"] = settings.config["llm"] | profile
    # The original file has already been validated. The fixed profile is tested
    # against load_config; exclusive creation protects existing recovery settings.
    with target.open("x", encoding="utf-8") as stream:
        stream.write(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
    return target


def verify_gpu_placement(config):
    """Check the requested model, not an unrelated model using the same server."""
    client = OllamaClient(config["llm"])
    model = config["llm"]["model"]
    aliases = {model, model + ":latest"} if ":" not in model else {model}
    response = client.request("/api/ps", timeout=10)
    models = response.get("models", []) if isinstance(response, dict) else []
    if isinstance(models, list):
        for entry in models:
            if not isinstance(entry, dict):
                continue
            if entry.get("name") not in aliases and entry.get("model") not in aliases:
                continue
            vram = entry.get("size_vram")
            if type(vram) is int and vram > 0:
                print(f"GPUメモリへの配置を確認: {model} / {vram / 1024**2:.0f} MiB", flush=True)
                print("CPUとの併用の場合があります。これは今回の動作確認時点の状態です。", flush=True)
                return
    raise RuntimeError("文章生成は成功しましたが、対象モデルのGPUメモリ使用を確認できませんでした。"
                       "CPUで実行された、またはモデルが解放された可能性があります。"
                       "ollama ps とOllamaのserver.log、GPUドライバーを確認してください。"
                       "GPU起動成功として画面を開くことはしません。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="軽量モデルで動作確認し、操作画面を開く")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--gpu", action="store_true", help="GPU自動選択の別設定を作り、GPU配置も確認する")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("この起動補助はWindows専用です。", file=sys.stderr)
        return 1
    try:
        config_path = create_launch_config(args.config, gpu=True) if args.gpu else create_cpu_config(args.config)
        config = load_config(config_path)
        print(f"復旧用設定: {config_path}", flush=True)
        mode = "GPU自動選択" if args.gpu else "CPU"
        print(f"qwen3:1.7bを{mode}で動かします。未取得ならモデルをダウンロードします。", flush=True)
        print("ほかの大きなアプリを閉じてから実行してください。元の設定・PDFは保持します。", flush=True)
        from .windows_setup import prepare_ollama
        prepare_ollama(config)
        if args.gpu:
            verify_gpu_placement(config)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        executable = str(pythonw) if pythonw.is_file() else sys.executable
        subprocess.Popen([executable, "-X", "utf8", "-m", "paperprep", "gui", "--config", str(config_path)],
                         cwd=config_path.parent)
        print(f"軽量・{mode}設定で操作画面を開きました。「取得済みを要約・再開」で試せます。")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"復旧確認が完了しませんでした: {exc}", file=sys.stderr)
        print("Ollamaのserver.logと、このエラーを確認してください。", file=sys.stderr)
        if args.gpu:
            print("GPUの利用には対応するドライバーとOllamaのGPU検出が必要です。"
                  "CPUで切り分ける場合は scripts/recover_cpu_windows.cmd を使えます。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
