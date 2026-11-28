import pytest
from pydantic import ValidationError

from agent.intent import IntentResult, IntentType


def test_app_help_intent():
    result = IntentResult(
        intent=IntentType.APP_HELP,
        confidence=0.98,
    )

    assert result.intent == IntentType.APP_HELP


def test_ui_action_intent():
    result = IntentResult(
        intent=IntentType.UI_ACTION,
        confidence=0.99,
        arguments={
            "action": "set_theme",
            "theme": "dark",
        },
    )

    assert result.arguments["action"] == "set_theme"
    assert result.arguments["theme"] == "dark"


def test_update_stokvel_intent():
    result = IntentResult(
        intent=IntentType.UPDATE_STOKVEL,
        confidence=0.95,
    )

    assert result.intent == IntentType.UPDATE_STOKVEL


def test_unknown_intent_is_supported():
    result = IntentResult(
        intent=IntentType.UNKNOWN,
        confidence=0.40,
    )

    assert result.intent == IntentType.UNKNOWN


def test_confidence_must_be_between_zero_and_one():
    with pytest.raises(ValidationError):
        IntentResult(
            intent=IntentType.APP_HELP,
            confidence=1.5,
        )


def test_invalid_intent_is_rejected():
    with pytest.raises(ValidationError):
        IntentResult(
            intent="DEPLOY_EVERYTHING",
            confidence=0.99,
        )
