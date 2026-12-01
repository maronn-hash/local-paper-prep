"""Desktop services. Importing this module requires only the standard library."""
from pathlib import Path
import hashlib
import json
import os
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
from .store import atomic_write


class ConfigFile:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.reload()

    def reload(self):
        import yaml
        from .config import load_config
        content = self.path.read_bytes()
        self.config = load_config(self.path)
        self.raw = yaml.safe_load(content) or {}
        self.fingerprint = hashlib.sha256(content).hexdigest()

    def save(self, raw):
        import yaml
        from .config import load_config
        current = self.path.read_bytes()
        if hashlib.sha256(current).hexdigest() != self.fingerprint:
            raise ValueError("設定ファイルが外部で変更されています。「再読込」してから編集してください。")
        content = yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
        fd, name = tempfile.mkstemp(dir=self.path.parent, suffix=".yaml")
        os.close(fd)
        try:
            Path(name).write_text(content, encoding="utf-8")
            load_config(name)  # Validate before replacing the working configuration.
            atomic_write(self.path.with_suffix(self.path.suffix + ".bak"), current)
            atomic_write(self.path, content)
        finally:
            Path(name).unlink(missing_ok=True)
        self.reload()


def import_pdf(path, folder, max_mb=50):
    """Copy a PDF without ever replacing a different file of the same name."""
    path, folder = Path(path), Path(folder)
    if path.suffix.lower() != ".pdf":
        raise ValueError("PDFファイルを選択してください。")
    if path.stat().st_size > max_mb * 1024 * 1024:
        raise ValueError(f"{path.name}: サイズ上限 {max_mb} MB を超えています。")
    with path.open("rb") as stream:
        if not stream.read(1024).lstrip().startswith(b"%PDF-"):
            raise ValueError(f"{path.name}: PDFの形式を確認できません。")
    folder.mkdir(parents=True, exist_ok=True)
    content = path.read_bytes()
    target = folder / (path.stem + ".pdf")
    index = 1
    while True:
        try:
            with target.open("xb") as stream:
                stream.write(content)
            return target, True
        except FileExistsError:
            if target.read_bytes() == content:
                return target, False
            index += 1
            target = folder / f"{path.stem} ({index}).pdf"


def document_rows(root):
    """Read an existing catalog without creating or upgrading a database."""
    database = Path(root) / "catalog.sqlite3"
    if not database.is_file():
        return []
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute('''SELECT v.*, d.title, d.kind FROM versions v
            JOIN documents d ON d.id=v.doc_id WHERE v.sha=d.current_sha
            ORDER BY v.created_at DESC''').fetchall()
        result = []
        for row in rows:
            item = dict(row)
            state_path = Path(item["directory"]) / "llm_status.json"
            try:
                item["llm"] = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
            except (OSError, ValueError):
                item["llm"] = {"state": "unknown"}
            result.append(item)
        return result
    finally:
        connection.close()


def result_file(row, name):
    base = Path(row["directory"]).resolve()
    if name == "original.pdf":
        target = base / name
    else:
        state = row.get("llm", {})
        if not state.get("state", "").startswith("completed") or not state.get("report_path"):
            raise ValueError("この資料の日本語訳・要約はまだ完成していません。")
        report = (base / state["report_path"]).resolve()
        target = report if name == "report.html" else report.parent / name
    target = target.resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise ValueError("結果ファイルが見つかりません。資料を再処理してください。")
    return target


class Worker:
    """One subprocess, with UTF-8 output and a cooperative stop request."""
    def __init__(self):
        self.events = queue.Queue()
        self.active = False
        self.process = None
        self.stop_path = None

    def start(self, arguments, cwd):
        if self.active:
            raise RuntimeError("処理中です。完了または停止を待ってください。")
        temp = tempfile.TemporaryDirectory(prefix="paperprep-gui-")
        self.stop_path = Path(temp.name) / "stop"
        self.active = True
        executable = Path(sys.executable)
        if os.name == "nt" and executable.stem.lower() == "pythonw":
            executable = executable.with_name("python.exe")
        command = [str(executable), "-X", "utf8", "-u", "-m", "paperprep", *arguments,
                   "--cancel-file", str(self.stop_path)]
        environment = os.environ.copy()
        environment["PYTHONUTF8"] = "1"
        environment["PYTHONIOENCODING"] = "utf-8"
        # Launching from another config directory must still find an unpacked project.
        package_root = str(Path(__file__).resolve().parent.parent)
        environment["PYTHONPATH"] = package_root + os.pathsep + environment.get("PYTHONPATH", "")

        def run():
            code = 1
            try:
                self.process = subprocess.Popen(command, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    errors="replace", creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                for line in self.process.stdout:
                    self.events.put(("log", line))
                self.process.stdout.close()
                code = self.process.wait()
            except Exception as exc:
                self.events.put(("log", f"実行できませんでした: {exc}\n"))
            finally:
                temp.cleanup()
                self.events.put(("done", code))
        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        if self.active and self.stop_path is not None:
            try:
                self.stop_path.touch()
            except FileNotFoundError:
                pass  # Already finished; the UI will receive the queued done event.
