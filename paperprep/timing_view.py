"""Read-only timing tab; polling never starts another pipeline."""
import tkinter as tk
from tkinter import ttk

from .timing import LABELS, read_timing, display_times, duration


class TimingView:
    def __init__(self, parent):
        self.headline = tk.StringVar(value="工程時間: まだ記録がありません")
        self.detail = tk.StringVar()
        self.path = None
        self.ignored_run = None
        self.waiting = False
        ttk.Label(parent, textvariable=self.headline, wraplength=940,
                  font=("Yu Gothic UI", 12, "bold")).pack(anchor="w", pady=(0, 8))
        ttk.Label(parent, textvariable=self.detail, wraplength=940).pack(anchor="w", pady=(0, 12))
        columns = ("stage", "seconds", "share", "cache", "errors")
        table_frame = ttk.Frame(parent)
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings", height=11)
        scroll = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        for key, label, width in zip(columns,
                ("工程（時間の長い順）", "所要時間", "全体に占める割合", "保存済み結果の再利用", "工程内の失敗回数"),
                (260, 130, 150, 170, 150)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, minwidth=80)
        self.table.pack(fill="both", expand=True)
        ttk.Label(parent, text="今回の実行全体の合計です。OCR時間は本文・表の抽出時間から分けています。\n"
                  "翻訳・要約にはモデル読み込み、応答待ち、検証・再試行を含みます。残り時間の予測ではありません。\n"
                  "取得先によっては一覧確認時にPDFも取得するため、その時間は「取得先の確認・収集」に含まれます。",
                  wraplength=940, style="Muted.TLabel").pack(anchor="w", pady=(12, 0))

    def begin(self, root):
        self.path = root
        previous = read_timing(root)
        self.ignored_run = previous.get("run_id") if previous else None
        self.waiting = True
        self.table.delete(*self.table.get_children())
        self.headline.set("工程時間: 開始を待っています…")
        self.detail.set("")

    def refresh(self, root, active=False):
        if root != self.path:
            self.path, self.ignored_run, self.waiting = root, None, False
        record = read_timing(root)
        if not record or (self.ignored_run and record.get("run_id") == self.ignored_run):
            if not active:
                self.headline.set("工程時間: 今回の記録はありません" if self.waiting else "工程時間: まだ記録がありません")
                self.detail.set("")
                self.table.delete(*self.table.get_children())
            return
        self.waiting = False
        elapsed, rows = display_times(record, live=active)
        running = record["state"] == "running"
        if running and active:
            label = "処理中: " + LABELS.get(record["current"], record["current"])
        else:
            label = {"completed": "完了", "completed_with_errors": "一部失敗",
                     "error": "失敗", "cancelled": "中止"}.get(record["state"], "保存時点の記録（終了未確認）")
        self.headline.set(f"{label} ｜ 全体 {duration(elapsed)}")
        slowest = rows[0] if rows else None
        note = f"最も時間がかかった工程: {LABELS[slowest[0]]}（{duration(slowest[1]['seconds'])}）" if slowest and elapsed else ""
        self.detail.set(record.get("detail", "") if running and active else
                        f"{note}\n実行: {record.get('command', '')} / 開始: {record.get('started_at', '')}")
        self.table.delete(*self.table.get_children())
        for key, entry in rows:
            if not entry["calls"] and entry["seconds"] < 0.001:
                continue
            seconds = entry["seconds"]
            self.table.insert("", "end", iid=key, values=(LABELS[key], duration(seconds),
                f"{seconds / elapsed * 100:.1f}%" if elapsed else "—",
                entry["cache_hits"] if key in {"translate", "summarize"} else "—", entry["errors"]))
