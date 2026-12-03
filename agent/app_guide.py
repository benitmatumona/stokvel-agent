"""What the assistant knows about the app, so it can teach people to use it.

APP_GUIDE is given to the language model as its only source of truth about the
app. offline_answer() gives a useful reply from the same facts when no language
model is reachable, so "how do I use this?" never falls through to the form.
"""

import re

APP_GUIDE = """
The app is "Stokvel by Voice". A stokvel is a South African savings group: every
member pays the same amount each round, and each round one member receives the
whole pool, in a fixed order, until everyone has been paid once.

How to use it:
1. Tell the assistant about the group by voice (Mic button) or by typing: the
   stokvel's name, how many members (2 to 20), and how much each member pays in
   SOL. These can be given together or one at a time, and corrected later.
2. The "Your group" card shows what has been captured so far.
3. When all three details are in, the assistant reads back a plain-language
   summary and asks for approval. Say "yes, I approve" to approve or "no" to
   revise. Nothing is created before explicit approval.
4. After approval a "Run safety tests" button appears. It runs automated attack
   tests on the group.
5. If the tests pass, a "Deploy to devnet" button appears. Devnet is Solana's
   test network, so no real money is used.
6. After deploying, the page shows links, a QR code and a rules fingerprint
   that members can use to verify the group.

Things the assistant can do when asked:
- Answer questions about the app and about stokvels.
- Show what has been entered so far ("what have I entered?").
- Change the theme: light, dark, ocean, sunset, or auto (follows the device).
- Change the animated background: embers (fire), stars, rain, snow, aurora, waves,
  bubbles or none, and make it faster, slower, stronger, softer, paused or off.
  Each theme starts with its own animation (dark stars, ocean waves, sunset embers).
- Show or hide the animated assistant, make it wave or smile.
- Turn voice replies or hands-free listening on or off.

Controls on the page: Mic (speak), Send (type), toggles for Voice replies,
Hands-free and Assistant, a Theme button that cycles themes, and New group to
start again.

Limits: the amount is in SOL for now (rand and dollar conversion is not
connected yet). Group size is 2 to 20. Once approved, a configuration is locked.
The assistant never deploys or approves anything by itself.
""".strip()


NOT_AVAILABLE = """
Things this app can NOT do (say so plainly, then offer the closest thing it can do):
- Accept amounts in rand, dollars or any currency other than SOL (conversion is not connected yet).
- Use USDC or other tokens, or mainnet. It works with SOL on devnet (a test network) only.
- Change group details after approval (they are locked), or use a payout order other than the fixed rotation.
- Groups smaller than 2 or larger than 20 members.
- Dates, penalties, reminders or payment schedules.
- Send, receive or hold money, or connect a wallet, inside the chat.
- Change fonts, layout, language or the avatar's look. Only colours, the theme, the background animation, and showing or hiding the assistant can change.
- Approve, run the safety tests or deploy by itself. Only the person can, by saying "yes I approve" and pressing the buttons.
- Anything outside this app (emails, web searches, other apps).
""".strip()


_TOPICS = [
    (
        r"\b(hear me|hearing me|can you hear|are you there|are you listening)\b",
        "Yes, I'm here and listening. Tap Mic and speak, or just type.",
    ),
    (
        r"\b(theme|dark|light|ocean|sunset|colou?r|appearance)\b",
        "You can change the look any time. Say or type things like \"dark theme\", "
        "\"ocean theme\" or \"change the theme\". The options are light, dark, ocean, "
        "sunset, or auto to follow your device. The Theme button at the bottom cycles "
        "through them too.",
    ),
    (
        r"\b(mic|microphone|voice|speak|speech|listen|hands free|handsfree)\b",
        "Tap Mic and speak, or just type. Voice replies makes me read my answers aloud, and "
        "Hands-free keeps listening after each answer. You can switch both off with the "
        "toggles at the bottom, or by saying \"turn off voice replies\".",
    ),
    (
        r"\b(avatar|assistant|face|character|wave|smile)\b",
        "I'm the animated assistant in the corner. Say \"hide the assistant\" to hide me, "
        "or tick Assistant at the bottom to bring me back. Tap me or say \"wave\" and I'll wave.",
    ),
    (
        r"\b(approve|approval|safety|test|tests|deploy|devnet|verify|share|qr)\b",
        "Nothing is created until you approve. After you say \"yes, I approve\", a Run safety "
        "tests button appears. If the tests pass, a Deploy to devnet button appears. Devnet is "
        "a test network, so no real money moves. After deploying you get links and a QR code "
        "to share with members.",
    ),
    (
        r"\b(stokvel|savings group|rotation|payout|pool)\b.*\b(what|mean|work|is)\b|\bwhat is a stokvel\b",
        "A stokvel is a savings group. Every member pays the same amount each round, and each "
        "round one member receives the whole pool, in a fixed order, until everyone has been "
        "paid once. Here the rules are recorded so that nobody, including the organiser, can "
        "change them or withdraw the money.",
    ),
    (
        r"\b(sol|rand|zar|dollar|usd|currency|amount|contribution|pay|price)\b",
        "For now each member's amount is entered in SOL, for example \"0.5 SOL each\". "
        "Converting from rand or dollars is not connected yet.",
    ),
    (
        r"\b(members?|people|size|how many)\b",
        "A stokvel here can have 2 to 20 members. Tell me the number any time, for example "
        "\"seven members\", and you can change it later until you approve.",
    ),
]

_OVERVIEW = (
    "Happy to help. Here's how it works. Tell me three things about your stokvel, by voice or by typing: "
    "its name, how many members (2 to 20), and how much each member pays in SOL. You can "
    "give them together or one at a time. I'll show them in the Your group card, read back "
    "a summary, and ask for your approval. After approval you can run safety tests and then "
    "deploy to devnet, a test network with no real money. You can also ask me to change the "
    "theme, hide or show me, or turn voice on or off."
)

_OVERVIEW_TRIGGERS = (
    "how do", "how does", "how can i", "how to", "use the app", "use this app",
    "use the application", "navigate", "understand the app", "understand this app",
    "teach", "tutorial", "guide me", "walk me through", "show me around",
    "what can you do", "what do i do", "what should i do", "get started",
    "help", "explain", "instructions", "confused", "lost",
)


def offline_answer(message: str) -> str | None:
    """Best-effort answer without an LLM. None means "I don't know"."""
    text = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", message.lower())).strip()
    if any(trigger in text for trigger in _OVERVIEW_TRIGGERS):
        # A specific topic ("how do I change the theme") beats the overview.
        for pattern, answer in _TOPICS:
            if re.search(pattern, text):
                return answer
        return _OVERVIEW
    for pattern, answer in _TOPICS:
        if re.search(pattern, text):
            return answer
    return None
