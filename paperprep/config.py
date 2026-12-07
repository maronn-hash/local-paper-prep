from pathlib import Path
import yaml

DEFAULTS = {
    "data_dir": "data", "max_chars": 5000, "ocr": "auto",
    "ocr_languages": "eng+jpn", "ocr_dpi": 200,
    "min_page_chars": 30, "max_pages": 400,
    "max_download_mb": 50, "timeout_seconds": 45,
    "request_interval_seconds": 3.1, "retries": 2,
    "user_agent": "LocalPaperPrep/0.1 (personal research)",
}

LLM_DEFAULTS = {
    "enabled": True, "base_url": "http://127.0.0.1:11434", "model": "qwen3:8b",
    "num_ctx": 16384, "num_predict": 4096, "temperature": 0,
    "timeout_seconds": 600, "retries": 2, "unit_chars": 1000,
    "input_budget_bytes": 7000, "keep_alive": "5m", "num_gpu": None,
}

CPU_RECOVERY = {
    "model": "qwen3:1.7b", "num_gpu": 0, "num_ctx": 8192,
    "num_predict": 2048, "input_budget_bytes": 4096, "unit_chars": 500,
    "timeout_seconds": 1200,
}

# Let Ollama allocate layers to the available GPU, using the lightweight model.
# Keep it loaded long enough to verify its actual VRAM placement after inference.
GPU_LIGHTWEIGHT = CPU_RECOVERY | {"num_gpu": None, "keep_alive": "5m"}

def load_config(path):
    path = Path(path).resolve()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    config = DEFAULTS | raw.get("settings", {})
    # YAML 1.1 reads the bare word off as False. Accept it as the documented option.
    if config["ocr"] is False:
        config["ocr"] = "off"
    config["base_dir"] = path.parent
    config["data_dir"] = (path.parent / config["data_dir"]).resolve()
    if config["ocr"] not in {"off", "auto", "always"}:
        raise ValueError("ocr は off / auto / always のいずれかです")
    for key in ["max_chars", "max_pages", "max_download_mb", "timeout_seconds", "ocr_dpi"]:
        if not isinstance(config[key], (int, float)) or config[key] <= 0:
            raise ValueError(f"{key} は正の数にしてください")
    if config["max_chars"] < 256:
        raise ValueError("max_chars は256以上にしてください")
    if config["request_interval_seconds"] < 0 or config["retries"] < 0:
        raise ValueError("通信間隔・再試行回数は0以上にしてください")
    sources = raw.get("sources", [])
    ids = set()
    for source in sources:
        if not source.get("id") or source["id"] in ids:
            raise ValueError("source.id は空でない一意の文字列にしてください")
        ids.add(source["id"])
        if source.get("type") not in {"local", "pdf", "html", "browser", "rss", "arxiv"}:
            raise ValueError(f"未対応の取得方法: {source.get('type')}")
        if source.get("columns", 1) not in (1, 2):
            raise ValueError("columns は1または2です")
        if source.get("kind", "general") not in {"paper", "earnings", "general"}:
            raise ValueError("kind は paper / earnings / general です")
        if source.get("max_items", 100) < 1:
            raise ValueError("max_items は1以上です")
    config["sources"] = sources
    config["llm"] = LLM_DEFAULTS | raw.get("llm", {})
    llm = config["llm"]
    if llm["num_gpu"] is not None and (type(llm["num_gpu"]) is not int or llm["num_gpu"] < -1):
        raise ValueError("llm.num_gpu は null（自動）、0（CPUのみ）、または-1以上の整数です")
    for key in ["num_ctx", "num_predict", "timeout_seconds", "unit_chars", "input_budget_bytes"]:
        if type(llm[key]) is not int or llm[key] <= 0:
            raise ValueError(f"llm.{key} は正の整数にしてください")
    if not 200 <= llm["unit_chars"] <= 3000:
        raise ValueError("llm.unit_chars は200〜3000にしてください")
    if not 3000 <= llm["input_budget_bytes"] <= llm["num_ctx"] - llm["num_predict"] - 2048:
        raise ValueError("入力予算＋出力上限＋余裕2048がnum_ctx以内になるよう設定してください")
    if type(llm["retries"]) is not int or not 0 <= llm["retries"] <= 5:
        raise ValueError("llm.retries は0〜5の整数にしてください")
    return config
