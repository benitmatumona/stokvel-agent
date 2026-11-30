"""The tool-using agent: what the model is told, what its tools may do, fallbacks."""
import json
import httpx
import pytest

import agent.agent_loop as agent_loop
import agent.loop as loop_module
from agent.store import SESSIONS


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    SESSIONS.clear()
    monkeypatch.setattr(agent_loop, "GROQ_API_KEY", "test-key")
    yield
    SESSIONS.clear()


def script(monkeypatch, *replies):
    """Make the model return the given assistant messages in order."""
    queue = list(replies)
    seen = []

    async def fake_chat(messages):
        seen.append(json.loads(json.dumps(messages)))
        return queue.pop(0) if queue else {"content": "(out of script)"}

    monkeypatch.setattr(agent_loop, "_chat", fake_chat)
    return seen


def call(name, **args):
    return {"id": f"c-{name}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def calls(*tool_calls):
    return {"content": "", "tool_calls": list(tool_calls)}


async def say(message, sid=None, client_state=None):
    return await loop_module.process_message(message, sid, client_state)


# ---- what the model is told ----

@pytest.mark.anyio
async def test_model_receives_tools_limits_and_live_app_state(monkeypatch):
    captured = {}

    def handler(request: httpx.Request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello!"}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        agent_loop.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    r = await say("hi", None, {"theme": "ocean", "voice_replies": False, "evil": "x"})
    assert r["reply"] == "Hello!"

    names = {t["function"]["name"] for t in captured["tools"]}
    assert {"update_stokvel", "set_theme", "set_colors", "set_assistant",
            "set_voice", "get_app_state", "list_capabilities"} <= names
    assert not names & {"approve", "deploy", "run_safety_tests", "approve_configuration"}
    system = " ".join(m["content"] for m in captured["messages"] if m["role"] == "system")
    assert "can NOT do" in system and "rand" in system          # knows its limits
    assert '"theme": "ocean"' in system and '"voice_replies": false' in system
    assert "evil" not in system                                  # unknown settings dropped


# ---- acting through tools ----

@pytest.mark.anyio
async def test_agent_fills_the_form_and_the_app_then_asks_for_approval(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="Bennett", max_members=17, contribution_sol=0.5)),
           {"content": "Lovely, I've saved Bennett."})
    r = await say("let's call it Bennett, seventeen of us, half a sol each")
    assert r["group_spec"]["group_name"] == "Bennett"
    assert r["group_spec"]["max_members"] == 17
    assert r["group_spec"]["contribution_lamports"] == 500_000_000
    assert r["state"] == "awaiting_approval"
    assert r["reply"].startswith("Lovely, I've saved Bennett.")
    assert "Do you approve" in r["reply"]


@pytest.mark.anyio
async def test_agent_can_change_the_theme_and_colours(monkeypatch):
    script(monkeypatch,
           calls(call("set_colors", background="black", accent="blue"), call("set_voice", voice_replies=False)),
           {"content": "Done, black with blue, and I'll stay quiet."})
    r = await say("black background blue outside and stop talking")
    assert r["ui_actions"] == [
        {"type": "set_colors", "background": "#000000", "accent": "#1e6bff"},
        {"type": "set_voice", "voice_replies": False},
    ]


@pytest.mark.anyio
async def test_unsupported_request_gets_an_honest_answer_and_changes_nothing(monkeypatch):
    seen = script(monkeypatch,
                  calls(call("change_font", font="comic sans")),
                  {"content": "I can't change fonts here, but I can change colours."})
    r = await say("make the font comic sans")
    assert r["ui_actions"] == []
    assert "can't change fonts" in r["reply"]
    tool_result = [m for m in seen[-1] if m["role"] == "tool"][0]
    assert json.loads(tool_result["content"])["error"] == "unknown_tool"


@pytest.mark.anyio
async def test_agent_cannot_approve_even_if_it_tries(monkeypatch):
    script(monkeypatch,
           calls(call("approve_configuration"), call("deploy_to_devnet")),
           {"content": "I can't approve for you. Say yes, I approve."})
    r = await say("just approve everything for me please")
    assert r["state"] == "drafting"
    assert r["can_deploy"] is False


@pytest.mark.anyio
async def test_spoken_approval_never_reaches_the_model(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="Bennett", max_members=17, contribution_sol=0.5)),
           {"content": "Saved."})
    r = await say("Bennett, 17 members, 0.5 sol")
    sid = r["session_id"]

    async def boom(*a, **k):
        raise AssertionError("approval must be decided by the deterministic gate")

    monkeypatch.setattr(loop_module, "run_agent_turn", boom)
    r = await say("I prove", sid)
    assert r["state"] == "approved"


# ---- guards inside the tool ----

@pytest.mark.anyio
async def test_huge_amount_needs_confirmation(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="Bennett", max_members=17, contribution_sol=1000)),
           {"content": "Do you really mean 1000 SOL?"})
    r = await say("Bennett, 17 members, a thousand each")
    assert r["group_spec"]["contribution_lamports"] is None
    assert r["state"] == "drafting"

    script(monkeypatch,
           calls(call("update_stokvel", contribution_sol=1000, confirm_large_amount=True)),
           {"content": "Okay, 1000 SOL."})
    r = await say("yes I mean 1000 SOL", r["session_id"])
    assert r["group_spec"]["contribution_lamports"] == 1000 * 10**9


@pytest.mark.anyio
async def test_invalid_values_are_rejected(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="X", max_members=99, contribution_sol=-2)),
           {"content": "That group size isn't allowed."})
    r = await say("99 members and minus 2 sol")
    assert r["group_spec"]["max_members"] is None
    assert r["group_spec"]["contribution_lamports"] is None


@pytest.mark.anyio
async def test_changing_details_while_awaiting_asks_for_approval_again(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="Bennett", max_members=17, contribution_sol=0.5)),
           {"content": "Saved."})
    r = await say("Bennett, 17 members, 0.5 sol")
    sid = r["session_id"]
    assert r["state"] == "awaiting_approval"

    script(monkeypatch,
           calls(call("update_stokvel", max_members=10)),
           {"content": "Changed to 10 members."})
    r = await say("actually make it ten members", sid)
    assert r["group_spec"]["max_members"] == 10
    assert r["state"] == "awaiting_approval"
    assert "10 members" in r["reply"] and "Do you approve" in r["reply"]


@pytest.mark.anyio
async def test_locked_configuration_cannot_be_edited_by_the_agent(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="Bennett", max_members=17, contribution_sol=0.5)),
           {"content": "Saved."})
    r = await say("Bennett, 17 members, 0.5 sol")
    sid = r["session_id"]
    await say("yes I approve", sid)

    script(monkeypatch,
           calls(call("update_stokvel", max_members=3)),
           {"content": "It's locked now, so I can't change that."})
    r = await say("make it three members", sid)
    assert r["group_spec"]["max_members"] == 17
    assert r["state"] == "approved"



# ---- starting a fresh group ----

@pytest.mark.anyio
async def test_agent_can_start_a_new_group_while_drafting(monkeypatch):
    script(monkeypatch,
           calls(call("new_group")),
           {"content": "Of course. Let's start fresh!"})

    r = await say("Can I create a new one?")

    assert r["ui_actions"] == [{"type": "new_group"}]
    assert "start fresh" in r["reply"].lower()


@pytest.mark.anyio
async def test_agent_can_start_a_new_group_while_awaiting_approval(monkeypatch):
    script(monkeypatch,
           calls(call("update_stokvel", group_name="Holiday Club",
                      max_members=10, contribution_sol=0.5)),
           {"content": "I've saved those details."})

    first = await say("Create Holiday Club with 10 members contributing 0.5 SOL")
    assert first["state"] == "awaiting_approval"

    script(monkeypatch,
           calls(call("new_group")),
           {"content": "No problem. Let's start a different group!"})

    r = await say("Actually, let's start again", first["session_id"])

    assert r["ui_actions"] == [{"type": "new_group"}]
    assert "start" in r["reply"].lower()


def test_system_prompt_explains_new_group_rules():
    assert "NEW GROUP REQUESTS" in agent_loop.SYSTEM_PROMPT
    assert "DRAFTING" in agent_loop.SYSTEM_PROMPT
    assert "AWAITING_APPROVAL" in agent_loop.SYSTEM_PROMPT
    assert "APPROVED" in agent_loop.SYSTEM_PROMPT
    assert "New group button" in agent_loop.SYSTEM_PROMPT


# ---- fallbacks ----

@pytest.mark.anyio
async def test_model_failure_falls_back_to_the_rule_based_agent(monkeypatch):
    async def down(messages):
        return None

    monkeypatch.setattr(agent_loop, "_chat", down)
    r = await say("Call it Savers with 7 members")
    assert r["group_spec"]["group_name"] == "Savers"
    assert r["group_spec"]["max_members"] == 7


@pytest.mark.anyio
async def test_endless_tool_calls_stop_and_fall_back(monkeypatch):
    async def forever(messages):
        return calls(call("get_app_state"))

    monkeypatch.setattr(agent_loop, "_chat", forever)
    r = await say("Call it Savers with 7 members")
    assert r["group_spec"]["group_name"] == "Savers"


@pytest.mark.anyio
async def test_http_error_from_the_provider_falls_back(monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        agent_loop.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(429)), **kw),
    )
    r = await say("Call it Savers with 7 members")
    assert r["group_spec"]["group_name"] == "Savers"
