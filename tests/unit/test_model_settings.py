"""Reasoning models need room to think, and a failing model must say why."""
import httpx
import pytest
from fastapi.testclient import TestClient

import agent.agent_loop as agent_loop
import agent.main as main


def test_default_model_is_not_the_retired_one():
    from agent import config
    assert config.GROQ_MODEL != "llama-3.3-70b-versatile"


def test_reasoning_models_get_low_effort_and_a_big_token_budget(monkeypatch):
    captured = {}

    def handler(request: httpx.Request):
        import json
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(agent_loop.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(agent_loop, "GROQ_API_KEY", "k")
    monkeypatch.setattr(agent_loop, "REASONING_PARAMS", {"reasoning_effort": "low"})
    monkeypatch.setattr(agent_loop, "MIN_REPLY_TOKENS", 1500)
    import asyncio
    asyncio.run(agent_loop._chat([{"role": "user", "content": "x"}]))
    assert captured["reasoning_effort"] == "low" and captured["max_tokens"] == 1500


def test_llm_check_reports_the_real_reason_when_the_model_is_gone(monkeypatch):
    def handler(request: httpx.Request):
        return httpx.Response(404, json={"error": {"code": "model_not_found", "message": "gone"}})

    real = httpx.AsyncClient
    monkeypatch.setattr(agent_loop.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(agent_loop, "GROQ_API_KEY", "k")
    with TestClient(main.app) as client:
        body = client.get("/llm/check").json()
    assert body["ok"] is False and "model_not_found" in body["error"]


def test_llm_check_without_a_key_says_so():
    with TestClient(main.app) as client:
        body = client.get("/llm/check").json()
    assert body == {"ok": False, "error": "GROQ_API_KEY is not set."}
