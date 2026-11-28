"""Groq-powered conversational intent classification."""

import json
import logging

import httpx

from agent.config import GROQ_API_KEY, GROQ_MODEL, GROQ_URL
from agent.intent import IntentResult, IntentType
from agent.spec import GroupSpec

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """
You are the intent classifier for a stokvel application assistant.

Your job is to understand the user's latest message using the conversation
history and current stokvel draft.

Return ONLY a valid JSON object with this structure:

{
    "intent": "APP_HELP",
    "confidence": 0.95,
    "arguments": {}
}

Supported intents:

GREETING:
The user is greeting the assistant or making social conversation.

APP_HELP:
The user wants instructions or an explanation of how to use the application.

GENERAL_QUESTION:
The user asks a general question that is not a request to modify the stokvel.

GET_DRAFT:
The user wants to know what information has already been entered.

UPDATE_STOKVEL:
The user provides, corrects, or changes stokvel information.
Examples include group name, member count and contribution amount.

CONTINUE_WORKFLOW:
The user wants to resume an interrupted stokvel creation process.

UI_ACTION:
The user requests an interface action, such as changing the theme,
navigating to a page, or showing or hiding the avatar.

UNKNOWN:
The request is unclear or does not fit the supported categories.

Rules:

1. Classify the LATEST user message, not an earlier message.
2. Use conversation history to understand references such as
   "make it ten", "change that", and "let's continue".
3. Never invent stokvel information.
4. Never treat a question as stokvel information.
5. Never interpret a user's message as approval to deploy.
6. Never create deployment or approval instructions.
7. For UPDATE_STOKVEL, include only explicitly supported changes
   in arguments.
8. For UI_ACTION, include the requested action and its arguments.
9. Confidence must be between 0 and 1.
10. If uncertain, return UNKNOWN.
"""


def _unknown() -> IntentResult:
    """Return a safe result when classification is unavailable."""
    return IntentResult(
        intent=IntentType.UNKNOWN,
        confidence=0.0,
        arguments={},
    )


async def classify_intent(
    message: str,
    current_spec: GroupSpec,
    conversation_history: list[dict[str, str]] | None = None,
) -> IntentResult:
    """Classify a message using Groq and conversation context.

    This function only interprets user intent. It never executes actions.
    """

    if not GROQ_API_KEY:
        return _unknown()

    history = conversation_history or []

    # Keep the context bounded to avoid sending an unlimited conversation.
    recent_history = history[-12:]

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT,
        },
        {
            "role": "system",
            "content": (
                "Current stokvel draft:\n"
                + current_spec.model_dump_json()
            ),
        },
    ]

    for item in recent_history:
        role = item.get("role")
        content = item.get("content")

        if role not in {"user", "assistant"}:
            continue

        if not isinstance(content, str) or not content.strip():
            continue

        messages.append({
            "role": role,
            "content": content,
        })

    messages.append({
        "role": "user",
        "content": message,
    })

    payload = {
        "model": GROQ_MODEL,
        "temperature": 0,
        "messages": messages,
        "response_format": {
            "type": "json_object",
        },
    }

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                GROQ_URL,
                headers=headers,
                json=payload,
            )
            response.raise_for_status()

        content = response.json()["choices"][0]["message"]["content"]
        data = json.loads(content)

        return IntentResult.model_validate(data)

    except (
        httpx.HTTPError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        logger.warning(
            "Intent classification failed (%s). Returning UNKNOWN.",
            type(exc).__name__,
        )
        return _unknown()
