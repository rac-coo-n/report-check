from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


DEFAULT_QWEN_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
MAINLAND_QWEN_HOST = "dashscope.aliyuncs.com"
MAINLAND_WORKSPACE_SUFFIX = ".cn-beijing.maas.aliyuncs.com"


class QwenAPIError(RuntimeError):
    """可安全显示且不包含 API Key 的调用错误。"""


@dataclass(slots=True, frozen=True)
class AIClientResponse:
    data: dict[str, Any]
    raw_json: str
    input_tokens: int = 0
    output_tokens: int = 0


class QwenClient:
    def __init__(
        self,
        api_key: str,
        model: str = "qwen3.7-plus",
        base_url: str = DEFAULT_QWEN_BASE_URL,
        timeout: float = 20.0,
        retries: int = 1,
        max_tokens: int = 1200,
    ) -> None:
        if not api_key.strip():
            raise ValueError("AI 模式需要 API Key")
        if not model.strip():
            raise ValueError("模型名称不能为空")
        if not model.strip().lower().startswith("qwen"):
            raise ValueError("本系统仅允许使用千问 Qwen 模型")
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not 128 <= max_tokens <= 4096:
            raise ValueError("AI 最大输出 Token 必须在 128～4096 之间")
        _validate_mainland_base_url(base_url)
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.max_tokens = max_tokens

    def complete_json(self, system_prompt: str, payload: dict[str, Any]) -> AIClientResponse:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
            "enable_thinking": False,
            "temperature": 0,
            "max_tokens": self.max_tokens,
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw_response = response.read().decode("utf-8")
                envelope = json.loads(raw_response)
                content = envelope["choices"][0]["message"]["content"]
                data = json.loads(content)
                if not isinstance(data, dict):
                    raise ValueError("模型 JSON 顶层不是对象")
                usage = envelope.get("usage") or {}
                return AIClientResponse(
                    data=data,
                    raw_json=content,
                    input_tokens=int(usage.get("prompt_tokens", 0) or 0),
                    output_tokens=int(usage.get("completion_tokens", 0) or 0),
                )
            except urllib.error.HTTPError as exc:
                last_error = exc
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt >= self.retries:
                    detail = _safe_http_detail(exc)
                    detail = _redact_secret(detail, self.api_key)
                    raise QwenAPIError(f"Qwen API HTTP {exc.code}：{detail}") from exc
            except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
                last_error = exc
                if attempt >= self.retries:
                    reason = _redact_secret(_safe_reason(exc), self.api_key)
                    raise QwenAPIError(f"Qwen API 网络或超时错误：{reason}") from exc
            except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
                raise QwenAPIError(f"Qwen API 返回格式无效：{exc}") from exc
            time.sleep(0.4 * (attempt + 1))
        raise QwenAPIError(f"Qwen API 调用失败：{last_error}")


def _safe_http_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read(2048).decode("utf-8", errors="replace")
        parsed = json.loads(body)
        message = parsed.get("error", {}).get("message") or parsed.get("message")
        return str(message or exc.reason)[:300]
    except Exception:
        return str(exc.reason)[:300]


def _safe_reason(exc: Exception) -> str:
    reason = getattr(exc, "reason", exc)
    return str(reason)[:300]


def _redact_secret(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


def _validate_mainland_base_url(base_url: str) -> None:
    parsed = urllib.parse.urlparse(base_url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("API 地址必须使用 https://")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("API 地址端口无效") from exc
    if parsed.username or parsed.password or port not in (None, 443):
        raise ValueError("API 地址不能包含账号信息或非标准端口")
    host = parsed.hostname.lower()
    if host != MAINLAND_QWEN_HOST and not host.endswith(MAINLAND_WORKSPACE_SUFFIX):
        raise ValueError("仅允许阿里云百炼中国内地（北京）API 地址")
    if parsed.path.rstrip("/") != "/compatible-mode/v1" or parsed.query or parsed.fragment:
        raise ValueError("API 地址路径必须为 /compatible-mode/v1")
