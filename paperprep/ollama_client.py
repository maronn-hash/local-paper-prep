"""Ollama native API adapter. No model download or cloud fallback is performed."""
import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

from jsonschema import validate, ValidationError

class LLMError(RuntimeError):
    pass

class LLMRuntimeError(LLMError):
    """The inference process crashed; changing the prompt cannot repair it."""

class LLMResponseError(LLMError):
    """Generation/validation failed; keep rejected output separate from reports."""
    def __init__(self, message, response=None):
        super().__init__(message)
        self.response = response

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LLMError("LLM接続先からのリダイレクトは許可していません")

class OllamaClient:
    def __init__(self, config):
        self.config = config
        self.base_url = config["base_url"].rstrip("/")
        url = urlsplit(self.base_url)
        if (url.scheme not in {"http", "https"} or url.hostname not in {"127.0.0.1", "localhost", "::1"}
                or url.username or url.password or url.query or url.fragment or url.path):
            raise LLMError("base_urlは同じPCのOllama（例：http://127.0.0.1:11434）を指定してください")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.identity = None
        self.capabilities = []

    def response_error(self, detail):
        lower = detail.lower()
        if any(text in lower for text in (
            "llama-server process has terminated", "llama runner process has terminated",
            "runner process no longer running", "ggml_vulkan: device lost",
        )):
            recovery = ("CPU設定でも失敗しています。空きメモリとOllamaログを確認してください。"
                        if self.config.get("num_gpu") == 0 else
                        "scripts/recover_cpu_windows.cmdで軽量モデル・CPU実行を試してください。")
            raise LLMRuntimeError("Ollamaの推論プロセスが異常終了しました。" + recovery
                + " 原因の詳細: " + detail[:900])
        raise LLMError(detail)

    def request(self, endpoint, body=None, timeout=None):
        from .cancellation import check_cancelled
        check_cancelled()
        payload = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = Request(self.base_url + endpoint, data=payload, headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=timeout or self.config["timeout_seconds"]) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise LLMError("LLM応答がサイズ上限を超えました")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise LLMError("Ollamaからオブジェクト形式の応答が返りませんでした")
            if result.get("error"):
                self.response_error(str(result["error"]))
            return result
        except HTTPError as exc:
            detail = exc.read(2000).decode("utf-8", errors="replace")
            self.response_error(f"Ollama HTTP {exc.code}: {detail}")
        except (URLError, TimeoutError, OSError) as exc:
            raise LLMError("Ollamaへ接続できないか、処理がタイムアウトしました。Ollamaの起動と接続先・制限時間を確認してください") from exc
        except (ValueError, UnicodeError) as exc:
            raise LLMError("Ollamaの応答がJSONではありません") from exc

    def check(self):
        tags = self.request("/api/tags", timeout=10).get("models", [])
        name = self.config["model"]
        aliases = {name, name + ":latest"} if ":" not in name else {name}
        entry = next((x for x in tags if x.get("name") in aliases or x.get("model") in aliases), None)
        if entry is None:
            raise LLMError(f"モデル {name} がありません。PCで ollama pull {name} を実行してください")
        details = self.request("/api/show", {"model": name}, timeout=30)
        if any(x.get("remote_model") or x.get("remote_host") for x in [entry, details]) or ":cloud" in name:
            raise LLMError("クラウドモデルは使用できません。ダウンロード済みのローカルモデルを指定してください")
        if not entry.get("digest"):
            raise LLMError("モデルの識別情報digestを確認できませんでした")
        self.capabilities = details.get("capabilities", [])
        if self.capabilities and "completion" not in self.capabilities:
            raise LLMError("このモデルは文章生成に対応していません")
        contexts = [v for k, v in details.get("model_info", {}).items()
                    if k.endswith(".context_length") and type(v) is int]
        if contexts and self.config["num_ctx"] > max(contexts):
            raise LLMError(f"num_ctxがモデルの最大入力容量{max(contexts)}を超えています")
        self.identity = {"model": entry.get("name", name), "digest": entry["digest"]}
        return self.identity

    def messages(self, system, data, schema):
        return [{"role": "system", "content": system + "\n出力JSONスキーマ:\n" + json.dumps(schema, ensure_ascii=False)},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]

    def smoke_test(self):
        """Exercise the actual generation path using the selected runtime options."""
        schema = {"type": "object", "required": ["ok"], "additionalProperties": False,
                  "properties": {"ok": {"type": "boolean", "const": True}}}
        self.generate('動作確認です。JSONで {"ok":true} だけ返してください。',
                      {"task": "health_check"}, schema, lambda value: None)
        return self.identity | {"inference": "ok", "num_ctx": self.config["num_ctx"],
                                "num_gpu": self.config.get("num_gpu")}

    def fits(self, system, data, schema):
        # A conservative byte bound, not a model-specific tokenizer. Leave room for templates/output.
        return len(json.dumps(self.messages(system, data, schema), ensure_ascii=False).encode()) <= self.config["input_budget_bytes"]

    def generate(self, system, data, schema, validator):
        if self.identity is None:
            self.check()
        if not self.fits(system, data, schema):
            raise LLMError("入力が予算を超えています。unit_charsを減らすかnum_ctxと入力予算を増やしてください")
        last_error = None
        last_value = None
        for attempt in range(self.config["retries"] + 1):
            retry_system = system
            if last_error is not None:
                message = last_error.message if isinstance(last_error, ValidationError) else str(last_error)
                # Never silently repeat the exact same prompt when feedback does
                # not fit. Retain the original instructions and source unchanged.
                for limit in (240, 120, 60):
                    corrected = system + "\n前回の検証エラーを修正し、全体を再出力してください：" + message[:limit]
                    if self.fits(corrected, data, schema):
                        retry_system = corrected
                        break
                else:
                    raise LLMResponseError("修正指示を追加する入力容量が不足しています。"
                                           "unit_charsを小さくして再実行してください。前回: " + message[:500], last_value)
            body = {"model": self.config["model"], "messages": self.messages(retry_system, data, schema),
                    "stream": False, "format": schema, "keep_alive": self.config["keep_alive"],
                    "options": {"num_ctx": self.config["num_ctx"], "num_predict": self.config["num_predict"],
                                "temperature": self.config["temperature"]}}
            if self.config.get("num_gpu") is not None:
                body["options"]["num_gpu"] = self.config["num_gpu"]
            if "thinking" in self.capabilities:
                body["think"] = False
            try:
                last_value = None
                response = self.request("/api/chat", body)
                if response.get("done") is not True or response.get("done_reason") != "stop":
                    raise LLMError("LLMの出力が途中で終了しました。入力を短くするか出力上限を増やしてください")
                if response.get("prompt_eval_count", 0) + self.config["num_predict"] > self.config["num_ctx"]:
                    raise LLMError("コンテキスト容量が不足しています")
                value = json.loads(response.get("message", {}).get("content", ""))
                last_value = value
                validate(instance=value, schema=schema)
                validator(value)
                return value
            except LLMRuntimeError:
                raise
            except (LLMError, ValueError, ValidationError, KeyError, TypeError) as exc:
                last_error = exc
                if attempt < self.config["retries"]:
                    time.sleep(min(attempt + 1, 3))
        message = last_error.message if isinstance(last_error, ValidationError) else str(last_error)
        raise LLMResponseError("LLMの応答を検証できませんでした: " + message[:1500], last_value)
