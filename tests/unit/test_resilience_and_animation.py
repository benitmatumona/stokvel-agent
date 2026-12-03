"""The agent must never say "I didn't catch that" after its tools already worked,
the animation tool is whitelisted, and deploying needs no ts-node."""
import json

import httpx
import pytest

import agent.agent_loop as agent_loop
import agent.loop as loop_module
from agent import config, tools
from agent.session import AgentSession, SessionState
from agent.spec import GroupSpec
from agent.store import SESSIONS
from agent.toolkit import parse_ui_command, run_tool


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    SESSIONS.clear()
    monkeypatch.setattr(agent_loop, "GROQ_API_KEY", "test-key")
    monkeypatch.setattr(loop_module, "GROQ_API_KEY", "test-key")
    yield
    SESSIONS.clear()


def tool_call(name, **args):
    return {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def scripted(monkeypatch, *replies):
    queue = list(replies)

    async def fake(messages):
        return queue.pop(0) if queue else None

    monkeypatch.setattr(agent_loop, "_chat", fake)


@pytest.mark.anyio
async def test_name_saved_then_model_fails_still_confirms(monkeypatch):
    scripted(monkeypatch, {"content": "", "tool_calls": [tool_call("update_stokvel", group_name="Bennett")]}, None)
    r = await loop_module.process_message("call it Bennett", None, None)
    assert r["group_spec"]["group_name"] == "Bennett"
    assert "didn't catch" not in r["reply"].lower()
    assert "saved" in r["reply"].lower()


@pytest.mark.anyio
async def test_empty_reply_after_tool_is_confirmed_not_dropped(monkeypatch):
    scripted(monkeypatch, {"content": "", "tool_calls": [tool_call("set_animation", effect="snow")]}, {"content": ""})
    r = await loop_module.process_message("make it snow", None, None)
    assert r["ui_actions"] == [{"type": "set_animation", "effect": "snow"}]
    assert "snow" in r["reply"].lower()


@pytest.mark.anyio
async def test_chat_retries_rate_limit_then_succeeds(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": "slow down"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(agent_loop.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    out = await agent_loop._chat([{"role": "user", "content": "x"}])
    assert out["content"] == "hi" and calls["n"] == 3


@pytest.mark.anyio
async def test_chat_gives_up_after_attempts_and_records_why(monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(agent_loop.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})), **kw))
    assert await agent_loop._chat([{"role": "user", "content": "x"}]) is None
    assert "401" in agent_loop.LAST_ERROR["message"] or "HTTPStatusError" in agent_loop.LAST_ERROR["message"]


def test_animation_tool_validates_and_maps_aliases():
    assert run_tool("set_animation", {"effect": "fire", "speed": "fast"})[0] == {
        "type": "set_animation", "effect": "embers", "speed": "fast"}
    assert run_tool("set_animation", {"paused": True})[0] == {"type": "set_animation", "paused": True}
    assert run_tool("set_animation", {"effect": "lasers"}) is None
    assert run_tool("set_animation", {"speed": "warp"}) is None


def test_offline_animation_commands_and_no_false_positives():
    assert parse_ui_command("make it snow")[0]["args"] == {"effect": "snow"}
    assert parse_ui_command("stop the animation")[0]["args"] == {"effect": "none"}
    assert parse_ui_command("Snow Savers") == []
    assert parse_ui_command("I want 5 members in Rain Makers") == []


def test_client_state_keeps_only_valid_animation():
    out = agent_loop.clean_client_state({"animation": {"effect": "rain", "speed": "evil", "x": 1}})
    assert out["animation"] == {"effect": "rain"}


def test_agent_exposes_animation_tool_but_still_no_deploy_tool():
    names = {t["function"]["name"] for t in agent_loop.TOOLS}
    assert "set_animation" in names and not names & {"deploy", "approve"}


def test_state_shows_plain_sol_not_scientific():
    s = AgentSession(session_id="x", spec=GroupSpec(group_name="G", contribution_lamports=10**15, max_members=3))
    assert agent_loop.app_state(s, {})["draft"]["contribution_sol"] == "1000000"


def test_deploy_default_needs_no_ts_node():
    assert "ts-node" not in config.DEPLOY_COMMAND
    assert config.DEPLOY_COMMAND.startswith("node ")


def test_deploy_explains_missing_node_libraries(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "TEST_MODE", False)
    monkeypatch.setattr(tools, "_ROOT", str(tmp_path))
    monkeypatch.setattr(config, "DEPLOY_COMMAND", "node scripts/deploy_group.mjs")
    spec = GroupSpec(group_name="G", contribution_lamports=10, max_members=3)
    s = AgentSession(session_id="d", state=SessionState.APPROVED, explicit_approval=True, tests_passed=True,
                     tests_rules_hash=spec.rules_hash(), spec=spec)
    with pytest.raises(RuntimeError, match="yarn install"):
        tools.deploy_group(s)
