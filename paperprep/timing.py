"""Per-run wall time, with exclusive nested stages and crash-readable snapshots."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
import json
import logging
import time
import uuid

from .cancellation import Cancelled
from .store import now, write_json

LABELS = {
    "discover": "取得先の確認・収集",
    "download": "PDF取得・読み込み",
    "extract": "本文・表の抽出",
    "ocr": "OCR（画像の文字認識）",
    "prepare": "データ準備・保存",
    "connect": "Ollama接続・モデル確認",
    "translate": "翻訳・要点抽出",
    "summarize": "全体の要約",
    "report": "結果画面の作成",
    "doctor": "Ollama動作確認",
    "other": "その他・処理の切り替え",
}
_current = ContextVar("paperprep_timing", default=None)


class RunTiming:
    def __init__(self, root, command, clock=None):
        self.clock = clock or time.monotonic
        self.started = self.last = self.clock()
        self.path = Path(root) / "last_timing.json"
        self.stack = []
        self.data = {"schema_version": 1, "run_id": uuid.uuid4().hex,
                     "command": command, "started_at": now(), "state": "running",
                     "stages": {k: {"seconds": 0.0, "calls": 0, "errors": 0,
                                    "cache_hits": 0} for k in LABELS}}
        self.publish()

    def charge(self):
        instant = self.clock()
        key = self.stack[-1][0] if self.stack else "other"
        self.data["stages"][key]["seconds"] += max(0.0, instant - self.last)
        self.last = instant

    def publish(self):
        self.data.update(elapsed_seconds=max(0.0, self.last - self.started),
                         sampled_monotonic=self.last,
                         current=self.stack[-1][0] if self.stack else "other",
                         detail=self.stack[-1][1] if self.stack else "")
        try:
            write_json(self.path, self.data)
        except OSError as exc:
            # Diagnostics must not break PDF processing or mask its original error.
            logging.warning("工程時間を保存できませんでした: %s", exc)

    def finish(self, state):
        self.charge()
        self.data.update(state=state, finished_at=now())
        self.publish()


@contextmanager
def timing_run(root, command):
    report = RunTiming(root, command)
    token = _current.set(report)
    try:
        yield report
    except (Cancelled, KeyboardInterrupt):
        report.finish("cancelled")
        raise
    except BaseException:
        report.finish("error")
        raise
    else:
        report.finish("completed_with_errors" if report.data.get("errors") else "completed")
    finally:
        _current.reset(token)


@contextmanager
def stage(key, detail=""):
    report = _current.get()
    if report is None:
        yield
        return
    report.charge()
    # A nested stage keeps the enclosing document name unless given its own detail.
    detail = detail or (report.stack[-1][1] if report.stack else "")
    report.stack.append((key, str(detail)))
    entry = report.data["stages"][key]
    entry["calls"] += 1
    report.publish()
    try:
        yield
    except (Cancelled, KeyboardInterrupt):
        raise
    except BaseException:
        entry["errors"] += 1
        raise
    finally:
        report.charge()
        report.stack.pop()
        report.publish()


def timed(key):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            with stage(key):
                return fn(*args, **kwargs)
        return wrapped
    return decorate


def timed_items(items, detail):
    iterator = iter(items)
    while True:
        with stage("discover", detail):
            try:
                item = next(iterator)
            except StopIteration:
                return
        yield item


def cache_hit():
    report = _current.get()
    if report and report.stack:
        report.data["stages"][report.stack[-1][0]]["cache_hits"] += 1


def read_timing(root):
    try:
        value = json.loads((Path(root) / "last_timing.json").read_text(encoding="utf-8"))
        if value.get("schema_version") == 1 and isinstance(value.get("stages"), dict):
            return value
    except (OSError, ValueError, AttributeError):
        pass
    return None


def display_times(record, live=False, clock=None):
    """Extrapolate only a currently owned worker; saved/running records stay frozen."""
    values = {k: dict(v) for k, v in record["stages"].items() if k in LABELS}
    elapsed = record["elapsed_seconds"]
    if live and record["state"] == "running":
        delta = max(0.0, (clock or time.monotonic)() - record["sampled_monotonic"])
        values[record["current"]]["seconds"] += delta
        elapsed += delta
    return elapsed, sorted(values.items(), key=lambda pair: pair[1]["seconds"], reverse=True)


def duration(seconds):
    if seconds < 60:
        return f"{seconds:.1f}秒"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}時間 " if hours else "") + f"{minutes}分 {seconds:02d}秒"
