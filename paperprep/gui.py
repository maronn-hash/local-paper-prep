"""Native desktop controls for the local PDF pipeline."""
from copy import deepcopy
from pathlib import Path
import json
import queue
import re
import shutil
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
import webbrowser

from .gui_support import ConfigFile, Worker, document_rows, import_pdf, result_file
from .jobs import FIELDS
from .timing_view import TimingView

KINDS = {"一般資料": "general", "論文": "paper", "決算資料": "earnings"}
STATES = {"completed": "完了", "completed_with_warnings": "完了・要確認",
          "running": "翻訳・要約中", "cancelled": "停止・再開できます",
          "error": "失敗・再実行できます", "connection_error": "Ollama接続待ち",
          "unknown": "状態を確認できません"}
PREP = {"ready": "抽出済み", "needs_review": "抽出済み・要確認", "error": "抽出失敗"}


class App:
    def __init__(self, root, config_path):
        self.root = root
        self.worker = Worker()
        self.command = None
        self.settings = None
        self.rows = {}
        self.close_after_stop = False
        self.blocked = []
        self.config_path = tk.StringVar(value=str(Path(config_path).resolve()))
        self.status = tk.StringVar(value="起動しています…")
        self.summary = tk.StringVar()
        self.import_kind = tk.StringVar(value="論文")
        self.kind_help = tk.StringVar()
        root.title("資料の書斎 — ローカルLLM")
        root.geometry("1080x790")
        root.minsize(900, 680)
        root.configure(bg="#f5f2fa")
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Yu Gothic UI", 10), background="#f5f2fa", foreground="#30283d")
        style.configure("TButton", padding=(12, 8))
        style.configure("Accent.TButton", background="#72529b", foreground="white")
        style.map("Accent.TButton", background=[("active", "#5e4084"), ("disabled", "#b5a8c6")])
        style.configure("Treeview", background="white", fieldbackground="white", rowheight=32)
        style.configure("Treeview.Heading", padding=7)
        style.configure("TNotebook.Tab", padding=(20, 10))
        style.configure("Title.TLabel", font=("Yu Gothic UI", 24, "bold"))
        style.configure("Muted.TLabel", foreground="#776d84")
        outer = ttk.Frame(root, padding=22)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="資料の書斎", style="Title.TLabel").pack(anchor="w")
        ttk.Label(outer, text="論文も、決算資料も。集めて、訳して、自分の理解へ。",
                  style="Muted.TLabel").pack(anchor="w", pady=(3, 16))
        configbar = ttk.Frame(outer)
        configbar.pack(fill="x", pady=(0, 12))
        ttk.Label(configbar, text="設定ファイル").pack(side="left", padx=(0, 8))
        ttk.Entry(configbar, textvariable=self.config_path, state="readonly").pack(side="left", fill="x", expand=True)
        self.button(configbar, "選ぶ", self.choose_config).pack(side="left", padx=6)
        self.button(configbar, "再読込", self.reload).pack(side="left")
        self.tabs = ttk.Notebook(outer)
        self.tabs.pack(fill="both", expand=True)
        self.work = ttk.Frame(self.tabs, padding=18)
        self.results = ttk.Frame(self.tabs, padding=18)
        self.sources = ttk.Frame(self.tabs, padding=18)
        self.options = ttk.Frame(self.tabs, padding=18)
        self.timings = ttk.Frame(self.tabs, padding=18)
        for frame, title in [(self.work, "実行"), (self.results, "資料・結果"),
                             (self.sources, "取得元"), (self.options, "LLM設定・使い方"), (self.timings, "工程時間")]:
            self.tabs.add(frame, text=title)
        self.timing_view = TimingView(self.timings)
        self.timing_last_poll = 0.0
        self.build_work()
        self.build_results()
        self.build_sources()
        self.build_options()
        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(14, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=900).pack(anchor="w")
        self.progress = ttk.Progressbar(footer, mode="indeterminate")
        self.progress.pack(fill="x", pady=(6, 0))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.reload()
        self.timer = root.after(100, self.poll)

    def button(self, parent, text, callback, primary=False, block=True):
        widget = ttk.Button(parent, text=text, command=lambda: self.safe(callback),
                            style="Accent.TButton" if primary else "TButton")
        if block:
            self.blocked.append(widget)
        return widget

    def safe(self, callback):
        try:
            return callback()
        except Exception as exc:
            messagebox.showerror("確認してください", str(exc), parent=self.root)

    def build_work(self):
        ttk.Label(self.work, text="1  PDFを用意する", font=("Yu Gothic UI", 13, "bold")).pack(anchor="w")
        row = ttk.Frame(self.work)
        row.pack(fill="x", pady=(10, 18))
        ttk.Label(row, text="資料の種類").pack(side="left", padx=(0, 10))
        self.kind_choice = ttk.Combobox(row, textvariable=self.import_kind, values=list(KINDS), state="readonly", width=12)
        self.kind_choice.pack(side="left")
        self.kind_choice.bind("<<ComboboxSelected>>", lambda event: self.update_kind_help())
        self.button(row, "PDFを追加…", self.add_pdfs).pack(side="left", padx=10)
        ttk.Label(row, text="元のPDFは残して、取込先へコピーします。", style="Muted.TLabel").pack(side="left")
        self.update_kind_help()
        ttk.Label(self.work, textvariable=self.kind_help, wraplength=950,
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 12))
        ttk.Label(self.work, text="2  処理を選ぶ", font=("Yu Gothic UI", 13, "bold")).pack(anchor="w")
        actions = ttk.Frame(self.work)
        actions.pack(fill="x", pady=(10, 8))
        self.button(actions, "収集して日本語要約", lambda: self.start("run"), True).pack(side="left", padx=(0, 8))
        self.button(actions, "取得・抽出だけ", lambda: self.start("prepare")).pack(side="left", padx=(0, 8))
        self.button(actions, "取得済みを要約・再開", lambda: self.start("summarize")).pack(side="left")
        tools = ttk.Frame(self.work)
        tools.pack(fill="x", pady=(0, 8))
        self.button(tools, "Ollama動作確認", lambda: self.start("doctor")).pack(side="left", padx=(0, 8))
        self.button(tools, "結果一覧を開く", self.open_dashboard, block=False).pack(side="left", padx=(0, 8))
        self.stop_button = self.button(tools, "処理を停止", self.stop, block=False)
        self.stop_button.pack(side="right")
        self.stop_button.state(["disabled"])
        ttk.Label(self.work, textvariable=self.summary, wraplength=950, style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
        ttk.Label(self.work, text="進行状況", font=("Yu Gothic UI", 11, "bold")).pack(anchor="w", pady=(3, 6))
        ttk.Label(self.work, textvariable=self.timing_view.headline, wraplength=950).pack(anchor="w")
        ttk.Label(self.work, textvariable=self.timing_view.detail, wraplength=950, style="Muted.TLabel").pack(anchor="w", pady=(0, 5))
        self.log = ScrolledText(self.work, height=10, wrap="word", bg="#ffffff", fg="#30283d",
                                relief="flat", font=("Yu Gothic UI", 10), state="disabled")
        self.log.pack(fill="both", expand=True)
        ttk.Label(self.work, text="停止は現在の通信・PDF処理の区切りで反映されます。保存済みの翻訳は次回に再利用します。",
                  wraplength=950, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    def build_results(self):
        bar = ttk.Frame(self.results)
        bar.pack(fill="x", pady=(0, 10))
        for title, action in [("再表示", self.refresh_results), ("選択した資料を要約", self.summarize_selected),
                              ("日本語訳・要約を読む", lambda: self.open_result("report.html")),
                              ("原文PDF", lambda: self.open_result("original.pdf")),
                              ("要約を保存…", lambda: self.export_result("summary_ja.md"))]:
            self.button(bar, title, action, block=title == "選択した資料を要約").pack(side="left", padx=(0, 6))
        cols = ("title", "kind", "prep", "llm", "progress")
        self.documents = ttk.Treeview(self.results, columns=cols, show="headings", selectmode="browse")
        for key, label, width in zip(cols, ["資料名", "種類", "PDF抽出", "日本語訳・要約", "翻訳済み"], [320, 80, 130, 170, 90]):
            self.documents.heading(key, text=label)
            self.documents.column(key, width=width, minwidth=60)
        scroll = ttk.Scrollbar(self.results, command=self.documents.yview)
        self.documents.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.documents.pack(fill="both", expand=True)
        self.documents.bind("<Double-1>", lambda event: self.safe(lambda: self.open_result("report.html")))
        bottom = ttk.Frame(self.results)
        bottom.pack(fill="x", pady=(10, 0))
        self.button(bottom, "抽出文を確認", self.open_extracted, block=False).pack(side="left", padx=(0, 8))
        self.button(bottom, "日本語訳を保存…", lambda: self.export_result("translation_ja.md"), block=False).pack(side="left")
        ttk.Label(bottom, text="抽出文は要約前でも別ウィンドウで確認できます。",
                  style="Muted.TLabel", wraplength=460).pack(side="left", padx=12)

    def build_sources(self):
        bar = ttk.Frame(self.sources)
        bar.pack(fill="x", pady=(0, 10))
        for label, action in [("取得元を追加", lambda: self.source_dialog()),
                              ("編集", self.edit_source), ("有効／無効", self.toggle_source),
                              ("一覧から削除", self.remove_source)]:
            self.button(bar, label, action).pack(side="left", padx=(0, 8))
        cols = ("enabled", "id", "type", "kind", "location")
        self.source_list = ttk.Treeview(self.sources, columns=cols, show="headings", selectmode="browse")
        for key, label, width in zip(cols, ["収集", "名前", "取得方法", "種類", "URL・フォルダー・検索式"], [60, 130, 90, 80, 440]):
            self.source_list.heading(key, text=label)
            self.source_list.column(key, width=width, minwidth=50)
        self.source_list.pack(fill="both", expand=True)
        ttk.Label(self.sources, text="有効な取得元を実行時に収集します。企業IRのURLは対象企業の実際のページに変更してください。\n"
                  "browser はJavaScriptで表示されるリンク用です。詳細なセレクター等はconfig.yamlでも設定できます。",
                  wraplength=950, style="Muted.TLabel").pack(anchor="w", pady=(12, 0))

    def build_options(self):
        self.fields = {}
        for index, (key, label) in enumerate([("model", "Ollamaモデル名"), ("base_url", "Ollama接続先"),
                                              ("timeout_seconds", "応答の待ち時間（秒）")]):
            ttk.Label(self.options, text=label).grid(row=index, column=0, sticky="w", pady=8)
            value = tk.StringVar()
            ttk.Entry(self.options, textvariable=value, width=54).grid(row=index, column=1, sticky="ew", padx=18)
            self.fields[key] = value
        self.llm_enabled = tk.BooleanVar(value=True)
        self.cpu_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.options, text="「収集して日本語要約」で翻訳・要約まで実行する",
                        variable=self.llm_enabled).grid(row=3, column=0, columnspan=2, sticky="w", pady=8)
        ttk.Checkbutton(self.options, text="CPUのみで実行する（GPUを使わない・低速）",
                        variable=self.cpu_only).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        buttons = ttk.Frame(self.options)
        buttons.grid(row=5, column=0, columnspan=2, sticky="w", pady=6)
        self.button(buttons, "LLM設定を保存", self.save_options).pack(side="left", padx=(0, 8))
        self.button(buttons, "軽量・CPU設定を保存", lambda: self.save_options(recovery=True)).pack(side="left")
        instructions = (
            "はじめて使うとき\n"
            "1. Python 3.11以降を用意します。\n"
            "2. scripts/setup_windows.cmdでOllamaの導入・起動とモデルの準備をまとめて行います。\n"
            "3. この画面の「Ollama動作確認」で、短い文章生成まで確認します。\n"
            "4. PDFを追加して「収集して日本語要約」を押します。\n\n"
            "GPUで異常終了する場合：scripts/recover_cpu_windows.cmdで軽量モデルの準備と起動を行えます。\n"
            "「軽量・CPU設定を保存」はqwen3:1.7b・入力容量8192へ変更します（モデル取得は別途必要）。\n"
            "モデル名を変更した場合は、そのモデルをOllamaにダウンロードしてから使います。\n"
            "ここからモデルを自動ダウンロードすることはありません。\n"
            "LLM設定の変更は「保存」してから実行してください。\n\n"
            "結果は選択中の設定のdata_dirに自動保存します。要約・日本語訳は別の場所にも保存できます。\n"
            "図・グラフの意味の解析には未対応です。要約の数値や表現は原文と照合してください。"
        )
        ttk.Label(self.options, text=instructions, justify="left", wraplength=900, style="Muted.TLabel").grid(
            row=6, column=0, columnspan=2, sticky="nw", pady=10)
        self.options.columnconfigure(1, weight=1)

    def update_kind_help(self):
        fields = FIELDS[KINDS[self.import_kind.get()]]
        self.kind_help.set("要約で整理する項目：" + " ／ ".join(fields) + "\n使うLLMはどの種類も共通です。")

    def require_config(self):
        if self.settings is None:
            raise ValueError("設定を読み込めません。セットアップ後に設定ファイルを選び、「再読込」してください。")
        return self.settings

    def ensure_idle(self):
        if self.worker.active:
            raise ValueError("処理中は設定を変更できません。完了または停止を待ってください。")

    def choose_config(self):
        self.ensure_idle()
        path = filedialog.askopenfilename(parent=self.root, title="設定を選択",
                    initialdir=str(Path(self.config_path.get()).parent), filetypes=[("YAML", "*.yaml *.yml")])
        if path:
            self.config_path.set(path)
            self.reload()

    def reload(self):
        self.ensure_idle()
        try:
            self.settings = ConfigFile(self.config_path.get())
        except Exception as exc:
            self.settings = None
            self.status.set("設定を読み込めません。下のログをご確認ください。")
            self.append_log(f"設定読込エラー: {exc}\n初回はscripts/setup_windows.cmdを実行してください。\n")
            return
        self.sync_config()
        self.refresh_results()
        self.status.set("準備できました。PDFを追加するか、登録した取得元から収集できます。")

    def sync_config(self):
        config = self.require_config().config
        for key, variable in self.fields.items():
            variable.set(str(config["llm"][key]))
        self.llm_enabled.set(config["llm"]["enabled"])
        self.cpu_only.set(config["llm"].get("num_gpu") == 0)
        self.source_list.delete(*self.source_list.get_children())
        for source in config["sources"]:
            self.source_list.insert("", "end", iid=source["id"], values=(
                "有効" if source.get("enabled", True) else "無効", source["id"], source["type"],
                next((k for k, v in KINDS.items() if v == source.get("kind", "general")), "一般資料"),
                source.get("url") or source.get("path") or source.get("query", "")))
        count = sum(bool(s.get("enabled", True)) for s in config["sources"])
        self.summary.set(f"モデル: {config['llm']['model']}　／　有効な取得元: {count}件　／　"
                         f"収集後の要約: {'ON' if config['llm']['enabled'] else 'OFF'}\n"
                         f"実行設定: {'CPUのみ' if self.cpu_only.get() else 'GPU自動／個別設定'}　"
                         f"入力容量: {config['llm']['num_ctx']}　／　保存先: {config['data_dir']}")

    def save_options(self, recovery=False):
        self.ensure_idle()
        settings = self.require_config()
        from .ollama_client import OllamaClient
        llm = settings.config["llm"] | {key: v.get().strip() for key, v in self.fields.items()}
        if not llm["model"]:
            raise ValueError("モデル名を入力してください。")
        llm["timeout_seconds"] = int(llm["timeout_seconds"])
        llm["enabled"] = self.llm_enabled.get()
        if self.cpu_only.get():
            llm["num_gpu"] = 0
        elif llm.get("num_gpu") == 0:
            llm["num_gpu"] = None
        if recovery:
            from .config import CPU_RECOVERY
            llm.update(CPU_RECOVERY)
        OllamaClient(llm)  # Validate the loopback endpoint without contacting it.
        raw = deepcopy(settings.raw)
        raw["llm"] = llm
        settings.save(raw)
        self.sync_config()
        self.status.set("軽量・CPU設定を保存しました。モデル未取得の場合はセットアップを再実行してください。"
                        if recovery else "LLM設定を保存しました。「Ollama動作確認」で文章生成を試せます。")

    def add_pdfs(self):
        self.ensure_idle()
        settings = self.require_config()
        kind = KINDS[self.import_kind.get()]
        candidates = [s for s in settings.config["sources"] if s["type"] == "local"
                      and s.get("enabled", True) and s.get("kind", "general") == kind
                      and s.get("glob", "*.pdf") == "*.pdf"]
        source = candidates[0] if candidates else None
        paths = filedialog.askopenfilenames(parent=self.root, title="取り込むPDFを選択",
                                            filetypes=[("PDF", "*.pdf")])
        if not paths:
            return
        if source is None:
            raw = deepcopy(settings.raw)
            existing = {s["id"] for s in raw.get("sources", [])}
            source_id = "gui-" + kind
            while source_id in existing:
                source_id += "-new"
            source = {"id": source_id, "type": "local", "enabled": True,
                      "path": "inbox/" + source_id, "kind": kind, "glob": "*.pdf"}
            raw.setdefault("sources", []).append(source)
            settings.save(raw)
            self.sync_config()
        folder = (settings.path.parent / source["path"]).resolve()
        count, errors = 0, []
        for path in paths:
            try:
                target, copied = import_pdf(path, folder, settings.config["max_download_mb"])
                count += int(copied)
                self.append_log(f"{'追加' if copied else '取込済み'}: {target}\n")
            except Exception as exc:
                errors.append(str(exc))
        self.status.set(f"PDFを{count}件追加しました。「収集して日本語要約」または「取得・抽出だけ」で処理します。")
        if errors:
            raise ValueError("一部のPDFを追加できませんでした:\n" + "\n".join(errors))

    def start(self, command, document_id=None):
        self.ensure_idle()
        settings = self.require_config()
        if self.fields["model"].get().strip() != settings.config["llm"]["model"] or any(
            self.fields[k].get().strip() != str(settings.config["llm"][k]) for k in ("base_url", "timeout_seconds")
        ) or self.llm_enabled.get() != settings.config["llm"]["enabled"] or (
            self.cpu_only.get() != (settings.config["llm"].get("num_gpu") == 0)
        ):
            raise ValueError("LLM設定に未保存の変更があります。「LLM設定を保存」または「再読込」をしてください。")
        if command in ("run", "prepare") and not any(s.get("enabled", True) for s in settings.config["sources"]):
            raise ValueError("有効な取得元がありません。PDFを追加するか、取得元を有効にしてください。")
        # Refuse changes made in an external editor rather than displaying stale settings.
        latest = ConfigFile(settings.path)
        if latest.fingerprint != settings.fingerprint:
            raise ValueError("設定ファイルが変更されています。「再読込」してから実行してください。")
        arguments = [command, "--config", str(settings.path)]
        if document_id:
            arguments += ["--document", document_id]
        self.worker.start(arguments, settings.path.parent)
        self.timing_view.begin(settings.config["data_dir"])
        self.command = command
        for button in self.blocked:
            button.state(["disabled"])
        self.stop_button.state(["!disabled"])
        self.progress.start(12)
        self.tabs.select(self.work)
        self.status.set({"run": "取得・抽出・翻訳を実行中…", "prepare": "PDF取得・抽出中…",
                         "summarize": "取得済み資料を翻訳・要約中…", "doctor": "Ollamaで短い文章生成を確認中…"}[command])
        self.append_log(f"\n── {command} 開始 ──\n")

    def stop(self):
        if self.worker.active:
            self.worker.stop()
            self.stop_button.state(["disabled"])
            self.status.set("停止を待っています。現在の通信・PDF処理が終わるまでお待ちください。")

    def poll(self):
        for _ in range(150):
            try:
                event, value = self.worker.events.get_nowait()
            except queue.Empty:
                break
            if event == "log":
                self.append_log(value)
            else:
                self.worker.active = False
                self.progress.stop()
                for button in self.blocked:
                    button.state(["!disabled"])
                self.stop_button.state(["disabled"])
                success = ("Ollamaで短い文章生成を確認できました。資料全体の処理はこれから確認します。" if self.command == "doctor"
                           else "完了しました。資料・結果タブで内容を確認できます。")
                self.status.set(success if value == 0 else
                                "停止しました。次回は保存済みの処理から再開します。" if value == 130 else
                                "処理が完了しませんでした。ログのエラー内容を確認して再実行してください。")
                self.safe(self.refresh_results)
                if self.close_after_stop:
                    self.root.destroy()
                    return
        if self.settings and time.monotonic() - self.timing_last_poll >= 0.5:
            self.timing_view.refresh(self.settings.config["data_dir"], self.worker.active)
            self.timing_last_poll = time.monotonic()
        self.timer = self.root.after(100, self.poll)

    def append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        if int(self.log.index("end-1c").split(".")[0]) > 2500:
            self.log.delete("1.0", "500.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh_results(self):
        settings = self.require_config()
        selected = self.documents.selection()
        self.rows = {r["doc_id"]: r for r in document_rows(settings.config["data_dir"])}
        self.documents.delete(*self.documents.get_children())
        for key, row in self.rows.items():
            state = row["llm"]
            progress = f"{state.get('completed_units', 0)}/{state['total_units']}" if "total_units" in state else "—"
            self.documents.insert("", "end", iid=key, values=(row["title"],
                next((k for k, v in KINDS.items() if v == row["kind"]), "一般資料"),
                PREP.get(row["status"], row["status"]), STATES.get(state.get("state"), "未実行"), progress))
        if selected and selected[0] in self.rows:
            self.documents.selection_set(selected[0])

    def selected_row(self):
        selected = self.documents.selection()
        if not selected:
            raise ValueError("資料・結果の一覧から資料を1件選んでください。")
        return self.rows[selected[0]]

    def summarize_selected(self):
        self.start("summarize", self.selected_row()["doc_id"])

    def open_result(self, name):
        webbrowser.open(result_file(self.selected_row(), name).as_uri())

    def open_extracted(self):
        from .extracted_view import ExtractionWindow, load_extracted_pages
        row = self.selected_row().copy()
        pages = load_extracted_pages(row)
        return ExtractionWindow(self.root, row, pages,
            lambda: self.safe(lambda: webbrowser.open(result_file(row, "original.pdf").as_uri())))

    def export_result(self, name):
        row = self.selected_row()
        source = result_file(row, name)
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", row["title"])[:80].strip(" .") or "document"
        destination = filedialog.asksaveasfilename(parent=self.root, title="結果を保存",
            initialfile=f"{title}_{name}", defaultextension=".md", filetypes=[("Markdown", "*.md")])
        if destination:
            if Path(destination).resolve() != source.resolve():
                shutil.copyfile(source, destination)
            self.status.set(f"保存しました: {destination}")

    def open_dashboard(self):
        path = self.require_config().config["data_dir"] / "index.html"
        if not path.is_file():
            raise ValueError("結果がまだありません。まずPDFの取得・抽出を実行してください。")
        webbrowser.open(path.as_uri())

    def selected_source(self):
        selected = self.source_list.selection()
        if not selected:
            raise ValueError("取得元を1件選んでください。")
        return next(s for s in self.require_config().config["sources"] if s["id"] == selected[0])

    def edit_source(self):
        self.source_dialog(self.selected_source())

    def toggle_source(self):
        self.ensure_idle()
        source = self.selected_source()
        settings = self.require_config()
        raw = deepcopy(settings.raw)
        target = next(s for s in raw["sources"] if s["id"] == source["id"])
        target["enabled"] = not source.get("enabled", True)
        settings.save(raw)
        self.sync_config()

    def remove_source(self):
        self.ensure_idle()
        source = self.selected_source()
        if not messagebox.askyesno("取得元を削除", f"{source['id']}を取得元一覧から削除しますか？\n保存済みのPDF・結果は残ります。", parent=self.root):
            return
        settings = self.require_config()
        raw = deepcopy(settings.raw)
        raw["sources"] = [s for s in raw["sources"] if s["id"] != source["id"]]
        settings.save(raw)
        self.sync_config()

    def source_dialog(self, original=None):
        self.ensure_idle()
        settings = self.require_config()
        source = deepcopy(original) if original else {"id": "", "type": "pdf", "kind": "paper", "enabled": True}
        dialog = tk.Toplevel(self.root)
        dialog.title("取得元を編集" if original else "取得元を追加")
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=22)
        frame.pack(fill="both", expand=True)
        variables = {}
        for index, (key, label, choices) in enumerate([
            ("id", "名前（重複不可）", None),
            ("type", "取得方法", ["pdf", "html", "browser", "rss", "arxiv", "local"]),
            ("kind", "資料の種類", ["paper", "earnings", "general"]),
            ("location", "URL / フォルダー / arXiv検索式", None),
            ("include_regex", "リンク絞り込み（正規表現・省略可）", None),
            ("max_items", "取得件数の上限", None),
            ("columns", "本文の段組み", ["1", "2"]),
        ]):
            value = source.get("url") or source.get("path") or source.get("query", "") if key == "location" else source.get(key, {"max_items": 100, "columns": 1}.get(key, ""))
            variables[key] = tk.StringVar(value=str(value))
            ttk.Label(frame, text=label).grid(row=index, column=0, sticky="w", pady=7)
            widget = (ttk.Combobox(frame, textvariable=variables[key], values=choices, state="readonly", width=48)
                      if choices else ttk.Entry(frame, textvariable=variables[key], width=51))
            widget.grid(row=index, column=1, sticky="ew", padx=(15, 0))
            if key == "id" and original:
                widget.state(["readonly"])
        enabled = tk.BooleanVar(value=source.get("enabled", True))
        ttk.Checkbutton(frame, text="収集を有効にする", variable=enabled).grid(row=7, column=1, sticky="w", padx=15, pady=8)
        ttk.Label(frame, text="paper＝論文 / earnings＝決算資料 / general＝一般資料\n"
                  "arXiv検索式の例: cat:cs.CL AND all:\"retrieval augmented generation\"\n"
                  "localは取込フォルダーを指定します。その他はhttp(s)のURLを指定します。",
                  style="Muted.TLabel", wraplength=720).grid(row=8, column=0, columnspan=2, sticky="w", pady=10)

        def save():
            values = {k: v.get().strip() for k, v in variables.items()}
            if not values["id"] or not values["location"]:
                raise ValueError("名前と取得場所を入力してください。")
            if not original and any(s["id"] == values["id"] for s in settings.config["sources"]):
                raise ValueError("同じ名前の取得元があります。")
            location_key = {"arxiv": "query", "local": "path"}.get(values["type"], "url")
            if location_key == "url":
                from .network import web_url
                web_url(values["location"])
            if values["include_regex"]:
                re.compile(values["include_regex"])
            for key in ("url", "query", "path"):
                source.pop(key, None)
            source.update(id=values["id"], type=values["type"], kind=values["kind"], enabled=enabled.get(),
                          max_items=int(values["max_items"]), columns=int(values["columns"]))
            source[location_key] = values["location"]
            if values["include_regex"]:
                source["include_regex"] = values["include_regex"]
            else:
                source.pop("include_regex", None)
            raw = deepcopy(settings.raw)
            if original:
                raw["sources"] = [source if s["id"] == original["id"] else s for s in raw["sources"]]
            else:
                raw.setdefault("sources", []).append(source)
            settings.save(raw)
            self.sync_config()
            dialog.destroy()
            self.status.set("取得元を保存しました。実行タブから収集できます。")
        ttk.Button(frame, text="保存", command=lambda: self.safe(save), style="Accent.TButton").grid(row=9, column=1, sticky="e", pady=8)
        dialog.wait_window()

    def close(self):
        if self.worker.active:
            if messagebox.askyesno("処理中です", "処理を停止して、停止が完了したら画面を閉じますか？\n現在の通信・PDF処理が終わるまで待ちます。", parent=self.root):
                self.close_after_stop = True
                self.stop()
            return
        self.root.after_cancel(self.timer)
        self.root.destroy()


def launch(config_path="config.yaml"):
    root = tk.Tk()
    App(root, config_path)
    root.mainloop()
    return 0


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.yaml")
    launch(parser.parse_args().config)
