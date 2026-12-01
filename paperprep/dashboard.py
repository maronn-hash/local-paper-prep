from html import escape
import json
from pathlib import Path
from .store import atomic_write, now

LABELS = {"ready": "前処理完了", "needs_review": "原文の確認が必要", "error": "処理失敗"}

def build_dashboard(store):
    rows = store.versions()
    cards = []
    for row in rows:
        metadata = json.loads(row["metadata"])
        base = Path(row["directory"]).relative_to(store.root).as_posix()
        label = LABELS[row["status"]]
        title = metadata.get("title", row["title"])
        language = metadata.get("language_hint", "unknown")
        links = [f'<a href="{escape(base)}/original.pdf">原文PDF</a>']
        if row["status"] != "error":
            links += [f'<a href="{escape(base)}/extracted.md">抽出した原文</a>',
                      f'<a href="{escape(base)}/document.json">表・ページ情報</a>',
                      f'<a href="{escape(base)}/llm_requests.jsonl" download>翻訳・要約用データ</a>']
        details = row["error"] or "\n".join(metadata.get("warnings", []))
        llm_label = "未実行"
        state_file = Path(row["directory"]) / "llm_status.json"
        if state_file.is_file():
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
                state_name = state.get("state", "unknown")
                llm_label = {"completed": "生成完了", "completed_with_warnings": "生成完了・確認事項あり",
                             "running": "処理中", "cancelled": "停止・再実行で再開", "error": "失敗・再実行で再開", "connection_error": "Ollama接続待ち"}.get(state_name, state_name)
                if state_name.startswith("completed") and state.get("report_path"):
                    links.insert(0, f'<a href="{escape(base)}/{escape(state["report_path"])}">日本語訳・要約を読む</a>')
                if state.get("error"):
                    details += "\n" + state["error"]
            except (ValueError, OSError):
                llm_label = "状態ファイルを確認できません"
        current = "最新取得版" if row["is_current"] else "過去の版"
        cards.append(f'''<article><div class="line"><span class="badge {row['status']}">{label}</span>
          <span class="muted">{current} · {escape(language)}</span></div><h2>{escape(title)}</h2>
          <p class="muted">{escape(metadata.get('source_id', ''))} · PDF {metadata.get('page_count', '?')}ページ</p>
          <p>翻訳・要約：{escape(llm_label)}</p><nav>{' '.join(links)}</nav>
          {('<details><summary>確認事項</summary><pre>' + escape(details) + '</pre></details>') if details else ''}</article>''')
    current = [r for r in rows if r["is_current"]]
    errors = store.db.execute("SELECT * FROM events WHERE level='error' ORDER BY id DESC LIMIT 15").fetchall()
    error_html = "".join(f"<li>{escape(r['source_id'])}: {escape(r['message'])}</li>" for r in errors)
    html = f'''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>資料の準備室</title><style>
    :root{{font-family:system-ui,-apple-system,"Yu Gothic",sans-serif;color:#292439;background:#f5f3f9}}
    body{{max-width:1000px;margin:0 auto;padding:40px 22px}}header{{margin-bottom:30px}}h1{{font-size:32px;margin:8px 0}}
    h2{{font-size:19px;line-height:1.6}}.eyebrow{{color:#70538f;letter-spacing:.12em;font-size:12px}}
    .muted{{color:#746c7f;font-size:13px}}.stats{{display:flex;gap:12px;margin:24px 0;flex-wrap:wrap}}
    .stats div{{background:#eae3f4;padding:16px 24px;border-radius:14px}}.stats b{{font-size:25px;margin-right:12px}}
    article{{background:white;border:1px solid #e2dce9;border-radius:16px;padding:24px;margin:18px 0}}
    .line{{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}}.badge{{font-size:12px;padding:5px 10px;border-radius:20px}}
    .ready{{background:#e5f4ec;color:#2d6650}}.needs_review{{background:#fff1da;color:#875a22}}.error{{background:#fce4e8;color:#963e50}}
    nav{{display:flex;gap:16px;flex-wrap:wrap}}a{{color:#6d4692;text-underline-offset:4px}}details{{margin-top:20px}}
    pre{{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}}li{{overflow-wrap:anywhere;margin:10px 0}}
    </style><header><div class="eyebrow">LOCAL DOCUMENT WORKSPACE</div><h1>資料の準備室</h1>
    <p>集めた資料を、次の理解へ。原文とページ情報を確認できます。</p>
    <p class="muted">英語の資料も、日本語で。原文と翻訳・要約を並べて確認できます。</p></header>
    <div class="stats"><div><b>{len(current)}</b>資料</div><div><b>{sum(r['status']=='ready' for r in current)}</b>前処理完了</div>
    <div><b>{sum(r['status']!='ready' for r in current)}</b>要確認・失敗</div></div>
    {''.join(cards) or '<article>資料はまだありません。inboxにPDFを置いて収集処理を実行してください。</article>'}
    {('<details><summary>最近の取得・処理エラー</summary><ul>'+error_html+'</ul></details>') if errors else ''}
    <footer class="muted">更新日時（UTC）: {now()} · 自動生成の内容は原文と照合してください。</footer></html>'''
    atomic_write(store.root / "index.html", html)
