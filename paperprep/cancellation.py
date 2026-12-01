"""Cooperative cancellation shared by CLI workers and the desktop UI."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_stop_file = ContextVar("paperprep_stop_file", default=None)


class Cancelled(KeyboardInterrupt):
    """Like Ctrl+C: must not be swallowed by per-document error handling."""


def check_cancelled():
    path = _stop_file.get()
    if path is not None and path.exists():
        raise Cancelled("停止しました。保存済みの処理から再開できます。")


@contextmanager
def cancellation_scope(path=None):
    token = _stop_file.set(Path(path) if path else None)
    try:
        check_cancelled()
        yield
    finally:
        _stop_file.reset(token)
