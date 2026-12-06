import argparse
import json
import logging
from logging.handlers import RotatingFileHandler

from .store import Store, run_lock
from .timing import timing_run, stage
from .cancellation import Cancelled, cancellation_scope

def main(argv=None):
    parser = argparse.ArgumentParser(description="PDF収集・原文抽出・ローカルLLMによる日本語翻訳と要約")
    parser.add_argument("command", choices=["gui", "run", "prepare", "summarize", "doctor", "status"])
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--force", action="store_true", help="同じPDFも再抽出（OCR等の設定変更時）")
    parser.add_argument("--document", help="summarizeの対象資料ID（省略すると最新取得版すべて）")
    parser.add_argument("--cancel-file", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.command == "gui":
        from .gui import launch
        return launch(args.config)
    config = None
    try:
        from .config import load_config
        config = load_config(args.config)
        config["data_dir"].mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(config["data_dir"] / "pipeline.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        logging.basicConfig(level=logging.INFO, handlers=[logging.StreamHandler(), handler],
                            format="%(asctime)s %(levelname)s %(message)s", force=True)
        if args.command == "doctor":
            from .ollama_client import OllamaClient
            print("Ollamaで短い文章生成を試しています…", flush=True)
            with cancellation_scope(args.cancel_file), run_lock(config["data_dir"]), timing_run(config["data_dir"], "doctor"):
                with stage("doctor"):
                    identity = OllamaClient(config["llm"]).smoke_test()
            print("Ollama文章生成OK: " + json.dumps(identity, ensure_ascii=False))
            print("短いJSON生成を確認しました。資料全体の翻訳品質・速度は未確認です。")
            return 0
        if args.command in {"run", "prepare", "summarize"}:
            if args.command == "prepare":
                config["llm"]["enabled"] = False
            with cancellation_scope(args.cancel_file):
                if args.command == "summarize":
                    from .summarize import summarize_only
                    result = summarize_only(config, args.force, args.document)
                else:
                    from .pipeline import run
                    result = run(config, args.force)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print("確認画面: " + str(config["data_dir"] / "index.html"))
            print("資料ごとの処理状況と翻訳・要約は確認画面に表示しています。")
            return 1 if result["errors"] else 0
        store = Store(config["data_dir"])
        try:
            for row in store.versions():
                print(f"{row['doc_id']} {row['status']:12s} {row['title']} {row['sha'][:12]}")
        finally:
            store.close()
        return 0
    except (Cancelled, KeyboardInterrupt):
        logging.info("停止しました。保存済みの処理から再開できます。")
        if config:
            from .dashboard import build_dashboard
            try:
                with run_lock(config["data_dir"]):
                    store = Store(config["data_dir"])
                    try:
                        build_dashboard(store)
                    finally:
                        store.close()
            except Exception:
                logging.exception("停止後の結果一覧を更新できませんでした")
        return 130
    except Exception as exc:
        logging.error("実行できませんでした: %s", exc)
        return 1
