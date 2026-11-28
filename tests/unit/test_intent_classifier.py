import pytest

from agent.intent import IntentType
from agent.intent_classifier import classify_intent
from agent.spec import GroupSpec


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {
            "choices": [
                {
                    "message": {
                        "content": self.content
                    }
                }
            ]
        }


class FakeAsyncClient:
    response_content = None
    captured_payload = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, *args, **kwargs):
        FakeAsyncClient.captured_payload = kwargs["json"]
        return FakeResponse(FakeAsyncClient.response_content)


class TimeoutAsyncClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, *args, **kwargs):
        import httpx
        raise httpx.TimeoutException("Simulated timeout")


@pytest.mark.anyio
async def test_classifies_ui_action(monkeypatch):
    FakeAsyncClient.response_content = (
        '{"intent": "UI_ACTION", '
        '"confidence": 0.99, '
        '"arguments": {"action": "set_theme", "theme": "dark"}}'
    )

    monkeypatch.setattr(
        "agent.intent_classifier.GROQ_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.intent_classifier.httpx.AsyncClient",
        FakeAsyncClient,
    )

    result = await classify_intent(
        message="Change the theme to dark",
        current_spec=GroupSpec(),
    )

    assert result.intent == IntentType.UI_ACTION
    assert result.arguments["action"] == "set_theme"
    assert result.arguments["theme"] == "dark"


@pytest.mark.anyio
async def test_conversation_history_is_sent_to_groq(monkeypatch):
    FakeAsyncClient.response_content = (
        '{"intent": "UPDATE_STOKVEL", '
        '"confidence": 0.97, '
        '"arguments": {"max_members": 10}}'
    )

    monkeypatch.setattr(
        "agent.intent_classifier.GROQ_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.intent_classifier.httpx.AsyncClient",
        FakeAsyncClient,
    )

    history = [
        {"role": "assistant", "content": "How many members?"},
        {"role": "user", "content": "Seven members"},
    ]

    result = await classify_intent(
        message="Actually, make it ten",
        current_spec=GroupSpec(max_members=7),
        conversation_history=history,
    )

    assert result.intent == IntentType.UPDATE_STOKVEL

    messages = FakeAsyncClient.captured_payload["messages"]
    contents = [message["content"] for message in messages]

    assert any("Seven members" in content for content in contents)
    assert any("Actually, make it ten" in content for content in contents)


@pytest.mark.anyio
async def test_missing_api_key_returns_unknown(monkeypatch):
    monkeypatch.setattr(
        "agent.intent_classifier.GROQ_API_KEY",
        None,
    )

    result = await classify_intent(
        message="Change the theme to dark",
        current_spec=GroupSpec(),
    )

    assert result.intent == IntentType.UNKNOWN


@pytest.mark.anyio
async def test_invalid_groq_response_returns_unknown(monkeypatch):
    FakeAsyncClient.response_content = (
        '{"intent": "DEPLOY_EVERYTHING", '
        '"confidence": 0.99, '
        '"arguments": {}}'
    )

    monkeypatch.setattr(
        "agent.intent_classifier.GROQ_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.intent_classifier.httpx.AsyncClient",
        FakeAsyncClient,
    )

    result = await classify_intent(
        message="Deploy everything",
        current_spec=GroupSpec(),
    )

    assert result.intent == IntentType.UNKNOWN


@pytest.mark.anyio
async def test_groq_timeout_returns_unknown(monkeypatch):
    monkeypatch.setattr(
        "agent.intent_classifier.GROQ_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.intent_classifier.httpx.AsyncClient",
        TimeoutAsyncClient,
    )

    result = await classify_intent(
        message="How do I use this app?",
        current_spec=GroupSpec(),
    )

    assert result.intent == IntentType.UNKNOWN
