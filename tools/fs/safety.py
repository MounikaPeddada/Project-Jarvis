"""
safety.py - decides where Jarvis may read or change files.
Every path check lives here so the rules are in ONE place (and testable).
"""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import jarvis_config as config
from jarvis_config import FOLDER_ALIASES, SYNONYMS

def _alias_for(name: str):
    """Resolves a name like 'dl' or 'shuri' to its full Path, or returns None."""
    name = name.lower()
    if name in SYNONYMS:
        name = SYNONYMS[name]
    return FOLDER_ALIASES.get(name)

IS_WINDOWS = os.name == "nt"


class PathError(ValueError):
    """The path text itself is unusable (bad characters, network path, ...)."""


class Zone(str, Enum):
    SANDBOX = "sandbox"
    USER = "user"
    OTHER = "other"
    BLOCKED = "blocked"


class Decision(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str = ""


def _r(p) -> Path:
    return Path(p).resolve(strict=False)


_SANDBOX = _r(config.SANDBOX)
_PROTECTED = [_r(p) for p in config.PROTECTED_ROOTS]
_USER = [_r(p) for p in config.USER_ROOTS]
_ROOT_LIKE = {_SANDBOX, _r(config.HOME), *_USER}
_ALIASES = {k.lower(): v for k, v in config.FOLDER_ALIASES.items()}

_INVALID_CHARS = set('<>"|?*')
_RESERVED = {"con", "prn", "aux", "nul",
             *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}

READ_OPS = {"list", "read", "info"}


# ---------------------------------------------------------------- names / paths
def validate_name(name: str) -> None:
    """Raise PathError if a single file/folder name is not allowed."""
    if name in (".", ".."):
        return
    if any(ord(c) < 32 for c in name):
        raise PathError("That path has a hidden control character in it. "
                        "Tip: write paths with forward slashes, like D:/folder/file.txt")
    if IS_WINDOWS:
        if any(c in _INVALID_CHARS for c in name) or ":" in name:
            raise PathError(f"'{name}' has characters Windows doesn't allow ( < > : \" | ? * ).")
        if name != name.rstrip(" ."):
            raise PathError("Names can't end with a space or a dot.")
        if name.split(".")[0].lower() in _RESERVED:
            raise PathError(f"'{name}' is a reserved Windows name.")


def resolve_path(raw: str) -> Path:
    """
    Turn what the user/AI typed into a clean absolute Path.
      'notes.txt'            -> inside the sandbox
      'downloads/a.pdf'      -> your Downloads folder (aliases: see jarvis_config)
      'D:/stuff/a.txt'       -> that exact path
    ".." tricks are resolved here; zone checks happen on the RESOLVED path.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise PathError("No path was given.")
    text = raw.strip().strip("\"'")
    if "\x00" in text:
        raise PathError("That path isn't valid.")
    parts = [p for p in re.split(r"[\\/]+", text) if p]

    if IS_WINDOWS and text.startswith(("\\\\", "//")):
        raise PathError("Network paths are not allowed.")
    if text == "~" or text.startswith(("~/", "~\\")):
        candidate = Path(text).expanduser()
    elif IS_WINDOWS and re.match(r"^[A-Za-z]:[\\/]", text):
        candidate = Path(text)
    elif IS_WINDOWS and re.match(r"^[A-Za-z]:", text):
        raise PathError("Please give the full path, like C:/Users/you/file.txt")
    elif not IS_WINDOWS and Path(text).is_absolute():
        candidate = Path(text)
    elif IS_WINDOWS and text.startswith(("\\", "/")):
        raise PathError("Please include the drive letter, like D:/folder/file.txt")
    # ✅ THE FIX IS HERE: We use the _alias_for function to handle both aliases and synonyms
    elif parts and _alias_for(parts[0]) is not None:
        candidate = _alias_for(parts[0]).joinpath(*parts[1:])
    else:
        candidate = config.SANDBOX.joinpath(*parts)

    names = candidate.parts[1:] if candidate.anchor else candidate.parts
    for name in names:
        validate_name(name)
    return _r(candidate)


# ---------------------------------------------------------------------- zones
def _inside(p: Path, root: Path) -> bool:
    return p == root or p.is_relative_to(root)


def is_sensitive_name(name: str) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatch(low, pat) for pat in config.SENSITIVE_PATTERNS)


def is_dangerous_ext(p: Path) -> bool:
    return p.suffix.lower() in config.BLOCKED_WRITE_EXTENSIONS


def is_root_like(p: Path) -> bool:
    """Zone roots, the home folder and drive roots can never be changed."""
    return p in _ROOT_LIKE or p.parent == p


def classify(path) -> Zone:
    p = _r(path)
    if is_sensitive_name(p.name) or any(part.lower() in config.PROTECTED_NAMES for part in p.parts):
        return Zone.BLOCKED
    if _inside(p, _SANDBOX):
        return Zone.SANDBOX
    if any(_inside(p, r) for r in _PROTECTED):
        return Zone.BLOCKED
    if any(_inside(p, r) for r in _USER):
        return Zone.USER
    return Zone.OTHER


ZONE_LABELS = {
    Zone.SANDBOX: "sandbox",
    Zone.USER: "your personal files",
    Zone.OTHER: "elsewhere on this PC (read-only)",
    Zone.BLOCKED: "protected",
}


# --------------------------------------------------------------------- policy
def check(op: str, *paths: Path) -> Verdict:
    """
    op: list | read | info | create | mkdir | write | append | move | rename | delete
    For move/rename pass (source, destination).
    """
    zones = [classify(p) for p in paths]
    if Zone.BLOCKED in zones:
        return Verdict(Decision.DENY, "That location is protected, so I won't touch it.")
    if op in READ_OPS:
        return Verdict(Decision.ALLOW)

    if Zone.OTHER in zones:
        return Verdict(Decision.DENY,
                       "I can only change files in my sandbox or your personal folders "
                       "(Desktop, Documents, Downloads, Pictures, Videos, Music, D:).")
    for p in paths:
        if is_root_like(p):
            return Verdict(Decision.DENY, "That's a top-level folder, so I won't change it.")

    if op in ("create", "write", "append") and is_dangerous_ext(paths[0]):
        return Verdict(Decision.DENY, "I don't create program or script files like .exe or .bat.")
    if op in ("move", "rename") and is_dangerous_ext(paths[-1]) and not is_dangerous_ext(paths[0]):
        return Verdict(Decision.DENY, "I won't rename a file into a program or script type.")

    if op == "delete":
        return Verdict(Decision.CONFIRM)
    if op == "write" and paths[0].exists():
        return Verdict(Decision.CONFIRM)
    if all(z == Zone.SANDBOX for z in zones):
        return Verdict(Decision.ALLOW)
    return Verdict(Decision.CONFIRM)