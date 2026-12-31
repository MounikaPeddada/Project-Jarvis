"""
ai_commands.py - understands the MANY ways of saying "use another AI", with no language model involved.

    ask gemini what a mutex is            gemini, what is a mutex                  gemini what is a mutex
    ask gemini to explain recursion       what does claude think about recursion   how would deepseek solve two sum
    get chatgpt to review my plan         check with claude about my plan          see what gemini says about rust
    explain recursion using gemini        what is a mutex, ask gemini              ask gemini and deepseek what a mutex is
    ask another ai about locks            get a second opinion on locks            think harder about locks
    go to gemini and say hi to it         tell deepseek hello

Speech recognition mishears AI names ("deep sea", "chat gee pee tee", "cloud"), so common mishearings are accepted.
"open gemini" and "go to gemini" alone are NOT questions: they still open the website (web_open handles those).
"""
import re
from dataclasses import dataclass
from typing import List, Optional

MAX_AIS = 2            # asking two AIs at once is the limit: each one can take a minute

ALIASES = {
    "deepseek": ["deepseek", "deep seek", "deep sea", "deep sick", "deepsick", "deep seak", "deepseak"],
    "chatgpt": ["chatgpt", "chat gpt", "chat g p t", "chat gbt", "chat jpt", "chat gee pee tee", "chatgbt", "gpt", "open ai", "openai"],
    "gemini": ["gemini", "gemini ai", "jemini"],
    "claude": ["claude", "clawed", "clod", "claud", "cloud"],
}
_TO_KEY = {alias.replace(" ", ""): key for key, names in ALIASES.items() for alias in names}
PROV_RX = "|".join(sorted((a.replace(" ", r"\s+") for names in ALIASES.values() for a in names), key=len, reverse=True))

PRE = (r"(?:(?:hey|hi|ok|okay|jarvis|please|pls|plz|thanks|thank\s+you|alright|all\s+right|so|well|um+|uh+|"
       r"can\s+(?:you|u)|could\s+(?:you|u)|would\s+(?:you|u))\b[,.!\s]*)*")
TAIL = r"(?:[,\s]+(?:jarvis|please|ma'am))*\s*[.!?]?\s*$"
NAME = rf"(?:{PROV_RX})"
LIST = rf"{NAME}(?:\s*(?:,|and|&|plus)\s*{NAME})*"
LEAD = r"(?:(?:so\s+)?i\s+(?:said|want\s+you\s+to|need\s+you\s+to)\s+)?"
NOT_A_QUESTION = r"(?!\s*(?:website|web\s?site|site|web\s?page|page|app|application|browser|in\b|on\b|with\b|using\b)(?:\s|$))"
Q = r"(?P<q>.+?)"

PATTERNS = [
    # "ask gemini ...", "use claude to ...", "go to gemini and say hi to it", "tell deepseek hello", "check with claude about ..."
    ("direct", rf"^{PRE}{LEAD}(?:ask|use|try|query|consult|check\s+with|talk\s+to|speak\s+to|go\s+to|open|message|text|tell|ping|bother)\s+"
               rf"(?:the\s+)?(?P<provs>{LIST})\b{NOT_A_QUESTION}[,:\s]*(?:(?:and|then)\s+)?"
               rf"(?:(?:to\s+)?(?:say|ask|tell|send)(?:\s+it)?\s+|to\s+|that\s+)?{Q}(?:\s+to\s+it)?{TAIL}"),
    # "gemini, what is a mutex"
    ("first_comma", rf"^{PRE}(?P<provs>{LIST})\s*[,:]\s*{Q}{TAIL}"),
    # "gemini what is a mutex" (a question word has to follow, so "gemini is great" is not a question)
    ("first_word", rf"^{PRE}(?P<provs>{LIST})\s+(?P<q>(?:what|how|why|who|when|where|can|could|explain|tell|write|give|help|solve|"
                   rf"summari[sz]e|translate|compare|define|list|describe)\b.+?){TAIL}"),
    # "what does claude think about recursion", "how would deepseek solve two sum"
    ("opinion", rf"^{PRE}(?:what|how)\s+(?:does|would|do|did|will)\s+(?P<provs>{LIST})\s+"
                rf"(?P<verb>think|say|suggest|recommend|solve|explain|answer|do|make\s+of)\b(?:\s+(?:about|of|for|on|to))?\s*(?P<rest>.+?){TAIL}"),
    # "see what gemini says about rust"
    ("says", rf"^{PRE}(?:see|check|find\s+out|tell\s+me)\s+what\s+(?P<provs>{LIST})\s+(?:says|thinks|has\s+to\s+say)\s+"
             rf"(?:about|of|on|regarding)\s+(?P<rest>.+?){TAIL}"),
    # "get chatgpt to review my plan"
    ("get", rf"^{PRE}(?:get|have|let|make)\s+(?P<provs>{LIST})\s+(?:to\s+)?{Q}{TAIL}"),
    # "ask another ai about locks"
    ("chain", rf"^{PRE}(?:ask|check\s+with|consult|query)\s+(?:another|any|some|a\s+different|the\s+other|a)\s+(?:web\s+|online\s+|other\s+)?"
              rf"(?:ai|ais|assistants?|bots?|models?)\s+{Q}{TAIL}"),
    ("opinion2", rf"^{PRE}(?:get\s+)?(?:me\s+)?a\s+second\s+opinion\s+(?:on|about)\s+{Q}{TAIL}"),
    # "think harder about locks": the whole chain, Claude last
    ("hard", rf"^{PRE}(?:think\s+(?:really\s+)?hard(?:er)?|think\s+deeply|use\s+(?:your\s+)?big\s+brain|ask\s+your\s+big\s+brain)"
             rf"\s+{Q}{TAIL}"),
    # "explain recursion using gemini", "what is a mutex, ask gemini"
    ("trailing", rf"^{PRE}(?P<q>.+?)[,\s]+(?:ask|using|with|via|through|by\s+asking)\s+(?P<provs>{LIST}){TAIL}"),
]
ACTION_START = re.compile(r"^(?:open|go\s+to|launch|visit|play|put\s+on|search|find|zip|unzip|move|delete|tick|mark|show)\b", re.I)
COMPILED = [(name, re.compile(rx, re.I)) for name, rx in PATTERNS]
NO_PROVIDER = {"chain", "opinion2", "hard"}


@dataclass
class AIRequest:
    providers: List[str]          # canonical names; empty = let Jarvis pick (the whole chain)
    question: str


def canonical(word: str) -> Optional[str]:
    return _TO_KEY.get(re.sub(r"[^a-z]", "", word.lower()))


def _providers(text: str) -> List[str]:
    found: List[str] = []
    for m in re.finditer(NAME, text, re.I):
        key = canonical(m.group(0))
        if key and key not in found:
            found.append(key)
    return found


def clean_question(q: str) -> str:
    q = re.sub(r"\s+", " ", (q or "").strip()).strip("\"'“”‘’ ").rstrip("?!. ").strip()
    q = re.sub(r"\s+to\s+it$", "", q, flags=re.I)
    for rx, fmt in ((r"^about\s+", "Tell me about {}"), (r"^(?:whether|if)\s+", "Tell me whether {}"),
                    (r"^(?:on|regarding)\s+", "Tell me about {}"), (r"^for\s+", "Help me with {}"),
                    (r"^(?:to|that)\s+", "{}")):
        if m := re.match(rx, q, re.I):
            q = fmt.format(q[m.end():].strip())
            break
    if len(q) < 2:
        return ""
    return q[0].upper() + q[1:]


def _build(name: str, m: "re.Match") -> str:
    if name in ("opinion", "says"):
        rest = m["rest"].strip().rstrip("?!. ")
        verb = (m["verb"].lower() if name == "opinion" else "think")
        if verb in ("think", "make of"):
            return f"What do you think about {rest}?"
        if verb == "say":
            return f"What would you say about {rest}?"
        if verb in ("suggest", "recommend"):
            return f"What do you {verb} for {rest}?"
        return f"How would you {verb} {rest}?"
    if name == "opinion2":
        inner = clean_question(m["q"])
        return f"What do you think about {inner[:1].lower() + inner[1:]}?" if inner else ""
    return clean_question(m["q"])


def parse(text: str) -> Optional[AIRequest]:
    """The AI request in a sentence, or None if it isn't one."""
    raw = (text or "").strip()
    if not raw:
        return None
    for name, rx in COMPILED:
        if not (m := rx.match(raw)):
            continue
        if name == "trailing" and (len(m["q"].split()) < 2 or ACTION_START.match(m["q"])):   # "open github with chatgpt" is not a question
            continue
        question = _build(name, m)
        if not question:
            continue
        provs = [] if name in NO_PROVIDER else _providers(m["provs"])
        if name not in NO_PROVIDER and not provs:
            continue
        return AIRequest(provs, question)
    return None


def run(req: AIRequest, web_actions) -> str:
    """Ask one AI (or the chain), or two AIs one after the other."""
    if len(req.providers) <= 1:
        return web_actions.ask_ai(req.question, req.providers[0] if req.providers else None)
    return "\n\n".join(web_actions.ask_ai(req.question, p) for p in req.providers[:MAX_AIS])
