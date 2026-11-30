import re
from uuid import uuid4

from pydantic import ValidationError

from agent.app_guide import offline_answer
from agent.converse import answer_question
from agent.intent import IntentType
from agent.intent_classifier import classify_intent
from agent.llm import extract_group_spec
from agent.session import AgentSession, ConversationMessage, SessionState
from agent.store import get_session, save_session
from agent.summary_check import deterministic_check, llm_check
from agent.toolkit import parse_ui_command, run_tools

# Spoken input often starts with filler: "well uh, how do you use the app".
_FILLER = re.compile(
    r"^(?:(?:well|um|uh|umm|erm|so|okay|ok|wait|hold on|hmm|and|but|actually|hey|hi)\s+)+"
)
_HELP = re.compile(
    r"\b(?:how (?:do|does|can|should|would|will) (?:i|we|you|one|this|the app|it)\b.*"
    r"\b(?:use|work|works|navigate|start|begin|operate|get started)\b"
    r"|use (?:the|this) (?:app|application)\b"
    r"|navigate\b"
    r"|understand (?:the|this) (?:app|application)\b"
    r"|teach me|tutorial|walk me through|show me around|guide me"
    r"|what can you do|what do i do|what should i do|get started|instructions"
    r"|i(?:'m| am) (?:lost|confused)|i don't understand)"
)
_FOREIGN_CURRENCY = re.compile(
    r"\$\s*\d|\b\d[\d,]*(?:\.\d+)?\s*(?:usd|us|u s|dollars?|bucks|euros?|eur|pounds?|gbp)\b"
    r"|\b(?:usd|dollars?|euros?)\b",
    re.IGNORECASE,
)


def fallback_intent(message: str):
    """Recognize common conversational intents without an LLM."""
    from agent.intent import IntentType

    normalized = normalize_reply(message)

    # Greetings should not be interpreted as stokvel names.
    if re.fullmatch(
        r"(?:hello|hi|hey|good morning|good afternoon|good evening)"
        r"(?: there)?",
        normalized,
    ):
        return IntentType.GREETING

    stripped = _FILLER.sub("", normalized)
    is_question = bool(re.match(r"(?:how|what|where|why|which)\b", stripped))
    ui_calls = parse_ui_command(message)

    # Interface commands: "switch to dark theme", "hide the assistant".
    # A question about them ("how do I change the theme?") is help instead.
    if ui_calls and not is_question:
        return IntentType.UI_ACTION

    # Requests for instructions about using the application.
    if (
        ui_calls
        or _HELP.search(stripped)
        or "how do i use" in normalized
        or "how does this app" in normalized
        or "how does this application" in normalized
        or normalized in {"help", "help me", "can you help me"}
        or normalized.startswith("can you show me how to use")
    ):
        return IntentType.APP_HELP

    # Questions about the current stokvel draft.
    if (
        "what have i entered" in normalized
        or "show me my stokvel details" in normalized
        or "current draft" in normalized
        or "show my draft" in normalized
    ):
        return IntentType.GET_DRAFT

    # Resume an interrupted workflow.
    if normalized in {
        "continue",
        "lets continue",
        "let's continue",
        "let us continue",
        "resume",
        "lets resume",
        "let's resume",
        "let us resume",
    }:
        return IntentType.CONTINUE_WORKFLOW

    # Basic general-question detection.
    if re.match(
        r"^(what|why|when|where|who|how|is|are|can|could|would|do|does)\b",
        stripped,
    ):
        return IntentType.GENERAL_QUESTION

    # The existing extractor and validators handle actual updates.
    return IntentType.UPDATE_STOKVEL


def missing_information(session: AgentSession) -> list[str]:
    missing = []

    if session.spec.group_name is None:
        missing.append("stokvel name")

    if session.spec.max_members is None:
        missing.append("number of members")

    if session.spec.contribution_lamports is None:
        missing.append("contribution per member in SOL")

    return missing


# Speech-to-text returns "Yes." or "Yes, go ahead." so replies are normalised
# before matching. Matching is still exact against a small set: "yes but make
# it 12 members" must NOT approve.
APPROVE_PHRASES = {
    "yes", "yes approve", "approve", "i approve", "approved", "yes i approve",
    "yes please", "yes go ahead", "go ahead", "yeah", "yep",
    "looks good", "yes looks good", "that looks good", "sounds good",
    "i prove", "yes i prove", "i approved", "yes approved", "approve it",
}
MAX_UNCONFIRMED_LAMPORTS = 100 * 1_000_000_000  # 100 SOL
REJECT_PHRASES = {"no", "no cancel", "cancel", "reject", "nope", "no thanks"}


def normalize_reply(message: str) -> str:
    cleaned = re.sub(r"[^a-z0-9' ]+", " ", message.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def format_lamports(lamports: int) -> str:
    sol = lamports / 1_000_000_000
    return f"{sol:g} SOL"


def _draft_summary(session: AgentSession) -> str:
    """Describe the information currently stored in the stokvel draft."""
    details = []

    if session.spec.group_name:
        details.append(f"Name: {session.spec.group_name}")

    if session.spec.max_members is not None:
        details.append(f"Members: {session.spec.max_members}")

    if session.spec.contribution_lamports is not None:
        details.append(
            "Contribution per member: "
            f"{format_lamports(session.spec.contribution_lamports)}"
        )

    if not details:
        return (
            "You haven't entered any stokvel details yet. "
            "We can start by choosing a name for your stokvel."
        )

    missing = missing_information(session)
    summary = "Here's what you've entered so far: " + "; ".join(details) + "."

    if missing:
        summary += " Still needed: " + ", ".join(missing) + "."
    elif session.state == SessionState.AWAITING_APPROVAL:
        summary += " Your configuration is awaiting your approval."

    return summary


def _next_workflow_prompt(session: AgentSession) -> str:
    """Ask for the next missing detail without modifying the draft."""
    if _stage_hint(session):
        return _stage_hint(session)
    missing = missing_information(session)

    if not missing:
        if session.state == SessionState.AWAITING_APPROVAL:
            return (
                f"{session.spec.summary()} "
                "Would you like to review or approve this configuration?"
            )

        return "Your stokvel details are complete."

    if "stokvel name" in missing:
        return "What would you like to name your stokvel?"

    if len(missing) == 2:
        return (
            "How many members will there be, and how much "
            "will each member pay, in SOL?"
        )

    if "number of members" in missing:
        return "How many members will there be?"

    return "What contribution will each member make, in SOL?"


def _stage_hint(session: AgentSession) -> str:
    """What to do next once the configuration is approved (buttons, not chat)."""
    if session.state == SessionState.DEPLOYED:
        return "Your stokvel is live. Share the links and QR code on the page with your members."
    if session.state == SessionState.APPROVED:
        if session.tests_passed:
            return "Next step: press the Deploy to devnet button."
        return "Next step: press the Run safety tests button."
    return ""


def _nudge(session: AgentSession) -> str:
    """A gentle pointer back to the workflow, appended after side conversation."""
    hint = _stage_hint(session)
    if hint:
        return " " + hint
    if session.state == SessionState.AWAITING_APPROVAL:
        return " Whenever you're ready, say yes to approve, or no to change something."
    if missing_information(session):
        return " When you're ready: " + _next_workflow_prompt(session)
    return ""


def _currency_note(message: str, session: AgentSession) -> str | None:
    """Explain why dollars/rand are not accepted yet, instead of ignoring them."""
    if session.spec.contribution_lamports is not None:
        return None
    if _FOREIGN_CURRENCY.search(message) or session.spec.contribution_zar_cents:
        return (
            "I can only set the contribution in SOL for now. Converting from "
            "dollars or rand is not connected yet. "
        )
    return None


def _record_exchange(
    session: AgentSession,
    user_message: str,
    result: dict,
) -> dict:
    """Persist both sides of a completed conversation turn."""
    reply = result.get("reply")

    if isinstance(reply, str) and reply.strip():
        session.conversation_history.extend([
            ConversationMessage(
                role="user",
                content=(user_message or "(empty message)")[:4000],
            ),
            ConversationMessage(
                role="assistant",
                content=reply[:4000],
            ),
        ])

        # Keep recent context bounded.
        session.conversation_history = session.conversation_history[-30:]

        save_session(session)

    return result



async def _process_message(
    message: str,
    session_id: str | None = None,
) -> dict:
    # Find an existing conversation or create a new one.
    if session_id:
        session = get_session(session_id)

        if session is None:
            return {
                "error": "Session not found. Start a new conversation.",
            }
    else:
        session = AgentSession(session_id=str(uuid4()))
        save_session(session)

    # Handle explicit approval separately from ordinary extraction.
    normalized = normalize_reply(message)

    if session.state == SessionState.AWAITING_APPROVAL:
        if normalized in APPROVE_PHRASES:
            session.state = SessionState.APPROVED
            session.explicit_approval = True
            save_session(session)

            return {
                "session_id": session.session_id,
                "state": session.state.value,
                "reply": (
                    "Configuration approved. "
                    "No blockchain transaction has been executed. "
                    "Next step: press the Run safety tests button."
                ),
                "can_deploy": False,
            }

        if normalized in REJECT_PHRASES:
            session.state = SessionState.DRAFTING
            session.explicit_approval = False
            save_session(session)

            return {
                "session_id": session.session_id,
                "state": session.state.value,
                "reply": "Approval declined. We can revise your configuration.",
                "can_deploy": False,
            }

    # Classify the message before attempting stokvel extraction.
    history = [
        item.model_dump()
        for item in session.conversation_history
    ]

    try:
        intent_result = await classify_intent(
            message,
            session.spec,
            history,
        )
    except Exception:
        intent_result = None

    if (
        intent_result is None
        or intent_result.confidence < 0.65
        or intent_result.intent == IntentType.UNKNOWN
    ):
        intent = fallback_intent(message)
    else:
        intent = intent_result.intent

    # Approved configurations are locked: details cannot change, but the
    # assistant still answers questions and guides the next step.
    if (
        session.state in (SessionState.APPROVED, SessionState.DEPLOYED)
        and intent in (IntentType.UPDATE_STOKVEL, IntentType.UNKNOWN)
    ):
        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": (
                "This configuration is approved and locked, so its details "
                "can't change. Start a new group to make a different one. "
                + _stage_hint(session)
            ).strip(),
            "ui_actions": [],
            "can_deploy": False,
        }

    conversation_reply = None
    ui_actions: list[dict] = []
    history_for_llm = history

    if intent == IntentType.GREETING:
        conversation_reply = (
            "Hello! I'm your stokvel assistant. "
            "I can help you create a stokvel, explain how the app works, "
            "and keep track of the details you've entered."
        )

        # Preserve the current workflow and remind the user
        # of the next required detail when the draft is incomplete.
        missing = missing_information(session)
        if missing:
            conversation_reply += " " + _next_workflow_prompt(session)

    elif intent == IntentType.APP_HELP:
        answer = await answer_question(message, session, history_for_llm)
        conversation_reply = (
            answer
            or offline_answer(message)
            or (
                "I'm here to help. Tell me your stokvel's name, how many members "
                "it has, and how much each member pays in SOL. You can give them "
                "together or one at a time, and ask me to show your draft any time."
            )
        ) + _nudge(session)

    elif intent == IntentType.GET_DRAFT:
        conversation_reply = _draft_summary(session)

    elif intent == IntentType.CONTINUE_WORKFLOW:
        conversation_reply = _next_workflow_prompt(session)

    elif intent == IntentType.GENERAL_QUESTION:
        answer = await answer_question(message, session, history_for_llm)
        conversation_reply = (
            answer
            or offline_answer(message)
            or (
                "I can help with questions about creating and configuring "
                "your stokvel. You can also ask me how to use the app or "
                "request a summary of your current draft."
            )
        ) + _nudge(session)

    elif intent == IntentType.UI_ACTION:
        # The model (or offline parser) only requests tools; run_tools checks
        # every request against a whitelist. None of them touch the draft.
        calls = []
        if intent_result is not None and intent_result.intent == IntentType.UI_ACTION:
            calls = intent_result.arguments.get("calls") or []
        ui_actions, confirmations = run_tools(calls)
        if not ui_actions:
            ui_actions, confirmations = run_tools(parse_ui_command(message))

        if ui_actions:
            conversation_reply = " ".join(
                [confirmations[0]] + [c.removeprefix("Done. ") for c in confirmations[1:]]
            )
        else:
            conversation_reply = (
                "I can change the theme (light, dark, ocean, sunset or auto), "
                "show or hide me, and turn voice replies or hands-free listening "
                "on or off. Which would you like?"
            )

    if conversation_reply is not None:
        result = {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": conversation_reply,
            "missing_information": missing_information(session),
            "ui_actions": ui_actions,
            "can_deploy": False,
        }
        return result

    # Extract information without replacing valid details on failure.
    try:
        updated_spec = await extract_group_spec(message, session.spec)
    except ValidationError as exc:
        errors = exc.errors()
        error_message = (
            errors[0]["msg"] if errors else "Invalid configuration."
        )
        error_message = error_message.removeprefix("Value error, ")

        session.state = SessionState.DRAFTING
        save_session(session)

        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": (
                f"That detail is invalid: {error_message}. "
                "Please provide a valid value."
            ),
            "missing_information": missing_information(session),
            "can_deploy": False,
        }

    currency_note = _currency_note(message, session)

    # A bare "1000" is far more likely rand or dollars than 1,000 SOL.
    # Never lock in a huge amount the person did not clearly say in SOL.
    new_amount = updated_spec.contribution_lamports
    if (
        new_amount is not None
        and new_amount != session.spec.contribution_lamports
        and new_amount > MAX_UNCONFIRMED_LAMPORTS
        and not re.search(r"\bsol\b", message, re.IGNORECASE)
    ):
        updated_spec = updated_spec.model_copy(update={"contribution_lamports": None})
        session.spec = updated_spec
        save_session(session)
        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": (
                f"{new_amount / 1_000_000_000:,.0f} is a very large amount of SOL "
                "per member. Amounts here are in SOL, not rand or dollars. "
                "If you mean SOL, say it with the unit, for example "
                "\"1000 SOL\". Otherwise tell me a smaller SOL amount, like 0.5 SOL."
            ),
            "missing_information": missing_information(session),
            "ui_actions": [],
            "can_deploy": False,
        }

    # Nothing usable was extracted: this was talk, not form data. Answer it
    # like a conversation instead of pretending we captured something.
    if updated_spec == session.spec:
        answer = (
            None if currency_note
            else await answer_question(message, session, history_for_llm)
        )
        reply = (
            currency_note
            or answer
            or offline_answer(message)
            or "Sorry, I didn't catch a detail I can use there. "
        )
        if not reply.endswith(" "):
            reply += " "
        reply = reply.rstrip() + (_nudge(session) or "")
        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": reply.strip(),
            "missing_information": missing_information(session),
            "ui_actions": [],
            "can_deploy": False,
        }

    session.spec = updated_spec

    # Check which required details are still missing.
    missing = missing_information(session)

    if missing:
        session.state = SessionState.DRAFTING
        save_session(session)

        got = []
        if session.spec.group_name:
            got.append(f"the name {session.spec.group_name}")
        if session.spec.max_members:
            got.append(f"{session.spec.max_members} members")
        if session.spec.contribution_lamports:
            got.append(f"{format_lamports(session.spec.contribution_lamports)} each")
        prefix = f"Got it: {', '.join(got)}. " if got else ""
        if currency_note:
            prefix += currency_note

        if "stokvel name" in missing:
            reply = prefix + "What would you like to name your stokvel?"
        elif len(missing) == 2:
            reply = prefix + "How many members will there be, and how much will each member pay, in SOL?"
        elif "number of members" in missing:
            reply = prefix + "How many members will there be?"
        else:
            reply = prefix + "How much will each member pay, in SOL?"

        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": reply,
            "missing_information": missing,
            "can_deploy": False,
        }

    # All required details are available.
    session.state = SessionState.AWAITING_APPROVAL
    session.explicit_approval = False
    save_session(session)

    contribution = format_lamports(
        session.spec.contribution_lamports
    )

    group_name = session.spec.group_name or "your stokvel"

    summary = session.spec.summary()
    problems = deterministic_check(session.spec, summary)
    judged = await llm_check(session.spec, summary)
    if judged:
        problems += judged
    if problems:  # never ask the user to approve a summary that misdescribes the spec
        session.state = SessionState.DRAFTING
        save_session(session)
        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": "I could not produce a reliable summary of these rules, so I will not ask for approval. Please restate the details.",
            "can_deploy": False,
        }

    return {
        "session_id": session.session_id,
        "state": session.state.value,
        "group_spec": session.spec.model_dump(),
        "summary": summary,
        "reply": (
            f"Let's review {group_name}. "
            f"It will have {session.spec.max_members} members, "
            f"each contributing {contribution}. "
            "Do you approve this configuration?"
        ),
        "can_deploy": False,
    }



async def process_message(
    message: str,
    session_id: str | None = None,
) -> dict:
    """Process a message and record the completed exchange exactly once."""
    result = await _process_message(message, session_id)

    completed_session_id = result.get("session_id")
    if not completed_session_id or not isinstance(result.get("reply"), str):
        return result

    session = get_session(completed_session_id)
    if session is None:
        return result

    return _record_exchange(session, message, result)
