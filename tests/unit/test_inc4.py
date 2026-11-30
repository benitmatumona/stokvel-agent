"""Approval after a declined review, the test button without Anchor, the AI-first
greeting, custom colours, and misheard "SOL"."""
import json

import pytest
from fastapi.testclient import TestClient

import agent.agent_loop as agent_loop
import agent.loop as loop_module
import agent.main as main
import agent.tools as tools
from agent.session import AgentSession, SessionState
from agent.simulation import Group, run_simulation
from agent.spec import GroupSpec
from agent.store import SESSIONS, get_session, save_session
from agent.toolkit import normalize_color, run_tool


@pytest.fixture(autouse=True)
def clean():
    SESSIONS.clear()
    yield
    SESSIONS.clear()


async def say(message, sid=None):
    return await loop_module.process_message(message, sid)


# ---- the bug in the transcript: "no", then "I approve" did nothing ----

@pytest.mark.anyio
async def test_approving_unchanged_rules_after_declining_works():
    r = await say("call it money, 20 members, 0.7 SOL each")
    sid = r["session_id"]
    assert r["state"] == "awaiting_approval"
    assert (await say("no I don't approve", sid))["state"] == "drafting"
    r = await say("alright I approve", sid)
    assert r["state"] == "approved"
    assert "Run safety tests" in r["reply"]


@pytest.mark.anyio
async def test_approving_after_changing_details_shows_the_new_summary_first():
    r = await say("call it money, 20 members, 0.7 SOL each")
    sid = r["session_id"]
    await say("no", sid)
    session = get_session(sid)
    session.spec = session.spec.model_copy(update={"max_members": 10})
    save_session(session)
    r = await say("yes I approve", sid)
    assert r["state"] == "awaiting_approval"      # shown again, not silently approved
    assert "10 members" in r["reply"]
    assert (await say("yes I approve", sid))["state"] == "approved"


@pytest.mark.anyio
async def test_approve_with_nothing_to_approve_does_not_approve():
    r = await say("yes I approve")
    assert r["state"] == "drafting"


@pytest.mark.anyio
@pytest.mark.parametrize("phrase", ["ok I approve", "Yes, I approve it.", "alright yes", "go for it"])
async def test_natural_approval_phrases(phrase):
    r = await say("call it money, 5 members, 1 SOL each")
    assert (await say(phrase, r["session_id"]))["state"] == "approved"


@pytest.mark.anyio
async def test_approval_with_a_change_attached_does_not_approve():
    r = await say("call it money, 5 members, 1 SOL each")
    r = await say("yes but make it 12 members", r["session_id"])
    assert r["state"] != "approved"


# ---- speech-to-text hears "soul" ----

@pytest.mark.parametrize("heard", ["3 soul", "3 saul", "3 s o l", "3 SOL", "3sol"])
def test_misheard_sol_is_normalised(heard):
    assert loop_module.normalize_sol_words(heard) == "3 SOL"


@pytest.mark.anyio
async def test_misheard_soul_after_a_number_is_accepted_as_sol():
    r = await say("call it money, 20 members, 3 soul each")
    assert r["group_spec"]["contribution_lamports"] == 3_000_000_000


# ---- the test button ----

def approved_session(members=6, sol=1):
    session = AgentSession(
        session_id="s1", state=SessionState.APPROVED, explicit_approval=True,
        spec=GroupSpec(group_name="g", max_members=members, contribution_lamports=sol * 10**9),
    )
    save_session(session)
    return session


def test_tests_run_in_simulation_when_anchor_is_missing(monkeypatch):
    monkeypatch.setattr("agent.config.TEST_MODE", False)
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    session = approved_session()
    report = tools.run_attack_tests(session)
    assert report["mode"] == "simulation" and report["passed"] is True
    assert "not installed" in report["output"]
    assert session.tests_passed is True
    assert session.tests_rules_hash == session.spec.rules_hash()


def test_test_endpoint_returns_200_not_500_without_anchor(monkeypatch):
    monkeypatch.setattr("agent.config.TEST_MODE", False)
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    approved_session()
    with TestClient(main.app) as client:
        res = client.post("/sessions/s1/test")
    assert res.status_code == 200
    body = res.json()
    assert body["tests_passed"] is True and body["report"]["mode"] == "simulation"
    assert len(body["report"]["checks"]) >= 10


def test_test_endpoint_still_refuses_before_approval():
    save_session(AgentSession(session_id="s2"))
    with TestClient(main.app) as client:
        assert client.post("/sessions/s2/test").status_code == 409


def test_real_anchor_failure_is_reported_not_raised(monkeypatch):
    monkeypatch.setattr("agent.config.TEST_MODE", False)
    monkeypatch.setattr(tools.shutil, "which", lambda name: "/usr/bin/" + name)

    class Proc:
        returncode = 1
        stdout, stderr = "boom", ""

    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: Proc())
    session = approved_session()
    report = tools.run_attack_tests(session)
    assert report["passed"] is False and session.tests_passed is False
    assert "boom" in report["output"]


def test_deploy_without_toolchain_gives_a_clear_502(monkeypatch):
    monkeypatch.setattr("agent.config.TEST_MODE", False)
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    session = approved_session()
    session.tests_passed = True
    session.tests_rules_hash = session.spec.rules_hash()
    save_session(session)
    with TestClient(main.app) as client:
        res = client.post("/sessions/s1/deploy")
    assert res.status_code == 502
    assert "not installed" in res.json()["detail"]


@pytest.mark.parametrize("members", [2, 3, 12, 20])
def test_simulation_passes_for_every_group_size(members):
    result = run_simulation(GroupSpec(max_members=members, contribution_lamports=700_000_000))
    assert result["passed"], result["failed"]


def test_simulation_catches_a_broken_rule(monkeypatch):
    def broken_payout(self, recipient):                    # forgets to check contributions
        self.contributed = {m: True for m in self.members}
        original(self, recipient)
    original = Group.payout
    monkeypatch.setattr(Group, "payout", broken_payout)
    result = run_simulation(GroupSpec(max_members=4, contribution_lamports=10**9))
    assert result["passed"] is False


# ---- the assistant speaks first ----

def test_chat_start_without_a_model_still_greets_and_asks_for_the_name():
    with TestClient(main.app) as client:
        body = client.post("/chat/start", json={}).json()
    assert body["llm"] is False
    assert "Stokvel Buddy" in body["reply"] and "call your stokvel" in body["reply"]
    assert get_session(body["session_id"]).conversation_history[0].role == "assistant"


def test_chat_start_uses_the_model_when_available(monkeypatch):
    seen = []

    async def fake_chat(messages):
        seen.append(messages)
        return {"content": "Howzit! Ready to build a stokvel? What's it called?"}

    monkeypatch.setattr(agent_loop, "GROQ_API_KEY", "k")
    monkeypatch.setattr(agent_loop, "_chat", fake_chat)
    with TestClient(main.app) as client:
        body = client.post("/chat/start", json={"client_state": {"theme": "dark"}}).json()
    assert body["reply"].startswith("Howzit!") and body["llm"] is True
    assert "opened the app" in seen[0][-1]["content"]
    assert "dark" in seen[0][1]["content"]


def test_chat_start_falls_back_if_the_model_fails(monkeypatch):
    async def fake_chat(messages):
        return None

    monkeypatch.setattr(agent_loop, "GROQ_API_KEY", "k")
    monkeypatch.setattr(agent_loop, "_chat", fake_chat)
    with TestClient(main.app) as client:
        assert "Stokvel Buddy" in client.post("/chat/start", json={}).json()["reply"]


def test_system_prompt_gives_the_agent_humour_scope_and_the_soul_fix():
    prompt = agent_loop.SYSTEM_PROMPT
    assert "joke" in prompt and "soul" in prompt and "THIS app" in prompt
    assert "NEVER approve" in prompt or "can NEVER approve" in prompt


# ---- colours ----

@pytest.mark.parametrize("given,expected", [
    ("orange", "#ff8a00"), ("Black", "#000000"), ("#FFF", "#ffffff"), ("1e6bff", "#1e6bff"),
])
def test_normalize_color(given, expected):
    assert normalize_color(given) == expected


@pytest.mark.parametrize("bad", ["", None, "javascript:alert(1)", "url(x)", "#12", "rgb(1,2,3)"])
def test_bad_colours_are_rejected(bad):
    assert normalize_color(bad) is None
    assert run_tool("set_colors", {"background": bad}) is None


def test_black_background_orange_text():
    action, _ = run_tool("set_colors", {"background": "black", "text": "orange"})
    assert action == {"type": "set_colors", "background": "#000000", "text": "#ff8a00"}


def test_set_colors_needs_at_least_one_colour():
    assert run_tool("set_colors", {}) is None


def test_agent_cannot_use_new_group_after_approval():
    session = approved_session()
    turn = agent_loop._Turn(session, {})
    result = agent_loop.execute_tool(turn, "new_group", {})
    assert result["ok"] is False and turn.ui_actions == []


def test_approval_is_still_not_a_tool():
    names = {t["function"]["name"] for t in agent_loop.TOOLS}
    assert not names & {"approve", "deploy", "run_tests", "approve_configuration", "deploy_group"}


@pytest.mark.anyio
@pytest.mark.parametrize("phrase", ["no I dont approve", "I do not approve", "nope not yet", "no wait", "I can't approve this"])
async def test_natural_rejection_phrases(phrase):
    r = await say("call it money, 5 members, 1 SOL each")
    r = await say(phrase, r["session_id"])
    assert r["state"] == "drafting" and "nothing was created" in r["reply"].lower()


@pytest.mark.anyio
async def test_a_long_sentence_starting_with_no_is_not_treated_as_a_rejection():
    r = await say("call it money, 5 members, 1 SOL each")
    r = await say("no wait actually what does devnet mean exactly", r["session_id"])
    assert r["state"] == "awaiting_approval"
