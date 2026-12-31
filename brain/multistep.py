"""
multistep.py - several commands in one sentence, no AI involved.

    "open youtube, what's pending in my notion, play candy, tick 1st one"
        ->  1. open youtube   2. what's pending in my notion   3. play candy   4. tick 1st one

How it splits: at commas, "and", "also", "then", "and then", "after that", "next", ";" and sentence ends. A piece only
becomes a NEW step when it starts with a command word Jarvis knows. Anything else stays part of the previous step, so
"play tom and jerry" and "add milk, eggs and bread to notion" are not torn apart.

Free-text commands (play, ask, search, add, tell...) swallow what follows, so after one of those only a STRONG command word
(open, play, tick...) starts a new step. "then" / "and then" / a full stop always count as a clear break.

Context: "open youtube and search lofi" searches YouTube. (More context rules can be added in contextualize().)
Anything that asks for confirmation pauses the run: the rest waits until you answer yes or no.
"""
import re
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

STEP_CAP = 6

# a command word Jarvis acts on right away / a command word that may also be an ordinary word
STRONG = (r"(?:open|go\s+to|launch|visit|play|put\s+on|tick|mark|check\s+off|cross\s+off|complete|finish|zip|unzip|extract|"
          r"move|delete|undo|take|switch|create|make|what\s+time|what\s+day|what(?:'?s|\s+is)\s+(?:the\s+)?(?:time|date))")
WEAK = (r"(?:search|google|look\s+up|show|list|read|tell|display|what(?:'?s|\s+is|\s+are)|where(?:'?s|\s+is)|find|locate|"
        r"check|add|ask|think|talk|say|remember|explain|summari[sz]e|debug|analy[sz]e|forget|organi[sz]e)")
# commands whose argument is free text ("play candy", "ask gemini what is a mutex", "add buy milk")
FREE_TEXT = r"(?:play|put\s+on|ask|think|talk|tell|say|search|google|look\s+up|remember|add|create|make|explain|summari[sz]e)"

FILLER_START = re.compile(r"^(?:(?:please|jarvis|can\s+(?:you|u)|could\s+(?:you|u)|would\s+(?:you|u)|also|then|and|next|finally|"
                          r"afterwards|after\s+that|ok|okay|alright|so|well|um+|uh+|thanks|thank\s+you|ma'am)\b[,.!\s]*)+", re.I)
FILLER_ONLY = re.compile(r"^(?:(?:please|jarvis|ma'am|thanks|thank\s+you|ok|okay|alright|all\s+right|so|well|hey|hi|um+|uh+|"
                         r"right|now|then|and|also)\b[,.!\s]*)+$", re.I)
SEPARATOR = re.compile(
    r"(?P<hard>;|[.!?]+(?=\s+[A-Za-z])|\band\s+then\b|\bthen\b|\bafter\s+that\b|\bafterwards\b|\bnext\b|\bfinally\b)"
    r"|(?P<soft>,|\band\b|\balso\b|\bplus\b)", re.I)


def _starts(rx: str, text: str) -> bool:
    return bool(re.match(rf"^{rx}\b", text, re.I))


def split_commands(text: str) -> List[str]:
    """The separate commands in one sentence. One command (or nothing recognisable) returns [text] unchanged."""
    original = (text or "").strip()
    if not original:
        return [original]
    # cut into (separator text, kind, piece), keeping the exact words so a piece can be glued back
    pieces: List[Tuple[str, str, str]] = []
    pos, sep, kind = 0, "", "hard"
    for m in SEPARATOR.finditer(original):
        piece = original[pos:m.start()]
        if piece.strip():                                         # ", then" leaves an empty piece: its separator wins
            pieces.append((sep, kind, piece))
        pos, sep, kind = m.end(), m.group(0), "hard" if m.group("hard") else "soft"
    pieces.append((sep, kind, original[pos:]))

    steps: List[str] = []
    pending_hard = False
    for sep, kind, piece in pieces:
        clean = FILLER_START.sub("", piece.strip()).strip(" ,.;")
        if not clean or FILLER_ONLY.match(piece.strip()):
            pending_hard = pending_hard or kind == "hard"
            continue
        is_hard = kind == "hard" or pending_hard
        pending_hard = False
        if not steps:
            steps.append(clean)
            continue
        prev = steps[-1]
        if is_hard:
            new_step = _starts(STRONG, clean) or _starts(WEAK, clean)
        elif _starts(FREE_TEXT, prev):
            new_step = _starts(STRONG, clean)
        else:
            new_step = _starts(STRONG, clean) or _starts(WEAK, clean)
        if new_step:
            steps.append(clean)
        else:                                                    # not a command: it belongs to the step before
            steps[-1] = f"{prev}{sep}{piece}".strip()
    return steps if len(steps) > 1 else [original]


ACTION = r"(?:open|go\s+to|launch|visit|play|put\s+on|zip|unzip|extract)"


def looks_like_action(text: str) -> bool:
    """True when a message starts like a command ('open the pod bay doors'). If no rule handled it, the small chat model
    must not improvise a reply that pretends something was done."""
    return _starts(ACTION, FILLER_START.sub("", (text or "").strip()).strip(" ,.;"))


# ------------------------------------------------------------------ context between steps
@dataclass
class Context:
    topic: Optional[str] = None            # what the earlier steps were about (for now: "youtube")


YT_SEARCH = re.compile(r"^search\s+(?:for\s+)?(?P<q>.+)$", re.I)


def contextualize(step: str, ctx: Context) -> str:
    """Carry what an earlier step made obvious: after 'open youtube', 'search lofi' means search on YouTube."""
    low = step.lower()
    if "youtube" in low:
        ctx.topic = "youtube"
    elif ctx.topic == "youtube" and (m := YT_SEARCH.match(step)):
        return f"search youtube for {m['q']}"
    return step


def run_steps(steps: List[str], handle: Callable[[str], str], has_pending: Callable[[], bool],
              ctx: Optional[Context] = None) -> Tuple[List[str], List[str]]:
    """Run the steps in order. Returns (the reply of each step, the steps still waiting).
    Stops after a step that asks for confirmation: the rest waits for your yes or no."""
    ctx = ctx if ctx is not None else Context()
    replies: List[str] = []
    for i, step in enumerate(steps):
        try:
            reply = handle(contextualize(step, ctx))
        except Exception as e:                                    # one broken step must not hide the others
            reply = f"❌ That step failed: {e}"
        replies.append(reply)
        if has_pending():
            return replies, steps[i + 1:]
    return replies, []


def join_replies(replies: List[str]) -> str:
    return "\n".join(r for r in replies if r)
