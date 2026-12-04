"""Read-only, page-by-page viewer for saved PDF extraction, independent of the LLM."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText


def load_extracted_pages(row):
    if row.get("status") == "error":
        raise ValueError("この資料は抽出に失敗しています。「取得・抽出だけ」で再処理してください。")
    base = Path(row["directory"]).resolve()
    path = (base / "document.json").resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError("抽出文がまだありません。先に「取得・抽出だけ」を実行してください。")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("document is not an object")
        # Newer records carry identity; older extraction files may omit it.
        for key, row_key in (("document_id", "doc_id"), ("version_sha256", "sha")):
            if document.get(key) and row.get(row_key) and document[key] != row[row_key]:
                raise ValueError("different document/version")
        pages = document["pages"]
        if not isinstance(pages, list) or not pages:
            raise ValueError("no pages")
        numbers = set()
        for page in pages:
            if (not isinstance(page, dict) or type(page.get("page")) is not int
                    or page["page"] < 1 or page["page"] in numbers
                    or not isinstance(page.get("text"), str)):
                raise ValueError("invalid page")
            numbers.add(page["page"])
            warnings = page.get("warnings", [])
            if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
                raise ValueError("invalid warnings")
            tables = page.get("tables", [])
            if not isinstance(tables, list):
                raise ValueError("invalid tables")
            for table in tables:
                if not isinstance(table, dict) or not isinstance(table.get("rows"), list):
                    raise ValueError("invalid table")
                for cells in table["rows"]:
                    if not isinstance(cells, list) or not all(c is None or isinstance(c, str) for c in cells):
                        raise ValueError("invalid table cells")
        return pages
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("保存された抽出文を読み込めません。抽出完了後に開き直すか、資料を再抽出してください。") from exc


WARNING_LABELS = {
    "insufficient_text": "本文の文字数が設定した基準未満です。",
    "ocr_requires_visual_check": "OCRを試したページです。誤認識がないか原本と照合してください。",
    "contains_images_or_charts_not_interpreted": "画像があります。図・グラフの意味は解析していません。",
    "possible_broken_character_encoding": "文字化けの可能性があります。",
    "two_column_manual_layout_check": "2段組を左右に分けて抽出しました。読み順を確認してください。",
    "scanned_tables_not_structured": "OCRで読んだ表を行・列へ復元する処理には未対応です。",
}


def page_notes(page):
    notes = []
    for warning in page.get("warnings", []):
        if warning.startswith("ocr_failed:"):
            notes.append("OCRに失敗しました：" + warning.split(":", 1)[1].strip())
        elif warning.startswith("table_extraction_failed:"):
            notes.append("表の抽出に失敗しました：" + warning.split(":", 1)[1].strip())
        else:
            notes.append(WARNING_LABELS.get(warning, warning))
    return "\n".join("・" + note for note in notes) or "記録された警告はありません。抽出の正確さを保証するものではありません。"


def page_tables(page):
    blocks = []
    for index, table in enumerate(page.get("tables", []), 1):
        lines = [f"表 {index}（セルの区切りはタブ）"]
        lines.extend("\t".join(cell if cell is not None else "" for cell in row) for row in table["rows"])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or "このページで構造化して抽出できた表はありません。"


class ExtractionWindow:
    def __init__(self, parent, row, pages, open_original):
        self.pages = pages
        self.window = tk.Toplevel(parent)
        self.window.title(f"抽出文の確認 — {row['title']}")
        self.window.geometry("960x740")
        self.window.minsize(640, 480)
        outer = ttk.Frame(self.window, padding=16)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text=row["title"], font=("Yu Gothic UI", 14, "bold"), wraplength=850).pack(anchor="w")
        ttk.Label(outer, text="保存済みの抽出結果を表示しています。再抽出後は、このウィンドウを開き直してください。",
                  wraplength=850).pack(anchor="w", pady=(5, 10))
        bar = ttk.Frame(outer)
        bar.pack(fill="x")
        self.previous = ttk.Button(bar, text="前のページ", command=lambda: self.move(-1))
        self.previous.pack(side="left")
        self.choice = ttk.Combobox(bar, state="readonly", width=16,
                                  values=[f"PDF {p['page']}ページ" for p in pages])
        self.choice.pack(side="left", padx=8)
        self.choice.bind("<<ComboboxSelected>>", lambda event: self.show_page())
        self.next = ttk.Button(bar, text="次のページ", command=lambda: self.move(1))
        self.next.pack(side="left")
        ttk.Button(bar, text="原文PDFを開く", command=open_original).pack(side="right")
        self.details = tk.StringVar(master=self.window)
        ttk.Label(outer, textvariable=self.details, wraplength=850).pack(anchor="w", pady=(10, 5))
        ttk.Label(outer, text="文字数は保存された本文の長さです。OCR前の判定文字数とは異なる場合があります。",
                  wraplength=850).pack(anchor="w", pady=(0, 8))
        tabs = ttk.Notebook(outer)
        tabs.pack(fill="both", expand=True)
        self.texts = {}
        for key, label in (("body", "抽出した本文"), ("tables", "抽出した表"), ("notes", "注意事項")):
            frame = ttk.Frame(tabs)
            tabs.add(frame, text=label)
            view = ScrolledText(frame, wrap="word", font=("Yu Gothic UI", 11),
                                bg="white", fg="#30283d", state="disabled", padx=12, pady=12)
            view.pack(fill="both", expand=True)
            self.texts[key] = view
        footer = ttk.Frame(outer)
        footer.pack(fill="x", pady=(10, 0))
        ttk.Button(footer, text="このページの本文をコピー", command=self.copy_body).pack(side="left")
        ttk.Button(footer, text="閉じる", command=self.window.destroy).pack(side="right")
        self.status = tk.StringVar(master=self.window, value="ページ番号はPDFの先頭を1とする番号です。")
        ttk.Label(outer, textvariable=self.status, wraplength=850).pack(anchor="w", pady=(6, 0))
        self.choice.current(0)
        self.show_page()
        # Non-modal: the main window and original PDF remain usable for comparison.

    def show_page(self):
        index = self.choice.current()
        page = self.pages[index]
        method = {"embedded_text": "埋め込み文字", "ocr": "OCR"}.get(page.get("method"), "不明")
        count = len(page.get("warnings", []))
        self.details.set(f"PDF {page['page']}ページ ／ 全{len(self.pages)}ページ　"
                         f"抽出方法：{method}　本文：{len(page['text'])}文字　注意事項：{count}件")
        content = {"body": page["text"], "tables": page_tables(page), "notes": page_notes(page)}
        for key, view in self.texts.items():
            view.configure(state="normal")
            view.delete("1.0", "end")
            view.insert("1.0", content[key])
            view.configure(state="disabled")
            view.yview_moveto(0)
        self.previous.state(["disabled"] if index == 0 else ["!disabled"])
        self.next.state(["disabled"] if index == len(self.pages) - 1 else ["!disabled"])
        self.status.set("このページの本文は空です。注意事項と原文PDFを確認してください。" if not page["text"] else
                        "ページ番号はPDFの先頭を1とする番号です。本文は閲覧専用です。")

    def move(self, offset):
        index = max(0, min(len(self.pages) - 1, self.choice.current() + offset))
        self.choice.current(index)
        self.show_page()

    def copy_body(self):
        text = self.pages[self.choice.current()]["text"]
        self.window.clipboard_clear()
        self.window.clipboard_append(text)
        self.status.set("表示中のページの本文をコピーしました。")
