import pytest

from agent.intent import IntentType
from agent.loop import fallback_intent


@pytest.mark.parametrize(
    "message",
    [
        "Hello",
        "Hi there",
        "Hey!",
        "Good morning",
    ],
)
def test_recognizes_greetings(message):
    assert fallback_intent(message) == IntentType.GREETING


@pytest.mark.parametrize(
    "message",
    [
        "How do I use this app?",
        "Can you help me?",
        "How does this application work?",
    ],
)
def test_recognizes_app_help(message):
    assert fallback_intent(message) == IntentType.APP_HELP


@pytest.mark.parametrize(
    "message",
    [
        "What have I entered?",
        "Show me my stokvel details",
        "What is my current draft?",
    ],
)
def test_recognizes_draft_questions(message):
    assert fallback_intent(message) == IntentType.GET_DRAFT


@pytest.mark.parametrize(
    "message",
    [
        "Let's continue",
        "Continue",
        "Resume",
    ],
)
def test_recognizes_continue_requests(message):
    assert fallback_intent(message) == IntentType.CONTINUE_WORKFLOW


def test_stokvel_update_is_not_misclassified():
    assert (
        fallback_intent("Make it 10 members")
        == IntentType.UPDATE_STOKVEL
    )
