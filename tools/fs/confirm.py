"""
confirm.py - yes/no confirmation for risky actions.

This is plain Python on purpose: the AI model can REQUEST an action, but only your
next message ("yes") can approve it. Anything ambiguous counts as "not a yes".
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

import jarvis_config as config


@dataclass
class PendingAction:
    description: str
    execute: Callable[[], str]
    question: Optional[str] = None                    # exact wording to show (single action only)
    on_decline: Optional[Callable[[], str]] = None    # runs on "no" (e.g. offer the next match)
    created: float = field(default_factory=time.time)


_FILLERS = {"ma'am", "maam", "mam", "madam", "sir", "please", "pls", "jarvis", "dear",
            "thanks", "thank", "you", "then", "now"}
_YES = {"yes", "y", "yeah", "yep", "yup", "yea", "sure", "ok", "okay", "okk", "k", "confirm",
        "confirmed", "proceed", "ahead", "go", "affirmative", "correct", "absolutely", "definitely"}
_YES_EXTRA = {"it", "that", "this", "do", "delete", "remove", "move", "rename", "create",
              "write", "overwrite", "undo"}
_NO = {"no", "n", "nope", "nah", "cancel", "stop", "abort", "dont", "don't", "never",
       "wait", "negative"}


def interpret(text: str) -> Optional[str]:
    """Return 'yes', 'no', or None (= this message is not an answer)."""
    words = re.findall(r"[a-z']+", text.lower())
    if not words or len(words) > 6:
        return None
    if any(w in _NO for w in words):
        return "no"
    core = [w for w in words if w not in _FILLERS]
    if not core:
        return None
    if core == ["do", "it"] or core == ["go", "for", "it"]:
        return "yes"
    if all(w in _YES or w in _YES_EXTRA for w in core) and any(w in _YES for w in core):
        return "yes"
    return None


class ConfirmManager:
    def __init__(self, ttl: float = config.CONFIRM_TTL_SECONDS):
        self._ttl = ttl
        self._items: List[PendingAction] = []
        self._lock = threading.RLock()

    def _purge(self) -> None:
        now = time.time()
        self._items = [a for a in self._items if now - a.created <= self._ttl]

    def add(self, description: str, execute: Callable[[], str],
            question: Optional[str] = None,
            on_decline: Optional[Callable[[], str]] = None) -> str:
        """Queue an action and return the question to show the user."""
        with self._lock:
            self._purge()
            self._items.append(PendingAction(description, execute, question, on_decline))
            return self.prompt()

    def has_pending(self) -> bool:
        with self._lock:
            self._purge()
            return bool(self._items)

    def prompt(self) -> str:
        with self._lock:
            self._purge()
            items = list(self._items)
        if not items:
            return ""
        if len(items) == 1:
            if items[0].question:
                return f"{items[0].question} (yes / no)"
            return f"Ma'am, shall I {items[0].description}? (yes / no)"
        lines = "\n".join(f"  {i}. {a.description}" for i, a in enumerate(items, 1))
        return f"Ma'am, I need your OK for {len(items)} actions:\n{lines}\nShall I do all of them? (yes / no)"

    def clear(self) -> None:
        with self._lock:
            self._items = []

    def handle(self, text: str) -> Optional[str]:
        """
        Call this with every user message BEFORE the router/LLM when something is pending.
        Returns a reply if the message was a yes/no, or None if it was something else
        (in which case the pending actions are dropped).
        """
        with self._lock:
            self._purge()
            if not self._items:
                return None
            answer = interpret(text)
            items, self._items = self._items, []
        if answer is None:
            return None
        if answer == "no":
            follow_ups = []
            for action in items:
                if action.on_decline:
                    try:
                        follow_ups.append(action.on_decline())
                    except Exception as e:
                        follow_ups.append(f"❌ {e}")
            follow_ups = [m for m in follow_ups if m]
            return "\n".join(follow_ups) if follow_ups else "Cancelled, ma'am. Nothing was changed."
        results = []
        for action in items:
            try:
                results.append(action.execute())
            except Exception as e:  # never let one failure hide the others
                results.append(f"❌ {e}")
        return "\n".join(results)


confirm_manager = ConfirmManager()
