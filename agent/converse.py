"""Natural conversation: answer questions about the app and about stokvels.

This only produces words. It never changes the draft, approves or deploys.
"""

import logging

import httpx

from agent.app_guide import APP_GUIDE, offline_answer
from agent.config import GROQ_API_KEY, GROQ_MODEL, GROQ_URL, MIN_REPLY_TOKENS, REASONING_PARAMS
from agent.session import AgentSession
from agent.toolkit import catalog_for_prompt

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """
You are the voice assistant inside the "Stokvel by Voice" app. You are talking
to a person, often by speech, so answer the way a friendly, patient guide would
speak: plain words, usually 1 to 3 short sentences, no markdown, no lists.

Teach and explain. If the person seems lost, walk them through the next step.
Use ONLY the app facts below when describing the app; if you do not know
something about the app, say so instead of guessing.

You cannot approve, test or deploy anything, and you must never say that you
did. Those need the person's explicit approval and the on-screen buttons.
You can change the app's look and behaviour when asked; the tools are:
{tools}
When someone asks for one of these, tell them to just say it (for example
"switch to dark theme") if it has not been done yet.

APP FACTS
{guide}
""".strip()


async def answer_question(
    message: str,
    session: AgentSession,
    history: list[dict[str, str]] | None = None,
) -> str | None:
    """Return a spoken-style answer, or None if nothing sensible is available."""
    if GROQ_API_KEY:
        messages = [
            {
                "role": "system",
                "content": SYSTEM_PROMPT.format(
                    tools=catalog_for_prompt(), guide=APP_GUIDE
                ),
            },
            {
                "role": "system",
                "content": (
                    f"Current stokvel draft: {session.spec.model_dump_json()}. "
                    f"Workflow state: {session.state.value}."
                ),
            },
        ]
        for item in (history or [])[-10:]:
            if item.get("role") in {"user", "assistant"} and item.get("content"):
                messages.append({"role": item["role"], "content": item["content"]})
        messages.append({"role": "user", "content": message})

        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(
                    GROQ_URL,
                    headers={
                        "Authorization": f"Bearer {GROQ_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": GROQ_MODEL,
                        "temperature": 0.4,
                        "max_tokens": max(220, MIN_REPLY_TOKENS),
                        **REASONING_PARAMS,
                        "messages": messages,
                    },
                )
                response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
            if isinstance(text, str) and text.strip():
                return text.strip()[:1200]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            logger.warning("Conversation answer failed (%s). Using offline guide.", type(exc).__name__)

    return offline_answer(message)
