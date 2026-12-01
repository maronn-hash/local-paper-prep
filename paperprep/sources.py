from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlencode, urlsplit
import re
import tempfile
import xml.etree.ElementTree as ET

from .network import web_url

@dataclass
class Item:
    source_id: str
    key: str
    title: str
    url: str
    kind: str = "general"
    published: str | None = None
    updated: str | None = None
    local_path: Path | None = None
    content: bytes | None = None
    metadata: dict = field(default_factory=dict)

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.href = None
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data):
        if self.href is not None:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            self.links.append((self.href, " ".join(self.label).strip()))
            self.href = None

def html_links(html, base):
    parser = Links()
    parser.feed(html)
    return [(urljoin(base, href), label) for href, label in parser.links]

def is_pdf(url):
    return urlsplit(url).path.lower().endswith(".pdf") or bool(re.match(r"https?://(?:export\.)?arxiv.org/pdf/", url))

def feed_entries(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("DTDを含むフィードは読み込めません")
    root = ET.fromstring(data)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = []
    for entry in root.findall("a:entry", ns):
        links = entry.findall("a:link", ns)
        pdf = next((x.get("href") for x in links if x.get("type") == "application/pdf" or x.get("title") == "pdf"), None)
        landing = next((x.get("href") for x in links if x.get("rel", "alternate") == "alternate"), "")
        key = entry.findtext("a:id", "", ns)
        if not pdf and "arxiv.org/abs/" in (landing or key):
            pdf = (landing or key).replace("/abs/", "/pdf/")
        entries.append(dict(title=entry.findtext("a:title", "", ns).strip(), key=key,
                            url=pdf or landing, published=entry.findtext("a:published", None, ns),
                            updated=entry.findtext("a:updated", None, ns), landing_url=landing))
    for entry in root.findall("./channel/item"):
        landing = entry.findtext("link", "")
        enclosure = entry.find("enclosure")
        pdf = enclosure.get("url") if enclosure is not None else None
        if pdf and not (enclosure.get("type") == "application/pdf" or is_pdf(pdf)):
            pdf = None
        if not pdf and "arxiv.org/abs/" in landing:
            pdf = landing.replace("/abs/", "/pdf/")
        entries.append(dict(title=entry.findtext("title", ""), key=entry.findtext("guid", landing),
                            url=pdf or landing, published=entry.findtext("pubDate"), updated=None,
                            landing_url=landing))
    return entries

def selected(source, url, title):
    pattern = source.get("include_regex")
    return not pattern or bool(re.search(pattern, title + " " + url, re.I))

def item_from(source, url, title="", **kwargs):
    key = kwargs.pop("key", url)
    if "arxiv.org" in url:
        key = re.sub(r"v\d+$", "", urlsplit(url).path.replace("/pdf/", "").replace("/abs/", ""))
        url = url.replace("http://", "https://")
    return Item(source["id"], key, title or url, url, source.get("kind", "general"), **kwargs)

def browser_items(source, config, client):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError('ブラウザ取得には pip install -e ".[browser]" と playwright install chromium が必要です') from exc
    launch = {"headless": source.get("headless", True)}
    if source.get("executable_path"):
        launch["executable_path"] = source["executable_path"]
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch)
        try:
            context = browser.new_context(accept_downloads=True, user_agent=config["user_agent"])
            context.set_default_timeout(config["timeout_seconds"] * 1000)
            page = context.new_page()
            client.pause()
            page.goto(web_url(source["url"]), wait_until="domcontentloaded")
            if source.get("wait_selector"):
                page.locator(source["wait_selector"]).first.wait_for()
            if source.get("download_selector"):
                # Explicit click/download mode for buttons with no PDF URL.
                buttons = page.locator(source["download_selector"])
                count = buttons.count()
                if count == 0:
                    raise ValueError("ダウンロードボタンが見つかりません。selectorを確認してください")
                if count > source.get("max_items", 100):
                    raise ValueError("ボタン数がmax_itemsを超えました。selectorを絞ってください")
                labels = set()
                for i in range(count):
                    label = (buttons.nth(i).inner_text() or "").strip()
                    if not label or label in labels:
                        raise ValueError("ボタン方式には一意の表示名が必要です。URL方式またはselectorを絞ってください")
                    labels.add(label)
                    client.pause()
                    with page.expect_download() as event:
                        buttons.nth(i).click()
                    download = event.value
                    with tempfile.TemporaryDirectory() as temp:
                        path = Path(temp) / "document.pdf"
                        download.save_as(path)
                        if path.stat().st_size > config["max_download_mb"] * 1024 * 1024:
                            raise ValueError("PDFサイズの上限を超えました")
                        content = path.read_bytes()
                    yield item_from(source, source["url"], label,
                                    key=source["url"] + "#button:" + label, content=content,
                                    metadata={"download_url": download.url})
            else:
                links = page.locator(source.get("link_selector", "a[href]")).evaluate_all(
                    "els => els.map(e => [e.href, (e.innerText || e.textContent || '').trim()])")
                candidates = list(dict.fromkeys((u, t) for u, t in links if u and is_pdf(u) and selected(source, u, t)))
                if not candidates:
                    raise ValueError("対象PDFリンクが見つかりません。URL・selector・絞り込みを確認してください")
                if len(candidates) > source.get("max_items", 100):
                    raise ValueError("PDF数がmax_itemsを超えました。絞り込みを設定してください")
                for url, title in candidates:
                    client.pause()
                    response = context.request.get(web_url(url))
                    try:
                        if not response.ok:
                            raise RuntimeError(f"PDF取得HTTP {response.status}: {url}")
                        if int(response.headers.get("content-length", "0")) > config["max_download_mb"] * 1024 * 1024:
                            raise ValueError("PDFサイズの上限を超えました")
                        content = response.body()
                        if len(content) > config["max_download_mb"] * 1024 * 1024:
                            raise ValueError("PDFサイズの上限を超えました")
                        yield item_from(source, url, title, content=content)
                    finally:
                        response.dispose()
        finally:
            browser.close()

def discover(source, config, client, checkpoint=None):
    kind = source["type"]
    limit = source.get("max_items", 100)
    if kind == "local":
        folder = (config["base_dir"] / source["path"]).resolve()
        if not folder.is_dir():
            raise ValueError(f"取込フォルダーがありません: {folder}")
        for path in sorted(folder.glob(source.get("glob", "*.pdf"))):
            yield item_from(source, path.as_uri(), path.stem, local_path=path)
    elif kind == "pdf":
        yield item_from(source, web_url(source["url"]), source.get("title", ""))
    elif kind == "browser":
        yield from browser_items(source, config, client)
    elif kind == "html":
        data = client.get(source["url"], max_mb=5).decode(source.get("encoding", "utf-8"), errors="replace")
        links = list(dict.fromkeys((u, t) for u, t in html_links(data, source["url"])
                                  if is_pdf(u) and selected(source, u, t)))
        if not links:
            raise ValueError("対象PDFリンクが見つかりません")
        if len(links) > limit:
            raise ValueError("PDF数がmax_itemsを超えました。include_regexを設定してください")
        for url, title in links:
            yield item_from(source, url, title)
    elif kind == "rss":
        entries = feed_entries(client.get(source["url"], max_mb=5))
        targets = [e for e in entries if is_pdf(e["url"]) and selected(source, e["url"], e["title"])]
        if len(targets) > limit:
            raise ValueError("フィードのPDF数がmax_itemsを超えました")
        for e in targets:
            landing = e.pop("landing_url")
            yield item_from(source, **e, metadata={"landing_url": landing})
    elif kind == "arxiv":
        current = datetime.now(timezone.utc)
        start = datetime.fromisoformat(checkpoint) if checkpoint else current - timedelta(days=source.get("lookback_days", 7))
        start -= timedelta(days=1)  # overlap to absorb delayed indexing
        offset = 0
        max_scan = source.get("max_scan", 1000)
        emitted = 0
        while offset < max_scan:
            batch_size = min(100, max_scan - offset)
            params = urlencode({"search_query": source["query"], "start": offset,
                                "max_results": batch_size, "sortBy": "lastUpdatedDate", "sortOrder": "descending"})
            client.config["request_interval_seconds"] = max(3.1, client.config["request_interval_seconds"])
            entries = feed_entries(client.get("https://export.arxiv.org/api/query?" + params, max_mb=5))
            if not entries:
                return
            for e in entries:
                date = e["updated"] or e["published"]
                if not date:
                    raise ValueError("arXivの更新日時が取得できませんでした")
                if datetime.fromisoformat(date.replace("Z", "+00:00")) < start:
                    return
                emitted += 1
                if emitted > limit:
                    raise ValueError("対象論文がmax_itemsを超えました。queryを絞るか上限を増やしてください。履歴日時は進めません")
                landing = e.pop("landing_url")
                yield item_from(source, **e, metadata={"landing_url": landing})
            offset += len(entries)
            if len(entries) < batch_size:
                return
        raise ValueError("arXiv検索がmax_scanに達しました。取りこぼし防止のため履歴日時は進めません")
