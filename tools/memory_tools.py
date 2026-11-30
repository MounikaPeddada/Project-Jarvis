"""
memory_tools.py - Jarvis learns from what YOU type.

Step 1 (this file): LEARNED SITE SHORTCUTS. They live in the existing `corrections` table
(bad_input = what you say, good_output = "open <address>"), so no new tables are needed.

    You:    open leetcode                    (Jarvis looks for a file, or does something you didn't want)
    You:    no, I meant leetcode.com
    Jarvis: Noted, ma'am: 'open leetcode' will now open leetcode.com. Say 'forget that' to undo.
    ...next time...
    You:    open leetcode                    ->  rewritten to  "open https://leetcode.com"  BEFORE any model runs

Ways it learns (all from your own typed words, never from web pages or AI answers):
    1. You teach it:  "when I say open leetcode, open leetcode.com"   /   "leetcode means leetcode.com"
    2. You correct it: "no, I meant leetcode.com"  right after "open leetcode"
    3. You just retry: "open leetcode.com" within 2 minutes of "open leetcode"  (the name matches the address)

Safety rules:
    * a shortcut can only ever point at an http(s) website (checked with brain.web_open), never at a command
    * an address can't itself be turned into a shortcut (nobody can silently redirect "open bank.com")
    * every lesson is announced, and "forget that" / "forget the rule for X" / "what have you learned" work
    * the rewrite is an exact lookup: no language model is involved, so it's instant and never "creative"

How to wire it into the agent loop (only ONE call per user message):

    from tools import memory_tools
    turn = memory_tools.preprocess(user_text)
    if turn.reply:                       # a memory command was handled ("what have you learned", teach, forget)
        say(turn.reply)
    else:
        reply = handle(turn.text)        # your existing pipeline, using the possibly-rewritten text
        say(turn.finish(reply))          # adds "Noted, ma'am: ..." when something was just learned

Only pass text the USER typed into preprocess(). Never pass web page text or AI answers.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.parse import urlparse

from brain import web_open

logger = logging.getLogger(__name__)

LEARN_WINDOW_S = 120          # "open X" followed by "open X.com" within this long counts as a correction
UNDO_WINDOW_S = 600           # "forget that" only undoes a lesson learned within this long

_READY = False


# ------------------------------------------------------------------ database
def _default_conn():
    """The shared Jarvis database (memory/database.py). Tables are created once."""
    global _READY
    try:
        from memory.database import DatabaseManager, init_database
    except ImportError:                                    # running with the file next to database.py
        from database import DatabaseManager, init_database
    if not _READY:
        init_database()
        _READY = True
    return DatabaseManager().get_connection()


# ------------------------------------------------------------- normalising
_POLITE = re.compile(r"^(?:(?:hey|hi|ok|okay|jarvis|please|can you|can u|could you|would you)\b[,\s]*)+", re.I)
_VERBS = re.compile(r"\b(?:go to|visit|browse to|launch|start)\b")
_FILLER = re.compile(r"\b(?:the|a|an|my|website|web site|site|page|app|application)\b")


def normalize(text: str) -> str:
    """'Jarvis, can you open the LeetCode website?'  ->  'open leetcode'"""
    t = _POLITE.sub("", (text or "").lower().strip())
    t = re.sub(r"[?!,;\"']+", " ", t)
    t = _VERBS.sub("open", t)
    t = _FILLER.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip().rstrip(".").strip()


def _with_open(trigger: str) -> str:
    return trigger if trigger.startswith("open ") else f"open {trigger}"


def _valid_trigger(trigger: str) -> bool:
    """Shortcuts look like 'open <1-4 plain words>', and are never an address themselves."""
    if not trigger.startswith("open "):
        return False
    target = trigger[5:].strip()
    words = target.split()
    if not 1 <= len(words) <= 4 or "://" in target:
        return False
    if not re.fullmatch(r"[a-z0-9 ._-]+", target):
        return False
    return not web_open.looks_like_site(target)


def _host(url: str) -> str:
    return urlparse(url).netloc or url


# ------------------------------------------------------------------- rules
def _find_rule(trigger: str, conn) -> Optional[Tuple[int, str]]:
    row = conn.execute(
        "SELECT id, good_output FROM corrections WHERE bad_input = ? AND good_output LIKE 'open http%' "
        "ORDER BY id DESC LIMIT 1", (trigger,)).fetchone()
    return (row[0], row[1]) if row else None


def learn_rule(trigger: str, url: str, conn=None) -> int:
    """Save (or update) 'trigger -> open <url>'. Returns the row id."""
    conn = conn or _default_conn()
    command = f"open {url}"
    existing = _find_rule(trigger, conn)
    if existing:
        conn.execute("UPDATE corrections SET good_output = ?, timestamp = CURRENT_TIMESTAMP WHERE id = ?",
                     (command, existing[0]))
        rule_id = existing[0]
    else:
        cur = conn.execute("INSERT INTO corrections (bad_input, good_output, confidence) VALUES (?, ?, 1.0)",
                           (trigger, command))
        rule_id = cur.lastrowid
    conn.commit()
    return rule_id


def list_rules(conn=None) -> List[Tuple[int, str, str]]:
    conn = conn or _default_conn()
    rows = conn.execute("SELECT id, bad_input, good_output FROM corrections WHERE good_output LIKE 'open http%' "
                        "ORDER BY id").fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def forget_rule(rule_id: int, conn=None) -> bool:
    conn = conn or _default_conn()
    cur = conn.execute("DELETE FROM corrections WHERE id = ? AND good_output LIKE 'open http%'", (rule_id,))
    conn.commit()
    return cur.rowcount > 0


def apply_rules(text: str, conn=None) -> Optional[str]:
    """If what you said is a learned shortcut, the command to run instead ('open https://...'); else None."""
    trigger = normalize(text)
    if not _valid_trigger(trigger):
        return None
    row = _find_rule(trigger, conn or _default_conn())
    return row[1] if row else None


# ------------------------------------------------------------------- state
class _State:
    last_command: str = ""
    last_command_at: float = 0.0
    last_rule_id: Optional[int] = None
    last_rule_at: float = 0.0


_STATE = _State()


def reset_state() -> None:
    _STATE.last_command, _STATE.last_command_at = "", 0.0
    _STATE.last_rule_id, _STATE.last_rule_at = None, 0.0


@dataclass
class Turn:
    text: str                       # what to route (possibly rewritten by a learned shortcut)
    reply: Optional[str] = None     # set when a memory command was fully handled: just say this
    note: str = ""                  # say this after the action ("Noted, ma'am: ...")

    def finish(self, response: str) -> str:
        return f"{response}\n{self.note}" if self.note else response


# --------------------------------------------------------- memory commands
_LIST_RE = re.compile(r"^(?:please\s+)?(?:(?:what|which)\s+(?:have you|did you)\s+learn(?:ed)?(?:\s+so far)?|"
                      r"(?:show|list)\s+(?:me\s+)?(?:your\s+|the\s+)?(?:learned\s+)?(?:rules|shortcuts)|"
                      r"what\s+(?:rules|shortcuts)\s+do you know)\s*[?.!]*$", re.I)
_FORGET_THAT_RE = re.compile(r"^(?:please\s+)?(?:forget|undo)\s+that\s*[.!]*$", re.I)
_FORGET_RULE_RE = re.compile(r"^(?:please\s+)?forget\s+(?:the\s+)?(?:rule|shortcut|lesson)\s+(?:for|about)?\s*(?P<x>.+?)\s*[.!]*$"
                             r"|^(?:please\s+)?forget\s+what\s+you\s+learned\s+(?:for|about)\s+(?P<y>.+?)\s*[.!]*$", re.I)
_TEACH_A = re.compile(r"^(?:please\s+)?(?:when|if|whenever)\s+i\s+say\s+[\"']?(?P<trig>.+?)[\"']?,?\s*"
                      r"(?:then\s+)?(?:please\s+)?(?:open|go to|visit)\s+(?P<target>.+?)\s*[.!]*$", re.I)
_TEACH_B = re.compile(r"^(?:please\s+)?(?:remember\s+(?:that\s+)?)?[\"']?(?P<name>[a-z0-9][a-z0-9 .'-]{0,38}?)[\"']?"
                      r"\s+means\s+(?:the\s+)?(?P<target>\S+)(?:\s+(?:website|site))?\s*[.!]*$", re.I)


def _teach(trigger_raw: str, target_raw: str, conn, now: float) -> str:
    trigger = _with_open(normalize(trigger_raw))
    if not _valid_trigger(trigger):
        return ("❌ I can't make a shortcut out of that, ma'am. A shortcut is a short name "
                "(not an address) like 'open leetcode'.")
    url, err = web_open.resolve(target_raw)
    if err:
        return f"❌ {err}"
    if not url:
        return f"❌ I couldn't tell which website '{target_raw}' is, ma'am. Give me an address like leetcode.com."
    rule_id = learn_rule(trigger, url, conn)
    _STATE.last_rule_id, _STATE.last_rule_at = rule_id, now
    return f"Noted, ma'am: '{trigger}' will now open {_host(url)}. Say 'forget that' to undo."


def _handle_memory_command(raw: str, conn, now: float) -> Optional[str]:
    if _LIST_RE.match(raw):
        rules = list_rules(conn)
        if not rules:
            return "I haven't learned any shortcuts yet, ma'am."
        lines = [f"• '{trig}' opens {_host(cmd[5:])}" for _, trig, cmd in rules]
        return "Here's what I've learned, ma'am:\n" + "\n".join(lines)

    if _FORGET_THAT_RE.match(raw):
        if _STATE.last_rule_id is None or now - _STATE.last_rule_at > UNDO_WINDOW_S:
            return None                                     # not about a shortcut: leave it to other handlers
        done = forget_rule(_STATE.last_rule_id, conn)
        _STATE.last_rule_id = None
        return "Forgotten, ma'am." if done else "That one was already gone, ma'am."

    if m := _FORGET_RULE_RE.match(raw):
        trigger = _with_open(normalize(m.group("x") or m.group("y")))
        found = _find_rule(trigger, conn)
        if not found:
            return f"I hadn't learned anything about '{trigger}', ma'am."
        forget_rule(found[0], conn)
        return f"Forgotten, ma'am: '{trigger}' is no longer a shortcut."

    if m := _TEACH_A.match(raw):
        return _teach(m.group("trig"), m.group("target"), conn, now)

    if m := _TEACH_B.match(raw):                            # "leetcode means leetcode.com": only for real addresses
        if web_open.looks_like_site(m.group("target")):
            return _teach(m.group("name"), m.group("target"), conn, now)
    return None


# ------------------------------------------------------- learning by example
_CORRECTION_RE = re.compile(r"^(?:no|nope|nah|wrong|not that|that'?s wrong|actually)\b[\s,.:;!-]*"
                            r"(?:i\s+(?:meant|mean|wanted)\s+)?(?:(?:open|go to|visit)\s+)?(?P<target>.+?)\s*[.!?]*$", re.I)
_RETRY_RE = re.compile(r"^(?:please\s+)?(?:open|go to|visit)\s+(?P<target>\S+)\s*[.!?]*$", re.I)


def _compact(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _maybe_learn(raw: str, conn, now: float) -> Tuple[str, str]:
    """Learn from a correction right after an 'open X' command.
    Returns (note, command): a 'Noted' sentence ('' if nothing was learned) and, after an explicit
    'no, I meant leetcode.com', the command to run NOW ('open https://leetcode.com'), so the site opens this time."""
    prev = _STATE.last_command
    if not prev or now - _STATE.last_command_at > LEARN_WINDOW_S:
        return "", ""
    trigger = normalize(prev)
    if not _valid_trigger(trigger):
        return "", ""
    target = None
    explicit = False
    if m := _CORRECTION_RE.match(raw):
        target, explicit = m.group("target"), True
    elif m := _RETRY_RE.match(raw):
        target = m.group("target")
    if not target or not web_open.looks_like_site(target):  # only real addresses teach anything
        return "", ""
    url, err = web_open.resolve(target)
    if err or not url:
        return "", ""
    run_now = f"open {url}" if explicit else ""
    if not explicit:                                        # a plain retry must name the same thing: leetcode -> leetcode.com
        host = (urlparse(url).hostname or "").removeprefix("www.")
        if _compact(trigger[5:]) != _compact(host.split(".")[0]):
            return "", ""
    existing = _find_rule(trigger, conn)
    if existing and existing[1] == f"open {url}":
        return "", run_now                                  # already knew that
    rule_id = learn_rule(trigger, url, conn)
    _STATE.last_rule_id, _STATE.last_rule_at = rule_id, now
    return f"Noted, ma'am: '{trigger}' will now open {_host(url)}. Say 'forget that' to undo.", run_now


def is_correction(text: str, now: Optional[float] = None) -> bool:
    """True for 'no, I meant leetcode.com' typed right after an 'open X' command.
    The agent uses it to cancel a pending 'Is this the one?' question BEFORE the question swallows the 'no'."""
    now = time.time() if now is None else now
    prev = _STATE.last_command
    if not prev or now - _STATE.last_command_at > LEARN_WINDOW_S or not _valid_trigger(normalize(prev)):
        return False
    m = _CORRECTION_RE.match((text or "").strip())
    return bool(m) and web_open.looks_like_site(m.group("target"))


# ------------------------------------------------------------- entry point
def preprocess(text: str, conn=None, now: Optional[float] = None) -> Turn:
    """Call once per message the USER typed. See the module docstring for how to use the result."""
    now = time.time() if now is None else now
    raw = (text or "").strip()
    if not raw:
        return Turn(text=raw)
    try:
        conn = conn or _default_conn()
        reply = _handle_memory_command(raw, conn, now)
        if reply is not None:
            return Turn(text=raw, reply=reply)
        note, run_now = _maybe_learn(raw, conn, now)
        rewritten = apply_rules(raw, conn)
        turn = Turn(text=run_now or rewritten or raw, note=note)
    except Exception as e:                                  # memory must never break the agent
        logger.warning("memory_tools: %s", e)
        turn = Turn(text=raw)
    _STATE.last_command, _STATE.last_command_at = raw, now
    return turn