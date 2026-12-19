"""Offline request-contract and evidence regression for GPT-6 Luna."""
import json
from pathlib import Path
import sys
from unittest.mock import Mock, MagicMock

import httpx
import pytest
from openai import OpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from answer import ask, REFUSAL

PASSAGE = {"title": "Policy", "section": "Review", "source": "sample",
           "text": "A qualified employee must review the draft."}


@pytest.mark.parametrize("configured,expected", [
    (None, "gpt-6-luna"), ("gpt-6-luna", "gpt-6-luna"),
    ("gpt-6.1-terra", "gpt-6.1-terra"),
])
def test_sdk_serializes_bounded_json_request(monkeypatch, configured, expected):
    if configured is None:
        monkeypatch.delenv("OPENAI_MODEL", raising=False)
    else:
        monkeypatch.setenv("OPENAI_MODEL", configured)
    seen = []

    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={
            "id": "offline", "object": "chat.completion", "created": 0,
            "model": expected, "choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": json.dumps({
                "answer": "Review is required.",
                "citations": [{"passage": 1, "quote": PASSAGE["text"]}],
            })}}]
        })

    with OpenAI(api_key="offline-only", base_url="https://example.invalid/v1",
                max_retries=0, http_client=httpx.Client(
                    transport=httpx.MockTransport(respond))) as client:
        result = ask("Who must review?", search=lambda _: [PASSAGE], client=client)
    assert len(seen) == 1
    body = seen[0]
    assert body["model"] == expected
    assert body["reasoning_effort"] == "none"
    assert body["temperature"] == 0
    assert body["max_completion_tokens"] == 600
    assert "max_tokens" not in body
    assert body["response_format"] == {"type": "json_object"}
    assert result["citations"][0]["quote"] == PASSAGE["text"]


@pytest.mark.parametrize("old", [
    "gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini",
    "gpt-4o-mini-2024-07-18", "gpt-6.2-sol", "",
])
def test_unapproved_config_stops_before_paid_retrieval(monkeypatch, old):
    monkeypatch.setenv("OPENAI_MODEL", old)
    search, client = Mock(), Mock()
    with pytest.raises(ValueError, match="OPENAI_MODEL"):
        ask("Who must review?", search=search, client=client)
    search.assert_not_called()
    client.chat.completions.create.assert_not_called()


def test_new_model_output_still_refuses_invented_quote(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6-luna")
    client = MagicMock()
    client.chat.completions.create.return_value.choices[0].message.content = json.dumps(
        {"answer": "Unverified claim", "citations": [{"passage": 1, "quote": "Invented quotation"}]}
    )
    assert ask("Who must review?", search=lambda _: [PASSAGE], client=client) == {
        "answer": REFUSAL, "citations": []}
