"""Tests for the AI writing assistant client."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from mailblast.config.settings import AppSettings
from mailblast.core.ai_assistant import (
    AiAssistantError,
    refine_email,
    resolve_provider_endpoint,
    split_quoted_reply,
    verify_ai_connection,
)


def test_split_quoted_reply_preserves_thread() -> None:
    text = "Sounds good, let's meet Tuesday.\n\nOn Mon, Jan 1, Alice wrote:\n> Can we meet?"
    draft, quoted = split_quoted_reply(text)
    assert draft == "Sounds good, let's meet Tuesday."
    assert "On Mon, Jan 1, Alice wrote:" in quoted
    assert "> Can we meet?" in quoted


def test_resolve_provider_endpoint_presets() -> None:
    url, model, req_key = resolve_provider_endpoint("ollama")
    assert url == "http://localhost:11434/v1"
    assert model == "llama3.2"
    assert req_key is False


def test_refine_email_requires_input_and_key() -> None:
    cfg = AppSettings(ai_enabled=True, ai_provider="openai")
    with pytest.raises(AiAssistantError, match="Type a subject or a few words"):
        refine_email(subject="", draft_body="", settings=cfg, api_key="sk-test")

    with pytest.raises(AiAssistantError, match="No API key configured"):
        refine_email(subject="Hello", draft_body="plz send file", settings=cfg, api_key="")


def test_refine_email_parses_json_response() -> None:
    cfg = AppSettings(ai_enabled=True, ai_provider="openai", ai_model="gpt-4o-mini")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "subject": "Project Timeline Update",
                            "body": "Hi Sarah,\n\nCould you please share the updated timeline by Friday?\n\nThanks,\nAlex",
                            "notes": "Fixed spelling and refined tone",
                        }
                    )
                }
            }
        ]
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.post.return_value = mock_resp

    with patch("mailblast.core.ai_assistant.httpx.Client", return_value=mock_client):
        res = refine_email(
            subject="projct timline",
            draft_body="hi sarah plz send updatd timline by fridy",
            tone="professional",
            sender_name="Alex",
            settings=cfg,
            api_key="sk-test",
        )

    assert res.subject == "Project Timeline Update"
    assert "updated timeline by Friday" in res.body
    assert res.notes == "Fixed spelling and refined tone"


def test_refine_email_handles_401_and_timeout() -> None:
    cfg = AppSettings(ai_enabled=True, ai_provider="openai")
    mock_resp = MagicMock()
    mock_resp.status_code = 401
    mock_resp.text = "Unauthorized"
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.post.return_value = mock_resp

    with patch("mailblast.core.ai_assistant.httpx.Client", return_value=mock_client):
        with pytest.raises(AiAssistantError, match="401 Unauthorized"):
            refine_email(subject="Test", draft_body="hi", settings=cfg, api_key="bad-key")

    mock_client.post.side_effect = httpx.TimeoutException("timeout")
    with patch("mailblast.core.ai_assistant.httpx.Client", return_value=mock_client):
        with pytest.raises(AiAssistantError, match="timed out"):
            refine_email(subject="Test", draft_body="hi", settings=cfg, api_key="sk-test")


def test_ai_connection_check() -> None:
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.post.return_value = mock_resp

    with patch("mailblast.core.ai_assistant.httpx.Client", return_value=mock_client):
        ok, msg = verify_ai_connection("openai", "", "", "sk-test")
    assert ok is True
    assert "Connected to" in msg


def test_gemini_404_auto_discovers_active_model() -> None:
    resp_404 = MagicMock()
    resp_404.status_code = 404
    resp_404.text = '{"error":{"code":404,"message":"models/gemini-2.5-flash is no longer available"}}'

    resp_models = MagicMock()
    resp_models.status_code = 200
    resp_models.json.return_value = {
        "data": [
            {"id": "models/text-embedding-004"},
            {"id": "models/gemini-2.5-flash"},
            {"id": "models/gemini-3.5-flash-lite"},
            {"id": "models/gemini-3.8-flash"},
        ]
    }

    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.json.return_value = {
        "choices": [{"message": {"content": '{"subject":"Hi","body":"Hello there!","notes":"ok"}'}}]
    }

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.post.side_effect = [resp_404, resp_ok]
    mock_client.get.return_value = resp_models

    with patch("mailblast.core.ai_assistant.httpx.Client", return_value=mock_client):
        ok, msg = verify_ai_connection("gemini", "", "gemini-2.5-flash", "gem-key")
    assert ok is True
    assert "gemini-3.8-flash" in msg

    mock_client.post.side_effect = [resp_404, resp_ok]
    cfg = AppSettings(ai_enabled=True, ai_provider="gemini", ai_model="gemini-2.5-flash")
    with patch("mailblast.core.ai_assistant.httpx.Client", return_value=mock_client):
        res = refine_email(subject="Hi", draft_body="helo", settings=cfg, api_key="gem-key")
    assert res.body == "Hello there!"
