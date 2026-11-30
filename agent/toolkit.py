"""Tools the assistant may use to change the app interface.

The language model (or the offline fallback parser) only *requests* a tool.
Every request is validated here against a fixed whitelist before it is sent to
the browser as a ui_action. Nothing in this module can approve, test, deploy or
edit a stokvel: those stay behind the gates in loop.py and tools.py.

To add a tool: add an entry to TOOL_CATALOG, a branch in run_tool(), and a case
in applyUiActions() in web/app.js.
"""

import re

THEMES = ("light", "dark", "ocean", "sunset", "auto")
GESTURES = ("wave", "smile")

TOOL_CATALOG = {
    "set_theme": {
        "description": "Change the colour theme of the app.",
        "args": {"theme": "one of light, dark, ocean, sunset, auto, next"},
    },
    "set_assistant": {
        "description": "Show or hide the animated assistant, or make it wave or smile.",
        "args": {"action": "one of show, hide, wave, smile"},
    },
    "set_voice": {
        "description": "Turn spoken replies or hands-free listening on or off.",
        "args": {
            "voice_replies": "optional boolean",
            "hands_free": "optional boolean",
        },
    },
}


def catalog_for_prompt() -> str:
    lines = []
    for name, spec in TOOL_CATALOG.items():
        args = ", ".join(f"{k}: {v}" for k, v in spec["args"].items())
        lines.append(f'- {name}({args}): {spec["description"]}')
    return "\n".join(lines)


def run_tool(name: str, args: dict | None) -> tuple[dict, str] | None:
    """Validate one tool request.

    Returns (ui_action, confirmation sentence) or None if the request is not
    allowed. Unknown tools and bad arguments are rejected, never guessed.
    """
    args = args if isinstance(args, dict) else {}

    if name == "set_theme":
        theme = str(args.get("theme", "")).lower().strip()
        if theme == "next" or theme in THEMES:
            if theme == "auto":
                return (
                    {"type": "set_theme", "theme": "auto"},
                    "Done. I'm following your device's theme now.",
                )
            if theme == "next":
                return (
                    {"type": "set_theme", "theme": "next"},
                    "Done. I've switched to the next theme.",
                )
            return (
                {"type": "set_theme", "theme": theme},
                f"Done. Switched to the {theme} theme.",
            )
        return None

    if name == "set_assistant":
        action = str(args.get("action", "")).lower().strip()
        replies = {
            "show": "I'm back!",
            "hide": "Okay, I'll hide. Tick Assistant below to bring me back.",
            "wave": "Hi there!",
            "smile": "Happy to help!",
        }
        if action in replies:
            return {"type": "set_assistant", "action": action}, replies[action]
        return None

    if name == "set_voice":
        action = {"type": "set_voice"}
        said = []
        for key, label in (("voice_replies", "Voice replies"), ("hands_free", "Hands-free listening")):
            value = args.get(key)
            if isinstance(value, bool):
                action[key] = value
                said.append(f"{label} {'on' if value else 'off'}")
        if said:
            return action, "Done. " + " and ".join(said) + "."
        return None

    return None


def run_tools(calls) -> tuple[list[dict], list[str]]:
    """Run a list of {"tool": name, "args": {...}} requests, keeping valid ones."""
    actions: list[dict] = []
    confirmations: list[str] = []
    if not isinstance(calls, list):
        return actions, confirmations
    for call in calls[:5]:
        if not isinstance(call, dict):
            continue
        outcome = run_tool(call.get("tool"), call.get("args"))
        if outcome is None:
            continue
        actions.append(outcome[0])
        confirmations.append(outcome[1])
    return actions, confirmations


# ---------- offline interface-command parser (used when no LLM answers) ----------

def _words(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z\s]", " ", text.lower())).strip()


def parse_ui_command(message: str) -> list[dict]:
    """Turn a short sentence into tool requests, or [] if it is not a command.

    Mirrors parseCommand() in web/avatar.js. Long sentences are never commands,
    so "dark horse stokvel for twelve people" still reaches the stokvel form.
    """
    t = _words(message)
    if not t or len(t.split()) > 12:
        return []

    people = r"(avatar|face|character|assistant|yourself)"
    if re.search(rf"\b(hide|remove|dismiss)\b.*\b{people}\b", t):
        return [{"tool": "set_assistant", "args": {"action": "hide"}}]
    if re.search(rf"\b(show|bring back|unhide)\b.*\b{people}\b", t):
        return [{"tool": "set_assistant", "args": {"action": "show"}}]
    if re.search(r"\bwave\b|\bsay (hi|hello)\b", t):
        return [{"tool": "set_assistant", "args": {"action": "wave"}}]
    if re.search(r"\bsmile\b", t):
        return [{"tool": "set_assistant", "args": {"action": "smile"}}]

    calls: list[dict] = []

    voice = re.search(r"\b(voice|speaking|talking|sound|audio)\b", t) or "read" in t.split()
    if voice and re.search(r"\b(mute|quiet|silent|stop|off|disable|turn off|no)\b", t):
        calls.append({"tool": "set_voice", "args": {"voice_replies": False}})
    elif voice and re.search(r"\b(on|enable|unmute|start|turn on)\b", t):
        calls.append({"tool": "set_voice", "args": {"voice_replies": True}})
    if "hands free" in t or "handsfree" in t:
        calls.append({"tool": "set_voice", "args": {"hands_free": not re.search(r"\b(off|stop|disable|no)\b", t)}})
    if calls:
        return calls

    asks_theme = (
        re.search(r"\b(theme|mode|colou?rs?|appearance)\b", t)
        or re.search(r"\b(go|switch to|turn on|make it|use)\s+(dark|light|ocean|sunset)\b", t)
        or re.search(
            r"\b(make|turn|change|switch|set|paint)\b.*\b(dark|light|ocean|sunset|orange|blue|black|white|warm|sea)\b", t
        )
    )
    if not asks_theme:
        return []

    if re.search(r"\b(auto|automatic|system|default)\b", t):
        theme = "auto"
    elif re.search(r"\b(light|bright|day|white)\b", t):
        theme = "light"
    elif re.search(r"\b(dark|night|black)\b", t):
        theme = "dark"
    elif re.search(r"\b(ocean|blue|sea)\b", t):
        theme = "ocean"
    elif re.search(r"\b(sunset|warm|orange|sunrise)\b", t):
        theme = "sunset"
    elif re.search(r"\b(change|switch|next|another|different|new)\b", t):
        theme = "next"
    else:
        return []
    return [{"tool": "set_theme", "args": {"theme": theme}}]
