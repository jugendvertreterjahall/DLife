import json
from threading import Event

import pytest

from src.infrastructure.ai.ollama_client import OllamaCancelled, OllamaClient


class ResponseFixture:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class SessionFixture:
    trust_env = True

    def __init__(self, response):
        self.response = response
        self.request_args = None

    def request(self, method, url, **kwargs):
        self.request_args = (method, url, kwargs)
        return self.response


class StreamingResponseFixture(ResponseFixture):
    def __init__(self, lines):
        super().__init__({})
        self.lines = lines
        self.closed = False

    def iter_lines(self, decode_unicode=True):
        yield from self.lines

    def close(self):
        self.closed = True


class StreamingSessionFixture(SessionFixture):
    def post(self, url, **kwargs):
        self.request_args = ("POST", url, kwargs)
        return self.response


def test_chat_sends_tool_schema_and_uses_inference_timeout():
    client = OllamaClient(base_url="http://localhost:11434", inference_timeout=240)
    assert client.session.trust_env is False
    client.session = SessionFixture(ResponseFixture({"message": {"content": "ready"}}))
    tools = [{"type": "function", "function": {"name": "inspect"}}]

    result = client.chat("qwen2.5-coder:latest", [{"role": "user", "content": "inspect"}], tools=tools)

    method, url, kwargs = client.session.request_args
    assert result["message"]["content"] == "ready"
    assert method == "POST"
    assert url.endswith("/api/chat")
    assert kwargs["timeout"] == 240
    assert kwargs["json"]["tools"] == tools
    assert kwargs["json"]["stream"] is False


def test_chat_requires_model_and_messages():
    client = OllamaClient()

    try:
        client.chat("", [{"role": "user", "content": "hi"}])
    except ValueError as error:
        assert "model" in str(error)
    else:
        raise AssertionError("empty model names must be rejected")

    try:
        client.chat("llama3.2:latest", [])
    except ValueError as error:
        assert "message" in str(error)
    else:
        raise AssertionError("empty message lists must be rejected")


def test_stream_chat_delivers_tokens_and_aggregates_message():
    lines = [
        json.dumps({"message": {"content": "Hello "}, "done": False}),
        json.dumps({"message": {"content": "world"}, "done": False}),
        json.dumps({"message": {}, "done": True, "done_reason": "stop"}),
    ]
    response = StreamingResponseFixture(lines)
    client = OllamaClient()
    client.session = StreamingSessionFixture(response)
    tokens = []

    result = client.chat(
        "llama3.2:3b",
        [{"role": "user", "content": "Say hello"}],
        stream=True,
        on_token=tokens.append,
    )

    assert tokens == ["Hello ", "world"]
    assert result["message"]["content"] == "Hello world"
    assert result["done_reason"] == "stop"
    assert response.closed is True


def test_stream_chat_closes_active_request_when_cancelled():
    response = StreamingResponseFixture([json.dumps({"message": {"content": "partial"}, "done": False})])
    client = OllamaClient()
    client.session = StreamingSessionFixture(response)
    cancel_event = Event()
    cancel_event.set()

    with pytest.raises(OllamaCancelled):
        client.chat(
            "llama3.2:3b",
            [{"role": "user", "content": "Say hello"}],
            stream=True,
            cancel_event=cancel_event,
        )

    assert response.closed is True


def test_model_switch_unloads_only_a_previously_managed_loaded_model():
    client = OllamaClient()
    calls = []
    client._managed_model = "previous:latest"
    client.loaded_models = lambda: [{"name": "previous:latest"}, {"name": "external:latest"}]
    client._request = lambda method, endpoint, **kwargs: calls.append((method, endpoint, kwargs)) or {}

    client._prepare_model("next:latest")

    assert len(calls) == 1
    assert calls[0][1] == "/api/generate"
    assert calls[0][2]["json"]["keep_alive"] == 0
    assert calls[0][2]["json"]["model"] == "previous:latest"
    assert client._managed_model is None