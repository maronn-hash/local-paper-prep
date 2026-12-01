import time
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError

def web_url(url):
    if urlsplit(url).scheme not in {"http", "https"}:
        raise ValueError("取得URLはhttp/httpsにしてください")
    return url

class Client:
    def __init__(self, config):
        self.config = config
        self.last = 0.0

    def pause(self):
        wait = self.config["request_interval_seconds"] - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()

    def get(self, url, max_mb=None):
        web_url(url)
        limit = int((max_mb or self.config["max_download_mb"]) * 1024 * 1024)
        for attempt in range(int(self.config["retries"]) + 1):
            self.pause()
            try:
                request = Request(url, headers={"User-Agent": self.config["user_agent"]})
                with urlopen(request, timeout=self.config["timeout_seconds"]) as response:
                    if int(response.headers.get("Content-Length", "0")) > limit:
                        raise ValueError("ダウンロードサイズの上限を超えました")
                    data = response.read(limit + 1)
                    if len(data) > limit:
                        raise ValueError("ダウンロードサイズの上限を超えました")
                    return data
            except (HTTPError, URLError, TimeoutError) as exc:
                if isinstance(exc, HTTPError) and exc.code not in {429, 500, 502, 503, 504}:
                    raise
                if attempt == int(self.config["retries"]):
                    raise
                # Do not retry before a server-specified Retry-After. Long delays defer the run.
                retry_after = exc.headers.get("Retry-After", "") if isinstance(exc, HTTPError) else ""
                if retry_after:
                    if not retry_after.isdigit() or int(retry_after) > 60:
                        raise
                time.sleep(max(2 ** attempt, int(retry_after or 0)))
