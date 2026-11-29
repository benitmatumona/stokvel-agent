import re
import pytest

import agent.loop as loop_module
from agent.intent import IntentResult, IntentType
from agent.session import SessionState
from agent.store import SESSIONS


@pytest.fixture(autouse=True)
def clear_sessions():
    SESSIONS.clear()
    yield
    SESSIONS.clear()


@pytest.fixture
def mock_classifier(monkeypatch):
    async def fake_classify_intent(
        message,
        current_spec,
        conversation_history=None,
    ):
        text = message.lower()

        if re.search(r"\b(hello|hi|hey)\b", text):
            intent = IntentType.GREETING
        elif "how do i use" in text or "help" in text:
            intent = IntentType.APP_HELP
        elif "what have i entered" in text:
            intent = IntentType.GET_DRAFT
        elif "continue" in text:
            intent = IntentType.CONTINUE_WORKFLOW
        else:
            intent = IntentType.UPDATE_STOKVEL

        return IntentResult(
            intent=intent,
            confidence=0.99,
            arguments={},
        )

    monkeypatch.setattr(
        loop_module,
        "classify_intent",
        fake_classify_intent,
        raising=False,
    )


@pytest.mark.anyio
async def test_greeting_does_not_modify_stokvel_draft(mock_classifier):
    result = await loop_module.process_message("Hello")

    assert result["state"] == "drafting"
    assert result["group_spec"]["group_name"] is None
    assert result["group_spec"]["max_members"] is None
    assert "hello" in result["reply"].lower()

    session = SESSIONS[result["session_id"]]
    assert session.conversation_history[-1].role == "assistant"


@pytest.mark.anyio
async def test_app_help_does_not_interrupt_or_erase_workflow(mock_classifier):
    first = await loop_module.process_message(
        "Create a stokvel called Holiday Club with 10 members"
    )

    session_id = first["session_id"]

    help_result = await loop_module.process_message(
        "How do I use this app?",
        session_id,
    )

    assert help_result["state"] == "drafting"
    assert help_result["group_spec"]["group_name"] == "Holiday Club"
    assert help_result["group_spec"]["max_members"] == 10
    assert "help" in help_result["reply"].lower()

    session = SESSIONS[session_id]
    assert session.conversation_history[-2].content == (
        "How do I use this app?"
    )


@pytest.mark.anyio
async def test_get_draft_reports_information_without_changing_it(mock_classifier):
    first = await loop_module.process_message(
        "Create a stokvel called Holiday Club with 10 members "
        "contributing 0.5 SOL"
    )

    session_id = first["session_id"]

    result = await loop_module.process_message(
        "What have I entered?",
        session_id,
    )

    assert result["state"] == "awaiting_approval"
    assert result["group_spec"]["group_name"] == "Holiday Club"
    assert result["group_spec"]["max_members"] == 10
    assert result["group_spec"]["contribution_lamports"] == 500_000_000
    assert "Holiday Club" in result["reply"]


@pytest.mark.anyio
async def test_continue_resumes_the_outstanding_workflow(mock_classifier):
    first = await loop_module.process_message(
        "Create a stokvel called Holiday Club with 10 members"
    )

    session_id = first["session_id"]

    await loop_module.process_message(
        "How do I use this app?",
        session_id,
    )

    result = await loop_module.process_message(
        "Let's continue",
        session_id,
    )

    assert result["state"] == "drafting"
    assert result["group_spec"]["group_name"] == "Holiday Club"
    assert result["group_spec"]["max_members"] == 10
    assert "contribution" in result["reply"].lower()


@pytest.mark.anyio
async def test_normal_update_records_each_exchange_exactly_once(
    mock_classifier,
    monkeypatch,
):
    async def fake_extract_group_spec(message, current_spec):
        return current_spec

    monkeypatch.setattr(
        loop_module,
        "extract_group_spec",
        fake_extract_group_spec,
    )

    first = await loop_module.process_message("Please update my stokvel")

    session_id = first["session_id"]
    session = SESSIONS[session_id]

    assert len(session.conversation_history) == 2
    assert session.conversation_history[0].role == "user"
    assert session.conversation_history[0].content == "Please update my stokvel"
    assert session.conversation_history[1].role == "assistant"
    assert session.conversation_history[1].content == first["reply"]

    second = await loop_module.process_message(
        "I want to provide more details",
        session_id,
    )

    session = SESSIONS[session_id]

    assert len(session.conversation_history) == 4
    assert session.conversation_history[2].role == "user"
    assert session.conversation_history[2].content == "I want to provide more details"
    assert session.conversation_history[3].role == "assistant"
    assert session.conversation_history[3].content == second["reply"]
