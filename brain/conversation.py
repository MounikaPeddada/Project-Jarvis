"""
conversation.py - the parts of Jarvis that make it feel like it is listening.

  ChatMemory         sliding window of the last few exchanges (used for chat replies only)
  social_reply       instant, in-character answers to thanks / greetings / "how are you" (no AI call)
  resolve_reference  turns "unzip it", "what's in it?", "delete that", "open the second one" into
                     real actions, using the focus tracker (tools/fs/focus.py)

All plain Python on purpose: a 3B model is good at wording but unreliable at working out what
"it" refers to, so code does that part.
"""
from __future__ import annotations

import random
import re
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional

from tools.fs import focus
from tools.fs.confirm import confirm_manager
from tools.fs.opener import display_name
from tools.fs.safety import Zone, classify


# ------------------------------------------------------------------ chat memory
class ChatMemory:
    """Keeps the last few exchanges, trimmed so they never crowd out the 4096-token context."""

    def __init__(self, max_messages: int = 8, max_chars: int = 1400,
                 user_chars: int = 240, reply_chars: int = 320) -> None:
        self._msgs: Deque[Dict[str, str]] = deque()
        self.max_messages, self.max_chars = max_messages, max_chars
        self.user_chars, self.reply_chars = user_chars, reply_chars

    @staticmethod
    def _trim(text: str, limit: int) -> str:
        text = " ".join(text.split())
        return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

    def add(self, user: str, reply: str) -> None:
        self._msgs.append({"role": "user", "content": self._trim(user, self.user_chars)})
        self._msgs.append({"role": "assistant", "content": self._trim(reply, self.reply_chars)})
        while len(self._msgs) > self.max_messages or sum(len(m["content"]) for m in self._msgs) > self.max_chars:
            self._msgs.popleft()
            self._msgs.popleft()

    def window(self) -> List[Dict[str, str]]:
        return list(self._msgs)

    def clear(self) -> None:
        self._msgs.clear()


# ------------------------------------------------------------------ social replies
_FILLERS = {"jarvis", "ma'am", "maam", "madam", "dear", "buddy", "mate", "friend", "bro", "boss", "please"}

_COMPLIMENTS = {
    "good boy", "goodboy", "good job", "good work", "good bot", "well done", "nice", "nice one", "nice work",
    "great", "great job", "great work", "awesome", "amazing", "perfect", "brilliant", "excellent", "you rock",
    "you are the best", "youre the best", "you are great", "you are awesome", "you are amazing", "love you",
    "thanks", "thank you", "thank you so much", "thanks a lot", "thanks so much", "thx", "ty", "cheers",
    "much appreciated", "appreciate it", "good girl", "that was great", "that was perfect",
}
_GREETINGS = {
    "hi", "hii", "hiii", "hello", "hey", "heya", "yo", "hey there", "hello there", "hi there", "sup",
    "whats up", "what's up", "wassup", "good morning", "good afternoon", "good evening", "morning", "gm",
}
_HOW_ARE_YOU = {"how are you", "how are you doing", "how r u", "how do you do", "hows it going", "how's it going",
                "you okay", "are you okay", "are you ok", "how are things"}
_IDENTITY = {"who are you", "what are you", "what is your name", "whats your name", "what's your name"}
_CAPABILITIES = {"what can you do", "what do you do", "help", "what are your features", "what can i ask you",
                 "what can i ask", "commands"}
_PRESENCE = {"are you there", "you there", "are you awake", "you awake", "hello are you there"}
_GOODNIGHT = {"good night", "goodnight", "night", "gn"}

_CAPABILITY_TEXT = (
    "At your service, ma'am. I can:\n"
    "  - tell the time and date, remember facts, and keep your tasks\n"
    "  - find, open, read, zip, unzip, move, rename, delete and organize files (and undo it all)\n"
    "  - say \"ask deepseek ...\" or \"think hard about ...\" when you want a bigger brain on a question\n"
    "Anything else, just talk to me."
)

_THANKS = [
    "Always a pleasure, ma'am.",
    "Thank you, ma'am. I do try.",
    "Kind of you to say, ma'am.",
    "Much appreciated, ma'am. Shall we continue?",
    "I live to serve, ma'am. Within reason.",
]
_HOW = [
    "Fully operational, ma'am, and only slightly smug about it.",
    "Running smoothly, ma'am. Four gigabytes of VRAM and not a single complaint.",
    "Very well, thank you, ma'am. And yourself?",
]
_PRESENT = ["Always, ma'am.", "Right here, ma'am.", "Never far, ma'am."]
_NIGHT = ["Good night, ma'am. I'll keep the lights on.", "Sleep well, ma'am. Do commit your work first."]


def _normalize(text: str) -> str:
    words = re.sub(r"[^a-z' ]+", " ", text.lower()).split()
    return " ".join(w for w in words if w not in _FILLERS)


def social_reply(text: str, now: Optional[datetime] = None, rng: Optional[random.Random] = None) -> Optional[str]:
    """An in-character reply for small talk, or None if this isn't small talk."""
    norm = _normalize(text)
    if not norm or len(norm) > 40:
        return None
    rng = rng or random
    now = now or datetime.now()
    if norm in _PRESENCE:
        return rng.choice(_PRESENT)
    if norm in _COMPLIMENTS:
        return rng.choice(_THANKS)
    if norm in _GREETINGS:
        tod = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"
        return rng.choice([
            f"{tod}, ma'am. At your service.",
            f"{tod}, ma'am. What are we working on?",
            "Hello, ma'am. Systems are up and the GPU is only mildly warm.",
        ])
    if norm in _HOW_ARE_YOU:
        return rng.choice(_HOW)
    if norm in _IDENTITY:
        return ("I'm Jarvis, ma'am, your desktop assistant. I keep time, notes and tasks, "
                "and I find, open, zip and tidy your files.")
    if norm in _CAPABILITIES:
        return _CAPABILITY_TEXT
    if norm in _GOODNIGHT:
        return rng.choice(_NIGHT)
    return None


# ------------------------------------------------------------------ "it" resolver
_PREFIX = r"^\s*(?:hey\s+)?(?:jarvis[\s,]+)?(?:please\s+)?(?:(?:can|could|would)\s+you\s+)?"
_PRON = (r"(?P<pron>it|that|this|them|those|these|the\s+same(?:\s+one)?|"
         r"(?:that|this|the)\s+(?:file|folder|zip|archive|document|one))")
_END = r"(?:\s+please)?\s*[?.!]*\s*$"


def _rx(body: str) -> "re.Pattern[str]":
    return re.compile(_PREFIX + body + _END, re.IGNORECASE)


_RULES = [
    ("undo", _rx(r"(?:undo|undo\s+(?:that|it|this)|revert(?:\s+that)?|take\s+(?:that|it)\s+back)")),
    ("ordinal", _rx(r"open\s+(?:the\s+)?(?P<ord>first|second|third|fourth|fifth|sixth|last|1st|2nd|3rd|4th|5th|6th)(?:\s+one)?")),
    ("contents", _rx(r"(?:what'?s|whats|what\s+is)\s+(?:in|inside)\s+" + _PRON)),
    ("contents", _rx(r"(?:list|show(?:\s+me)?|peek\s+(?:in|inside))\s+(?:what(?:'s|\s+is)\s+(?:in|inside)\s+)?" + _PRON)),
    ("open", _rx(r"open(?:\s+up)?\s+" + _PRON)),
    ("read", _rx(r"(?:read|display|print|cat)\s+" + _PRON)),
    ("unzip", _rx(r"(?:unzip|extract|unpack|decompress)\s+" + _PRON + r"(?:\s+(?:to|into)\s+(?P<dest>.+?))?")),
    ("zip", _rx(r"(?:zip|compress)(?:\s+up)?\s+" + _PRON)),
    ("delete", _rx(r"(?:delete|remove|trash|bin|get\s+rid\s+of)\s+" + _PRON)),
    ("organize", _rx(r"(?:organi[sz]e|tidy(?:\s+up)?|sort(?:\s+out)?)\s+" + _PRON + r"(?:\s+by\s+(?P<by>type|date|both))?")),
    ("rename", _rx(r"rename\s+" + _PRON + r"\s+(?:to|as)\s+(?P<new>.+?)")),
    ("move", _rx(r"move\s+" + _PRON + r"\s+(?:to|into)\s+(?P<dest>.+?)")),
    ("info", _rx(r"(?:how\s+big\s+is|what(?:'s|\s+is)\s+the\s+size\s+of|(?:tell\s+me\s+)?(?:info|details)\s+(?:on|about|of)|when\s+was)\s+"
                 + _PRON + r"(?:\s+modified)?")),
]

_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
             "fifth": 5, "5th": 5, "sixth": 6, "6th": 6}

NO_FOCUS = ("I'm afraid I don't have anything in mind yet, ma'am. Tell me which file or folder "
            "you mean (or find it first) and I'll take it from there.")


def _plan(kind: str, m: "re.Match[str]", path: Path):
    """Return (tool_name, args) for a resolved command."""
    k = focus.kind_of(path)
    p = str(path)
    if kind == "contents":
        return (("list_archive", {"archive": p}) if k == "archive"
                else ("list_files", {"path": p}) if k == "folder" else ("read_file", {"path": p}))
    if kind == "open":
        return "open_file", {"path": p}
    if kind == "read":
        return "read_file", {"path": p}
    if kind == "unzip":
        return "unzip_file", {"archive": p, "destination": (m.groupdict().get("dest") or "").strip()}
    if kind == "zip":
        return "zip_files", {"source": p}
    if kind == "delete":
        return "delete_file", {"path": p}
    if kind == "organize":
        return "organize_folder", {"path": p, "by": m.groupdict().get("by") or "type"}
    if kind == "rename":
        return "rename_file", {"path": p, "new_name": m.group("new").strip()}
    if kind == "move":
        return "move_file", {"source": p, "destination": m.group("dest").strip()}
    return "file_info", {"path": p}


def resolve_reference(text: str, tool_functions: Dict[str, Callable]) -> Optional[str]:
    """
    Handle commands that refer to 'it' / 'that' / 'the second one'. Returns the reply, or None
    when the sentence isn't such a command (so normal routing carries on).
    """
    text = text.strip()
    for kind, rx in _RULES:
        m = rx.match(text)
        if not m:
            continue
        if kind == "undo":
            return tool_functions["undo_last"]()
        if kind == "ordinal":
            from tools.fs import finder
            if not finder._LAST_MATCHES:
                return "I don't have a list of matches yet, ma'am. Ask me to find something first."
            word = m.group("ord").lower()
            n = len(finder._LAST_MATCHES) if word == "last" else _ORDINALS[word]
            return tool_functions["open_match"](number=n)

        path = focus.current()
        if path is None:
            return NO_FOCUS
        tool, args = _plan(kind, m, path)
        if tool not in tool_functions:
            return None

        # The sandbox normally acts without asking. When the target came from "it", double-check.
        if kind in ("rename", "move") and classify(path) == Zone.SANDBOX:
            pron = " ".join(m.group("pron").split()).lower()
            verb = (f"rename it to {args['new_name']}" if kind == "rename"
                    else f"move it to {args['destination']}")
            fn = tool_functions[tool]
            return confirm_manager.add(
                f"{verb} ({display_name(path)})",
                lambda: fn(**args),
                question=f"By \"{pron}\" I take it you mean {display_name(path)}, ma'am. Shall I {verb}?",
            )
        return tool_functions[tool](**args)
    return None
