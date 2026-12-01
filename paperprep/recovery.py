"""Explicit, reversible Windows CPU recovery for inference crashes."""
import argparse
from copy import deepcopy
from pathlib import Path
import subprocess
import sys

from .config import CPU_RECOVERY, load_config
from .gui_support import ConfigFile


def create_cpu_config(source):
    """Keep relative paths valid and never replace the user's original config."""
    settings = ConfigFile(source)
    target = settings.path.with_name(settings.path.stem + ".cpu.yaml")
    if target.exists():
        existing = load_config(target)
        if any(existing["llm"].get(k) != v for k, v in CPU_RECOVERY.items()):
            raise ValueError(f"{target.name} は編集されています。別名で保存してから再実行してください。")
        return target
    import yaml
    raw = deepcopy(settings.raw)
    raw["llm"] = settings.config["llm"] | CPU_RECOVERY
    # The original file has already been validated. The fixed profile is tested
    # against load_config; exclusive creation protects existing recovery settings.
    with target.open("x", encoding="utf-8") as stream:
        stream.write(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description="軽量モデル・CPUで復旧を試し、操作画面を開く")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("この起動補助はWindows専用です。", file=sys.stderr)
        return 1
    try:
        config_path = create_cpu_config(args.config)
        config = load_config(config_path)
        print(f"復旧用設定: {config_path}", flush=True)
        print("qwen3:1.7bをCPUで動かします。初回は約1.4GBのモデル取得があります。", flush=True)
        print("ほかの大きなアプリを閉じてから実行してください。元の設定・PDFは保持します。", flush=True)
        from .windows_setup import prepare_ollama
        prepare_ollama(config)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        executable = str(pythonw) if pythonw.is_file() else sys.executable
        subprocess.Popen([executable, "-X", "utf8", "-m", "paperprep", "gui", "--config", str(config_path)],
                         cwd=config_path.parent)
        print("軽量・CPU設定で操作画面を開きました。「取得済みを要約・再開」で試せます。")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"復旧確認が完了しませんでした: {exc}", file=sys.stderr)
        print("Ollamaのserver.logと、このエラーを確認してください。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
