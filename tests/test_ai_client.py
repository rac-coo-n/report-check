import io
import json
import urllib.error

import pytest

from report_qc.ai_client import QwenAPIError, QwenClient


class FakeHTTPResponse:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.data, ensure_ascii=False).encode("utf-8")


def test_qwen_client_uses_json_mode_and_non_thinking(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["authorization"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        return FakeHTTPResponse({
            "choices": [{"message": {"content": '{"results": []}'}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        })

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = QwenClient("sk-test-secret", timeout=7)
    result = client.complete_json("请以 JSON 返回", {"allowed_rule_ids": []})
    assert result.data == {"results": []}
    assert (result.input_tokens, result.output_tokens) == (12, 3)
    assert captured["body"]["model"] == "qwen3.7-plus"
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert captured["body"]["enable_thinking"] is False
    assert captured["body"]["temperature"] == 0
    assert captured["body"]["max_tokens"] == 1200
    assert captured["authorization"] == "Bearer sk-test-secret"
    assert captured["timeout"] == 7


def test_qwen_client_retries_timeout_without_leaking_key(monkeypatch):
    calls = 0

    def timeout(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr("urllib.request.urlopen", timeout)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    client = QwenClient("sk-do-not-leak", retries=1)
    with pytest.raises(QwenAPIError) as error:
        client.complete_json("JSON", {})
    assert calls == 2
    assert "sk-do-not-leak" not in str(error.value)


def test_qwen_client_redacts_key_even_if_http_error_echoes_it(monkeypatch):
    key = "sk-super-secret-value"

    def fail(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(json.dumps({"error": {"message": f"invalid key {key}"}}).encode()),
        )

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(QwenAPIError) as error:
        QwenClient(key, retries=0).complete_json("请返回 JSON", {})
    assert key not in str(error.value)
    assert "***" in str(error.value)


def test_qwen_client_rejects_invalid_settings():
    with pytest.raises(ValueError, match="API Key"):
        QwenClient("")
    with pytest.raises(ValueError, match="Qwen"):
        QwenClient("sk-test", model="deepseek-v3")
    with pytest.raises(ValueError, match="最大输出 Token"):
        QwenClient("sk-test", max_tokens=100)
    with pytest.raises(ValueError, match="https"):
        QwenClient("sk-test", base_url="http://example.com")
    with pytest.raises(ValueError, match="中国内地"):
        QwenClient("sk-test", base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    with pytest.raises(ValueError, match="中国内地"):
        QwenClient("sk-test", base_url="https://example.com/compatible-mode/v1")
    with pytest.raises(ValueError, match="路径"):
        QwenClient("sk-test", base_url="https://dashscope.aliyuncs.com/v1")


def test_qwen_client_accepts_beijing_workspace_endpoint():
    client = QwenClient(
        "sk-test",
        base_url="https://workspace123.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/",
    )
    assert client.base_url == "https://workspace123.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"


def test_qwen_client_rejects_invalid_model_content(monkeypatch):
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_args, **_kwargs: FakeHTTPResponse({"choices": [{"message": {"content": "not-json"}}]}),
    )
    with pytest.raises(QwenAPIError, match="返回格式无效"):
        QwenClient("sk-test").complete_json("JSON", {})
