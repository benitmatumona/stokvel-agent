"""The assistant must converse, teach, and run interface tools mid-workflow."""
import pytest

import agent.loop as loop_module
from agent.intent import IntentResult, IntentType
from agent.store import SESSIONS
from agent.toolkit import parse_ui_command, run_tool, run_tools


@pytest.fixture(autouse=True)
def clear_sessions():
    SESSIONS.clear()
    yield
    SESSIONS.clear()


async def say(message, session_id=None):
    return await loop_module.process_message(message, session_id)


# ---- the real transcript that failed ----

@pytest.mark.anyio
async def test_asking_for_help_while_asked_for_a_name_teaches_instead_of_naming():
    first = await say("Hi let me know if you can hear me")
    sid = first["session_id"]
    for phrase in (
        "Wait how do you use the app",
        "Um can you navigate on how to use this app",
        "Well uh help me understand the app",
    ):
        r = await say(phrase, sid)
        assert r["group_spec"]["group_name"] is None, phrase
        assert "Got it" not in r["reply"], phrase
        assert "members" in r["reply"].lower(), phrase
        assert "name your stokvel" in r["reply"], phrase  # nudged back to the flow


@pytest.mark.anyio
async def test_dollar_amounts_are_explained_not_ignored():
    r = await say("Call it Savers with seven members")
    r = await say("Um let's see 200 US", r["session_id"])
    assert "SOL" in r["reply"] and "dollars" in r["reply"]
    assert r["group_spec"]["contribution_lamports"] is None
    assert r["group_spec"]["max_members"] == 7


@pytest.mark.anyio
async def test_unrecognised_talk_is_not_reported_as_got_it():
    r = await say("Call it Savers with seven members")
    r = await say("so you mean you can hear me", r["session_id"])
    assert not r["reply"].startswith("Got it")
    assert r["group_spec"]["group_name"] == "Savers"


# ---- interface tools ----

@pytest.mark.anyio
async def test_theme_request_returns_a_validated_ui_action_and_keeps_draft():
    first = await say("Call it Savers with 7 members")
    r = await say("Can you change the theme to dark please", first["session_id"])
    assert r["ui_actions"] == [{"type": "set_theme", "theme": "dark"}]
    assert r["group_spec"]["group_name"] == "Savers"
    assert r["group_spec"]["max_members"] == 7


@pytest.mark.anyio
async def test_question_about_themes_explains_and_does_not_change_theme():
    r = await say("How do I change the theme?")
    assert r["ui_actions"] == []
    assert "ocean" in r["reply"].lower()


@pytest.mark.anyio
async def test_llm_can_request_several_tools_in_one_message(monkeypatch):
    async def fake(message, spec, history=None):
        return IntentResult(
            intent=IntentType.UI_ACTION,
            confidence=0.95,
            arguments={"calls": [
                {"tool": "set_theme", "args": {"theme": "ocean"}},
                {"tool": "set_voice", "args": {"voice_replies": False}},
                {"tool": "format_disk", "args": {}},  # not whitelisted
            ]},
        )
    monkeypatch.setattr(loop_module, "classify_intent", fake)
    r = await say("make it look like the sea and stop talking")
    assert r["ui_actions"] == [
        {"type": "set_theme", "theme": "ocean"},
        {"type": "set_voice", "voice_replies": False},
    ]


@pytest.mark.anyio
async def test_llm_answer_is_used_for_help_and_state_is_untouched(monkeypatch):
    async def fake_classify(message, spec, history=None):
        return IntentResult(intent=IntentType.APP_HELP, confidence=0.9, arguments={})

    async def fake_answer(message, session, history=None):
        return "Just tell me the name first."

    monkeypatch.setattr(loop_module, "classify_intent", fake_classify)
    monkeypatch.setattr(loop_module, "answer_question", fake_answer)
    r = await say("explain this to me like I'm five")
    assert r["reply"].startswith("Just tell me the name first.")
    assert r["state"] == "drafting"
    assert r["group_spec"]["group_name"] is None


@pytest.mark.anyio
async def test_help_during_approval_does_not_approve_or_lose_state():
    r = await say("Create a stokvel called Holiday Club with 10 members contributing 0.5 SOL")
    sid = r["session_id"]
    assert r["state"] == "awaiting_approval"
    r = await say("what does approve mean?", sid)
    assert r["state"] == "awaiting_approval"
    assert r["can_deploy"] is False
    assert "approve" in r["reply"].lower()


# ---- toolkit safety ----

def test_toolkit_rejects_unknown_tools_and_bad_arguments():
    assert run_tool("deploy_group", {}) is None
    assert run_tool("approve", {"yes": True}) is None
    assert run_tool("set_theme", {"theme": "<script>"}) is None
    assert run_tool("set_assistant", {"action": "explode"}) is None
    assert run_tool("set_voice", {"voice_replies": "yes"}) is None
    assert run_tools("not a list") == ([], [])


def test_toolkit_cannot_reach_approval_or_deploy():
    from agent.toolkit import TOOL_CATALOG
    assert not {"approve", "deploy_group", "run_attack_tests"} & set(TOOL_CATALOG)


@pytest.mark.parametrize("text,expected", [
    ("switch to dark theme", {"theme": "dark"}),
    ("ocean theme", {"theme": "ocean"}),
    ("change the theme", {"theme": "next"}),
    ("go back to automatic theme", {"theme": "auto"}),
])
def test_parse_theme_commands(text, expected):
    assert parse_ui_command(text) == [{"tool": "set_theme", "args": expected}]


@pytest.mark.parametrize("text", [
    "Dark Horse Savers",
    "dark horse stokvel for twelve people with a light penalty",
    "seven members",
])
def test_names_and_data_are_not_commands(text):
    assert parse_ui_command(text) == []


def test_voice_and_assistant_commands():
    assert parse_ui_command("turn off voice replies") == [
        {"tool": "set_voice", "args": {"voice_replies": False}}]
    assert parse_ui_command("hide the assistant") == [
        {"tool": "set_assistant", "args": {"action": "hide"}}]


@pytest.mark.anyio
async def test_can_you_hear_me_gets_a_natural_reply_and_no_name():
    r = await say("Hi let me know if you can hear me")
    assert r["reply"].startswith(("Hello!", "Yes, I'm here"))
    assert r["group_spec"]["group_name"] is None


@pytest.mark.anyio
async def test_bare_answers_fill_the_detail_that_was_asked_for():
    r = await say("Money")
    sid = r["session_id"]
    r = await say("Seven let's say seven", sid)
    assert r["group_spec"]["max_members"] == 7
    r = await say("um zero point five", sid)  # words are not guessed as amounts
    assert r["group_spec"]["contribution_lamports"] is None
    r = await say("0.5", sid)
    assert r["group_spec"]["contribution_lamports"] == 500_000_000
    assert r["state"] == "awaiting_approval"


@pytest.mark.anyio
async def test_bare_dollar_amount_is_never_taken_as_sol():
    r = await say("Money")
    r = await say("seven", r["session_id"])
    r = await say("200 dollars", r["session_id"])
    assert r["group_spec"]["contribution_lamports"] is None
    assert "SOL" in r["reply"]


@pytest.mark.anyio
async def test_a_number_does_not_become_the_name():
    r = await say("seven")
    assert r["group_spec"]["group_name"] is None
    assert r["group_spec"]["max_members"] is None


# ---- after approval the assistant keeps talking and guides the next step ----

@pytest.mark.anyio
async def test_after_approval_chat_still_works_and_points_to_the_button():
    r = await say("Create a stokvel called Bennett with 17 members contributing 0.5 SOL")
    sid = r["session_id"]
    r = await say("I approve", sid)
    assert r["state"] == "approved"
    assert "Run safety tests" in r["reply"]

    for question in ("how do I use it after creating it", "all right can I see the process"):
        r = await say(question, sid)
        assert r["state"] == "approved"
        assert "Run safety tests" in r["reply"], question
        assert "Got it" not in r["reply"]

    r = await say("can you change the theme", sid)
    assert r["ui_actions"] == [{"type": "set_theme", "theme": "next"}]

    r = await say("make it 12 members", sid)  # details stay locked
    assert "locked" in r["reply"]
    assert r["group_spec"]["max_members"] == 17


@pytest.mark.anyio
async def test_speech_to_text_i_prove_counts_as_approval():
    r = await say("Create a stokvel called Bennett with 17 members contributing 0.5 SOL")
    r = await say("I prove", r["session_id"])
    assert r["state"] == "approved"


@pytest.mark.anyio
async def test_huge_amount_without_unit_is_not_locked_in():
    r = await say("Call it Bennett with 17 members")
    r = await say("each must pay 1000", r["session_id"])
    assert r["group_spec"]["contribution_lamports"] is None
    assert r["state"] == "drafting"
    r = await say("1000 SOL", r["session_id"])
    assert r["group_spec"]["contribution_lamports"] == 1000 * 10**9


@pytest.mark.parametrize("text", ["can you make it Orange", "make the theme orange", "turn it blue"])
def test_colour_words_change_the_theme(text):
    assert parse_ui_command(text)[0]["tool"] == "set_theme"
