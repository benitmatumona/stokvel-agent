import re
from uuid import uuid4

from pydantic import ValidationError

from agent.intent import IntentType
from agent.intent_classifier import classify_intent
from agent.llm import extract_group_spec
from agent.session import AgentSession, ConversationMessage, SessionState
from agent.store import get_session, save_session
from agent.summary_check import deterministic_check, llm_check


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

    # Requests for instructions about using the application.
    if (
        "how do i use" in normalized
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
        normalized,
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
}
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

    # Approved configurations are locked.
    if session.state in (SessionState.APPROVED, SessionState.DEPLOYED):
        return {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": (
                "This configuration has already been approved "
                "and is now locked. Start a new session to create "
                "a different configuration."
            ),
            "can_deploy": False,
        }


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
                    "No blockchain transaction has been executed."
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

    conversation_reply = None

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
        conversation_reply = (
            "I can help you create your stokvel. "
            "First, provide a stokvel name. Then tell me the number "
            "of members and the contribution each member will make in SOL. "
            "You can provide these details together or one at a time. "
            "You can also ask me to show your current draft at any point. "
            "Before approval, I'll present a summary for you to review."
        )

    elif intent == IntentType.GET_DRAFT:
        conversation_reply = _draft_summary(session)

    elif intent == IntentType.CONTINUE_WORKFLOW:
        conversation_reply = _next_workflow_prompt(session)

    elif intent == IntentType.GENERAL_QUESTION:
        conversation_reply = (
            "I can help with questions about creating and configuring "
            "your stokvel. You can also ask me how to use the app or "
            "request a summary of your current draft."
        )

    elif intent == IntentType.UI_ACTION:
        conversation_reply = (
            "I understand that you want to change something in the app "
            "interface, but interface actions are not connected yet. "
            "Your stokvel draft has not been changed."
        )

    if conversation_reply is not None:
        result = {
            "session_id": session.session_id,
            "state": session.state.value,
            "group_spec": session.spec.model_dump(),
            "reply": conversation_reply,
            "missing_information": missing_information(session),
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
