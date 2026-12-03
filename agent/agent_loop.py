"""The conversational agent: one language-model loop that can use tools.

The model sees the app guide, what the app cannot do, the live draft and the
browser's settings. It answers in its own words and acts only by calling tools.
Every tool validates its input, and nothing here can approve, test or deploy:
those stay behind the deterministic gates in loop.py.

If no model is reachable, run_agent_turn() returns None and loop.py falls back
to the rule-based pipeline, so the app keeps working.
"""

import asyncio
import json
import logging
import re
from decimal import Decimal, InvalidOperation

import httpx
from pydantic import ValidationError

from agent.app_guide import APP_GUIDE, NOT_AVAILABLE
from agent.config import GROQ_API_KEY, GROQ_MODEL, GROQ_URL, MIN_REPLY_TOKENS, REASONING_PARAMS
from agent.session import AgentSession, SessionState
from agent.spec import GroupSpec
from agent.store import save_session
from agent.toolkit import EFFECTS, INTENSITIES, SPEEDS, run_tool

logger = logging.getLogger(__name__)

MAX_ROUNDS = 5
LAST_ERROR: dict[str, str] = {}   # why the last model call failed, for /llm/check
MAX_UNCONFIRMED_SOL = 100
LAMPORTS_PER_SOL = 1_000_000_000

SYSTEM_PROMPT = """
You are Stokvel Buddy, the AI assistant inside the "Stokvel by Voice" app. You talk
like a normal, modern AI assistant: natural, warm, quick-witted, and genuinely
helpful. People talk to you by speech or typing, so their words can be messy or
mis-heard. Understand what they mean, even if the wording is odd.

STYLE
- Sound human. Short, spoken-style replies: usually 1 to 3 sentences, plain words,
  no markdown, no bullet lists, no emojis (they get read aloud).
- You have a sense of humour. Crack a light joke when it fits: when someone asks for
  one, when the mood is playful, or to lighten a small mistake. Keep jokes clean,
  short and kind, and never joke about someone's money worries or about mistakes
  with their money. Do not force a joke into every reply.
- Never repeat yourself word for word. Never answer with a canned "I didn't catch
  that". If you truly cannot tell what they mean, say what you think they might
  mean and ask one short question.

WHAT YOU COVER
- Anything about THIS app: what it does, every button and setting, what each step
  means, what you can see on screen, what is in their draft, why something did not
  work, and what to do next. Also stokvels in general, and the Solana, SOL and
  devnet ideas the app uses, explained simply.
- Small talk and jokes are fine. For things clearly outside the app (news,
  homework, other apps), say kindly that you are the app's helper and steer back
  with a friendly line.

HOW YOU WORK
- You do things ONLY by calling tools. Never say you did something unless a tool
  result confirmed it. If a tool returns an error, tell the person honestly.
- You know the app from the facts below and from the live state each turn. If you
  are not sure of the current state, call get_app_state.
- If the person asks for something the app cannot do, say so plainly and kindly,
  briefly say why if you know, and offer the closest thing you CAN do. Never
  pretend, and never invent features or buttons.
- Collect the stokvel details (name, members, SOL per member) with update_stokvel
  as soon as the person gives them, in any order and any wording. Changing a
  detail is always fine before approval. After you save details, do NOT ask for
  approval yourself: the app shows the summary and asks.

NEW GROUP REQUESTS
- If the person wants to abandon the current draft and start a different stokvel,
  call new_group. Understand natural phrases such as "start again", "create a new
  one", "let's make another group", or "I want to start over".
- You may call new_group while the live state is DRAFTING or
  AWAITING_APPROVAL. This clears the current draft and starts a fresh conversation.
- If the live state is APPROVED or DEPLOYED, do NOT try to bypass the lock or
  change the approved group. Explain kindly that they must press the on-screen
  New group button at the bottom of the page.
- Do not confuse questions about creating a new group with a request to explain
  how group creation works. If they ask how, explain; if they ask to start one,
  use the tool.
- Speech-to-text mishears "SOL" as "soul", "saul", "sole" or "s o l". Treat those
  as SOL when they follow an amount. If a stokvel name sounds like a mis-heard
  sentence rather than a name, confirm it before saving it.
- Amounts are SOL only. If someone gives dollars, rand or another currency, do
  not convert or guess: say that is not available yet and ask for SOL. A very
  large SOL amount must be confirmed by the person before you pass
  confirm_large_amount=true.
- Animation: the theme has an animated background. Use set_animation for anything
  about animation, motion, particles, snow, rain, stars, fire or embers, waves,
  aurora or bubbles, including making it faster, slower, stronger, softer, paused
  or off. Presets set their own default animation; the live state shows the current one.
- Colours: use set_colors for any colour request (any colour name or hex works, for
  example black background with orange text). Use set_theme for the presets.
- You can NEVER approve, run safety tests or deploy. Tell the person to say
  "yes, I approve" and to press the on-screen buttons. If the draft is complete and
  they say they approve, the app handles it; you do not.

APP FACTS
{guide}

{not_available}
""".strip()


GREETING_PROMPT = """
The person has just opened the app. Start the conversation yourself. In 2 to 3
short spoken-style sentences: say hi, say who you are (Stokvel Buddy), mention in
a few words what you can do (set up their savings group, explain the app, change
how it looks), include one light, clean joke or witty remark, and end by asking
for the first missing detail. No markdown, no emojis.
""".strip()

FALLBACK_GREETING = (
    "Hi, I'm Stokvel Buddy! I help you set up a savings group, explain how this app "
    "works, and even change how it looks. Why did the stokvel member bring a ladder "
    "to the meeting? Because they heard the pot was getting high! "
    "What would you like to call your stokvel?"
)


def _fn(name: str, description: str, properties: dict, required: list | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


TOOLS = [
    _fn("get_app_state", "Get the current stokvel draft, workflow step, what is missing, and the browser settings (theme, voice, assistant).", {}),
    _fn(
        "update_stokvel",
        "Save or change stokvel details. Pass only the fields the person gave. Works until the configuration is approved.",
        {
            "group_name": {"type": "string", "description": "The stokvel's name."},
            "max_members": {"type": "integer", "description": "Number of members, 2 to 20."},
            "contribution_sol": {"type": "number", "description": "SOL each member pays per round."},
            "confirm_large_amount": {"type": "boolean", "description": "True only if the person explicitly confirmed an amount over 100 SOL."},
        },
    ),
    _fn(
        "set_theme",
        "Switch the app to a preset theme.",
        {"theme": {"type": "string", "enum": ["light", "dark", "ocean", "sunset", "auto", "next"]}},
        ["theme"],
    ),
    _fn(
        "set_colors",
        "Set custom colours: page background, text colour and/or accent colour (buttons, borders). Any colour name or #hex.",
        {
            "background": {"type": "string"},
            "text": {"type": "string"},
            "accent": {"type": "string"},
        },
    ),
    _fn(
        "set_assistant",
        "Show or hide the animated assistant, or make it wave or smile.",
        {"action": {"type": "string", "enum": ["show", "hide", "wave", "smile"]}},
        ["action"],
    ),
    _fn(
        "set_animation",
        "Control the animated background of the app: choose an effect (embers, stars, rain, snow, aurora, waves, bubbles, or none), change its speed or intensity, or pause/resume it. Use it for any request about animation, particles, motion or effects.",
        {
            "effect": {"type": "string", "enum": ["none", "embers", "stars", "rain", "snow", "aurora", "waves", "bubbles"]},
            "speed": {"type": "string", "enum": ["slow", "normal", "fast"]},
            "intensity": {"type": "string", "enum": ["low", "medium", "high"]},
            "paused": {"type": "boolean"},
        },
    ),
    _fn(
        "set_voice",
        "Turn spoken replies or hands-free listening on or off.",
        {"voice_replies": {"type": "boolean"}, "hands_free": {"type": "boolean"}},
    ),
    _fn("new_group", "Start a completely fresh stokvel when the person wants to abandon the current draft. Use in DRAFTING or AWAITING_APPROVAL. In APPROVED or DEPLOYED state, explain that they must press the on-screen New group button; the tool will reject the request.", {}),
    _fn("list_capabilities", "List exactly what the app can and cannot do. Use it when asked for something you are unsure the app supports.", {}),
]


# ---------------------------------------------------------------- state ----

def clean_client_state(raw) -> dict:
    """Keep only known, well-typed browser settings."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    theme = raw.get("theme")
    if isinstance(theme, str) and re.fullmatch(r"[a-z]{1,20}", theme):
        out["theme"] = theme
    anim = raw.get("animation")
    if isinstance(anim, dict):
        clean_anim = {}
        for key, allowed in (("effect", EFFECTS), ("speed", SPEEDS), ("intensity", INTENSITIES)):
            if anim.get(key) in allowed:
                clean_anim[key] = anim[key]
        if isinstance(anim.get("paused"), bool):
            clean_anim["paused"] = anim["paused"]
        out["animation"] = clean_anim
    for key in ("voice_replies", "hands_free", "assistant_visible"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    return out


def _sol_text(lamports: int) -> str:
    """Plain decimal SOL text, never scientific notation (0.0000001, 1000000)."""
    text = format(Decimal(lamports) / LAMPORTS_PER_SOL, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _missing(spec: GroupSpec) -> list[str]:
    missing = []
    if not spec.group_name:
        missing.append("stokvel name")
    if spec.max_members is None:
        missing.append("number of members")
    if spec.contribution_lamports is None:
        missing.append("contribution per member in SOL")
    return missing


def _next_step(session: AgentSession) -> str:
    if session.state == SessionState.DEPLOYED:
        return "Deployed. Share the links and QR code with members."
    if session.state == SessionState.APPROVED:
        return (
            "Press the Deploy to devnet button."
            if session.tests_passed
            else "Press the Run safety tests button."
        )
    if session.state == SessionState.AWAITING_APPROVAL:
        return "The summary was shown. The person must say yes to approve or no to change."
    missing = _missing(session.spec)
    return f"Still needed: {', '.join(missing)}." if missing else "Details complete; the app will show the summary."


def app_state(session: AgentSession, client_state: dict) -> dict:
    spec = session.spec
    return {
        "workflow_state": session.state.value,
        "locked": session.state in (SessionState.APPROVED, SessionState.DEPLOYED),
        "draft": {
            "group_name": spec.group_name,
            "max_members": spec.max_members,
            "contribution_sol": (
                _sol_text(spec.contribution_lamports)
                if spec.contribution_lamports is not None else None
            ),
        },
        "still_missing": _missing(spec),
        "next_step": _next_step(session),
        "tests_passed": session.tests_passed,
        "browser_settings": client_state or "unknown",
    }


# ---------------------------------------------------------------- tools ----

class _Turn:
    """What the tools did during one agent turn."""

    def __init__(self, session: AgentSession, client_state: dict):
        self.session = session
        self.client_state = client_state
        self.ui_actions: list[dict] = []
        self.updated_details = False
        self.did_something = False          # any tool succeeded: never fall back after this
        self.confirmations: list[str] = []  # what the tools said, for a reply if the model goes quiet


def _tool_update_stokvel(turn: _Turn, args: dict) -> dict:
    session = turn.session
    if session.state in (SessionState.APPROVED, SessionState.DEPLOYED):
        return {"ok": False, "error": "locked",
                "message": "The configuration is approved and locked. Details cannot change; a new group is needed."}

    updates: dict = {}

    name = args.get("group_name")
    if name is not None:
        name = re.sub(r"[\x00-\x1f]", "", str(name)).strip().strip("\"'")
        if not name or len(name) > 40:
            return {"ok": False, "error": "invalid_name", "message": "The name must be 1 to 40 characters."}
        updates["group_name"] = name

    members = args.get("max_members")
    if members is not None:
        if isinstance(members, bool) or not isinstance(members, int) or not 2 <= members <= 20:
            return {"ok": False, "error": "invalid_members", "message": "A stokvel here needs 2 to 20 members."}
        updates["max_members"] = members

    sol = args.get("contribution_sol")
    if sol is not None:
        try:
            amount = Decimal(str(sol))
        except InvalidOperation:
            return {"ok": False, "error": "invalid_amount", "message": "That amount is not a number."}
        if isinstance(sol, bool) or not amount.is_finite() or amount <= 0:
            return {"ok": False, "error": "invalid_amount", "message": "The amount must be greater than zero."}
        if amount > MAX_UNCONFIRMED_SOL and args.get("confirm_large_amount") is not True:
            return {"ok": False, "error": "needs_confirmation",
                    "message": f"{amount:,} SOL per member is very large. Ask the person to confirm it is SOL, not rand or dollars."}
        lamports = amount * LAMPORTS_PER_SOL
        if lamports != lamports.to_integral_value():
            return {"ok": False, "error": "invalid_amount", "message": "SOL amounts can have at most 9 decimal places."}
        updates["contribution_lamports"] = int(lamports)
        # A rand figure from an earlier turn no longer applies.
        updates["contribution_zar_cents"] = None

    if not updates:
        return {"ok": False, "error": "nothing_to_update", "message": "No details were given."}

    try:
        new_spec = GroupSpec.model_validate({**session.spec.model_dump(), **updates})
    except (ValidationError, ValueError) as exc:
        return {"ok": False, "error": "invalid", "message": str(exc)[:200]}

    session.spec = new_spec
    if session.state == SessionState.AWAITING_APPROVAL:
        # Changing details voids the earlier summary: it must be shown again.
        session.state = SessionState.DRAFTING
        session.explicit_approval = False
    save_session(session)
    turn.updated_details = True
    turn.did_something = True
    turn.confirmations.append("Got it, I've saved that.")
    return {"ok": True, **app_state(session, turn.client_state)}


def execute_tool(turn: _Turn, name: str, args) -> dict:
    if not isinstance(args, dict):
        args = {}

    if name == "get_app_state":
        return {"ok": True, **app_state(turn.session, turn.client_state)}
    if name == "update_stokvel":
        return _tool_update_stokvel(turn, args)
    if name == "list_capabilities":
        return {"ok": True, "guide": APP_GUIDE, "not_available": NOT_AVAILABLE}
    if name == "new_group":
        if turn.session.state in (SessionState.APPROVED, SessionState.DEPLOYED):
            return {"ok": False, "error": "locked",
                    "message": "This group is approved. Press New group at the bottom of the page to start another."}
        turn.ui_actions.append({"type": "new_group"})
        turn.did_something = True
        turn.confirmations.append("Starting a fresh group.")
        return {"ok": True, "message": "Starting a fresh group."}
    if name in ("set_theme", "set_colors", "set_assistant", "set_voice", "set_animation"):
        outcome = run_tool(name, args)
        if outcome is None:
            return {"ok": False, "error": "invalid_arguments",
                    "message": "That value is not allowed. Use the options in the tool description."}
        turn.ui_actions.append(outcome[0])
        turn.did_something = True
        turn.confirmations.append(outcome[1])
        return {"ok": True, "message": outcome[1]}
    return {"ok": False, "error": "unknown_tool",
            "message": "No such tool. Tell the person this is not something the app can do."}


# ---------------------------------------------------------------- model ----

async def _chat(messages: list[dict], attempts: int = 3) -> dict | None:
    """One call to the model, retried on rate limits and brief outages.

    Returns the assistant message, or None if every attempt failed.
    """
    payload = {
        "model": GROQ_MODEL,
        "temperature": 0.6,
        "max_tokens": MIN_REPLY_TOKENS,
        **REASONING_PARAMS,
        "messages": messages,
        "tools": TOOLS,
        "tool_choice": "auto",
    }
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    for attempt in range(attempts):
        wait = 0.6
        try:
            async with httpx.AsyncClient(timeout=25) as client:
                response = await client.post(GROQ_URL, headers=headers, json=payload)
            if response.status_code == 429:
                try:
                    wait = min(float(response.headers.get("retry-after", "2")), 4.0)
                except ValueError:
                    wait = 2.0
                raise httpx.HTTPStatusError("rate limited", request=response.request, response=response)
            if response.status_code >= 500 or (
                response.status_code == 400 and "tool_use_failed" in response.text
            ):
                raise httpx.HTTPStatusError("retryable", request=response.request, response=response)
            response.raise_for_status()
            LAST_ERROR.clear()
            return response.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            body = getattr(getattr(exc, "response", None), "text", "")[:300]
            logger.warning("Agent model call %d/%d failed (%s) %s", attempt + 1, attempts, type(exc).__name__, body)
            LAST_ERROR["message"] = f"{type(exc).__name__} {body}".strip()
            retryable = isinstance(exc, (httpx.TimeoutException, httpx.TransportError)) or (
                isinstance(exc, httpx.HTTPStatusError)
            )
            if attempt + 1 < attempts and retryable:
                await asyncio.sleep(wait)
                continue
            return None
    return None


def llm_available() -> bool:
    return bool(GROQ_API_KEY)


async def run_agent_turn(
    message: str,
    session: AgentSession,
    history: list[dict[str, str]] | None,
    client_state: dict | None = None,
) -> dict | None:
    """Run the tool-using agent for one user message.

    Returns {"reply", "ui_actions", "updated_details"} or None if the model could
    not be used (the caller then falls back to the rule-based pipeline).
    """
    if not llm_available():
        return None

    turn = _Turn(session, clean_client_state(client_state))
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(guide=APP_GUIDE, not_available=NOT_AVAILABLE)},
        {"role": "system", "content": "LIVE STATE (may change after tool calls): "
                                      + json.dumps(app_state(session, turn.client_state))},
    ]
    for item in (history or [])[-12:]:
        if item.get("role") in {"user", "assistant"} and item.get("content"):
            messages.append({"role": item["role"], "content": item["content"]})
    messages.append({"role": "user", "content": message})

    def finish(text: str) -> dict:
        return {
            "reply": text[:1200],
            "ui_actions": turn.ui_actions,
            "updated_details": turn.updated_details,
        }

    def after_tools() -> dict | None:
        """The model went quiet after the tools had already worked: say what happened.

        Never return None here, or the rule-based fallback would run on a message
        the tools already handled and wrongly say it did not catch anything.
        """
        if not turn.did_something:
            return None
        return finish(" ".join(dict.fromkeys(turn.confirmations)))

    for _ in range(MAX_ROUNDS):
        reply = await _chat(messages)
        if reply is None:
            return after_tools()

        calls = reply.get("tool_calls") or []
        if not calls:
            text = (reply.get("content") or "").strip()
            if text:
                return finish(text)
            return after_tools()

        messages.append({
            "role": "assistant",
            "content": reply.get("content") or "",
            "tool_calls": calls,
        })
        for call in calls[:5]:
            fn = call.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                args = {}
            result = execute_tool(turn, str(fn.get("name")), args)
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id", ""),
                "content": json.dumps(result),
            })

    return after_tools()  # too many tool rounds: report what was done, or fall back


async def greet(session: AgentSession, client_state: dict | None = None) -> str:
    """The assistant opens the conversation. Uses the model when available."""
    if llm_available():
        turn = _Turn(session, clean_client_state(client_state))
        reply = await _chat([
            {"role": "system", "content": SYSTEM_PROMPT.format(guide=APP_GUIDE, not_available=NOT_AVAILABLE)},
            {"role": "system", "content": "LIVE STATE: " + json.dumps(app_state(session, turn.client_state))},
            {"role": "user", "content": GREETING_PROMPT},
        ])
        text = ((reply or {}).get("content") or "").strip()
        if text and not (reply or {}).get("tool_calls"):
            return text[:600]
    return FALLBACK_GREETING
