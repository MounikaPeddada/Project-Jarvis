"""
focus.py - what "it" means.

Jarvis remembers the file, folder or zip you are currently talking about, so that
"unzip it", "what's in it?" or "delete that" work. This is plain Python on purpose: a 3B model
cannot be trusted to work out what "it" refers to, but the code knows exactly what just happened.

How the focus is chosen at the end of every command:
  1. If exactly ONE file change happened (zip created, file renamed ...), the focus is its result.
  2. If many happened (organize, undo of a batch), the focus is the folder you named first.
  3. If nothing changed (list, read, open, find ...), the focus is the first path you named.
  4. If something was deleted, the focus is cleared.
The focus expires after 30 minutes, and is ignored if the file no longer exists.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import List, Optional, Tuple

from tools.fs import action_log

STALE_SECONDS = 30 * 60

_PRONOUN_ONLY = re.compile(
    r"^(?:it|that|this|them|those|these|one|that one|this one|the same|the same one"
    r"|(?:that|this|the)\s+(?:file|folder|zip|archive|document|one))$",
    re.IGNORECASE,
)


def is_pronoun_only(text: str) -> bool:
    """True for 'it', 'that', 'this file' ... (a name search for these would be meaningless)."""
    cleaned = re.sub(r"[^A-Za-z' ]+", " ", text or "").strip()
    return bool(cleaned and _PRONOUN_ONLY.match(re.sub(r"\s+", " ", cleaned)))


def kind_of(path: Path) -> str:
    if path.is_dir():
        return "folder"
    return "archive" if path.suffix.lower() == ".zip" else "file"


class Focus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._noted: List[Path] = []
        self._events: List[Tuple[str, Optional[str], Optional[str]]] = []
        self.path: Optional[Path] = None
        self.set_at = 0.0

    def begin_command(self) -> None:
        with self._lock:
            self._noted, self._events = [], []

    def note(self, path) -> None:
        """A tool resolved this path while handling the current command."""
        with self._lock:
            if len(self._noted) < 20:
                self._noted.append(Path(path))

    def on_action(self, op: str, src: Optional[str], dst: Optional[str]) -> None:
        """Called by action_log for every file change (including undo)."""
        with self._lock:
            if len(self._events) < 5000:
                self._events.append((op, src, dst))

    def _first_noted(self) -> Optional[Path]:
        for p in self._noted:
            if p.exists():
                return p
        return None

    def end_command(self) -> None:
        with self._lock:
            events = [e for e in self._events if e[0] != "mkdir"]
            new_path: Optional[Path] = None
            if len(events) == 1:
                op, src, dst = events[0]
                if op == "delete":
                    self.path = None
                    return
                new_path = Path(dst) if dst else None
            elif len(events) > 1:
                last_dst = next((e[2] for e in reversed(events) if e[2]), None)
                new_path = self._first_noted() or (Path(last_dst) if last_dst else None)
            elif self._events:                       # only folders were created
                dst = self._events[-1][2]
                new_path = Path(dst) if dst else None
            else:
                new_path = self._first_noted()
            if new_path is not None:
                self.path, self.set_at = new_path, time.time()

    def current(self) -> Optional[Path]:
        with self._lock:
            if self.path is None or time.time() - self.set_at > STALE_SECONDS or not self.path.exists():
                return None
            return self.path

    def clear(self) -> None:
        with self._lock:
            self.path, self._noted, self._events = None, [], []


_FOCUS = Focus()
action_log.add_listener(_FOCUS.on_action)


def begin_command() -> None:
    _FOCUS.begin_command()


def end_command() -> None:
    _FOCUS.end_command()


def note(path) -> None:
    _FOCUS.note(path)


def current() -> Optional[Path]:
    return _FOCUS.current()


def clear() -> None:
    _FOCUS.clear()
