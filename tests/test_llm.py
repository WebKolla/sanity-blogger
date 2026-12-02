from dataclasses import replace
from types import SimpleNamespace

import pytest

from sanity_blogger.llm import LLM, STRING, LLMError, object_schema
from sanity_blogger.metrics import Metrics

SCHEMA = object_schema({"answer": STRING})


def message(text='{"answer": "ok"}', stop_reason="end_turn", content=None):
    return SimpleNamespace(
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber") if stop_reason == "refusal" else None,
        content=content if content is not None else [SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=2_000, output_tokens=1_000),
    )


class Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class Client:
    def __init__(self, *messages):
        self.queue = list(messages)
        self.calls = []
        self.messages = SimpleNamespace(stream=self._stream)

    def _stream(self, **params):
        self.calls.append(params)
        return Stream(self.queue.pop(0))


def call(llm):
    return llm.structured(agent="test", system="sys", prompt="hi", schema=SCHEMA, max_tokens=100, effort="low")


def test_request_shape_and_usage_tracking(settings, credentials):
    metrics = Metrics("ns", "us-east-1", enabled=False)
    client = Client(message())
    assert call(LLM(settings, credentials, metrics, client=client)) == {"answer": "ok"}

    (params,) = client.calls
    assert params["model"] == settings.model_id and params["system"] == "sys"
    assert params["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}}
    assert params["messages"] == [{"role": "user", "content": "hi"}]
    assert metrics.totals["input_tokens"] == 2_000 and metrics.totals["output_tokens"] == 1_000
    assert metrics.totals["cost_usd"] == pytest.approx((2_000 * 4 + 1_000 * 20) / 1e6)


def test_schema_helper_is_closed_and_fully_required():
    assert SCHEMA == {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }


@pytest.mark.parametrize(
    "msg, match",
    [
        (message(stop_reason="max_tokens"), "max_tokens"),
        (message(content=[SimpleNamespace(type="thinking", thinking="")]), "no text block"),
        (message(text="not json"), "not valid JSON"),
    ],
)
def test_bad_responses_raise(settings, credentials, msg, match):
    with pytest.raises(LLMError, match=match):
        call(LLM(settings, credentials, client=Client(msg)))


def test_refusal_without_fallback_raises(settings, credentials):
    with pytest.raises(LLMError, match="refusal"):
        call(LLM(settings, credentials, client=Client(message(stop_reason="refusal"))))


def test_refusal_then_fallback_both_refuse(settings, credentials):
    s = replace(settings, fallback_model_id="backup")
    client = Client(message(stop_reason="refusal"), message(stop_reason="refusal"))
    with pytest.raises(LLMError, match="no model produced an answer"):
        call(LLM(s, credentials, client=client))
    assert [c["model"] for c in client.calls] == [settings.model_id, "backup"]


def test_thinking_blocks_before_text_are_skipped(settings, credentials):
    msg = message(content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text='{"answer": "x"}')])
    assert call(LLM(settings, credentials, client=Client(msg))) == {"answer": "x"}


def test_client_construction_per_provider(settings, credentials, monkeypatch):
    from anthropic import Anthropic, AnthropicBedrockMantle

    bedrock = LLM(settings, credentials).client
    assert isinstance(bedrock, AnthropicBedrockMantle)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    direct = LLM(replace(settings, llm_provider="anthropic", model_id="claude-opus-5-5"), credentials).client
    assert isinstance(direct, Anthropic) and direct.api_key == "sk-test"


def test_anthropic_provider_requires_key(settings, credentials, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(KeyError, match="anthropic_api_key"):
        _ = LLM(replace(settings, llm_provider="anthropic"), credentials).client
