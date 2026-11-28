"""
web_route.py - turns a typed or spoken sentence into a web action (or None if it isn't a web request).
 
Rules are anchored to the START of the sentence (after a polite opener such as "Jarvis, please"),
so ordinary sentences like "explain it like I'm five" or "google pixel is overpriced" don't get hijacked.
Extraction happens on the ORIGINAL text, so file paths and queries keep their capitalisation.
"""
import re
 
from brain import web_actions
 
PROVIDERS = ("deepseek", "chatgpt", "gemini", "claude")
PROV = "|".join(PROVIDERS)
EXT = r"(?:txt|pdf|py|docx|png|jpg|md|json|csv|cs|java|cpp)"
PRE = r"(?:(?:hey|hi|ok|okay|jarvis|please|can you|could you|would you)\b[,\s]*)*"
 
FILE_RE = re.compile(
    rf"^{PRE}(?:ask\s+(?P<p1>{PROV})\s+to\s+)?(?P<verb>summari[sz]e|review|explain)\s+"
    rf"(?:the\s+file\s+)?"
    rf"(?P<target>\"[^\"]+\"|'[^']+'|[^\s\"']+\.{EXT}(?=[\s.!?]|$)|it\b)"
    rf"(?:\s+(?:using|with)\s+(?P<p2>{PROV}))?\s*[.!?]?\s*$",
    re.I,
)

SCREEN_RE = re.compile(
    r"\bscreenshot\b|"
    r"\b(?:take|grab)\b.{0,20}\bss\b|"
    r"\b(?:debug|analy[sz]e|what(?:'s| is) wrong with)\b"
    r".{0,40}\b(?:my screen|this screen|the screen|this window|current window)\b",
    re.I,
)


FOLLOW_RE = re.compile(rf"^{PRE}(?:follow up|ask it|tell it)\b(?:\s+to\b)?\s*[:,\-]?\s*(?P<q>.+)$", re.I)
ASK_RE = re.compile(rf"^{PRE}(?:ask|use)\s+(?P<prov>{PROV})\b(?:\s+to\b|\s*:)?\s*(?P<q>.+)$", re.I)
THINK_RE = re.compile(rf"^{PRE}think hard about\s+(?P<q>.+)$", re.I)
SEARCH_RE = re.compile(
    rf"^{PRE}(?P<cmd>search the web for|search for|look up|google)\s+(?P<q>.+)$", re.I)
NEWS_RE = re.compile(r"\b(?:latest news|news about)\b", re.I)
LOCAL_WORDS = re.compile(r"\b(?:files?|folders?|downloads|documents)\b", re.I)
 
 
def _first_provider(t: str):
    """The provider mentioned EARLIEST in the sentence (not the first in our list)."""
    hits = [(t.find(p), p) for p in PROVIDERS if p in t]
    return min(hits)[1] if hits else None
 
 
def route_web(text: str) -> str | None:
    raw = (text or "").strip()
    if not raw:
        return None
    t = raw.lower()
    if "youtube" in t:
        return None
 
    try:
        # 1. screen debug (the action itself asks before anything is captured or uploaded)
        if SCREEN_RE.search(raw):
            return web_actions.debug_screen(_first_provider(t))
 
        # 2. questions about a file
        if m := FILE_RE.match(raw):
            target = m["target"].strip("\"'")
            prov = (m["p1"] or m["p2"] or "").lower() or None
            return web_actions.ask_about_file(target, m["verb"].lower(), prov)
 
        # 3. follow-ups
        if m := FOLLOW_RE.match(raw):
            q = m["q"].strip().rstrip("?!. ").strip()
            if q:
                return web_actions.followup(q)
 
        # 4. ask a specific AI
        if m := ASK_RE.match(raw):
            q = m["q"].strip()
            if q:
                return web_actions.ask_ai(q, m["prov"].lower())
 
        # 5. ask the chain
        if m := THINK_RE.match(raw):
            q = m["q"].strip()
            if q:
                return web_actions.ask_ai(q, None)
 
        # 6. web search ("search for the files in downloads" is left for the file tools,
        #    but "search the web for ..." and "google ..." always mean the web)
        if m := SEARCH_RE.match(raw):
            cmd = m["cmd"].lower()
            if cmd in ("search for", "look up") and LOCAL_WORDS.search(t):
                return None
            q = m["q"].strip().rstrip("?!. ").strip()
            if q:
                return web_actions.search_web(q)
 
        # 7. news (search() already switches to news mode when the query contains "news")
        if NEWS_RE.search(raw):
            q = re.sub(r"^" + PRE + r"(?:what(?:'s| is)\s+)?(?:the\s+)?", "", raw, flags=re.I).strip()
            q = re.sub(r"\bnews\s+(?:about|on)\s+", "news ", q, flags=re.I).rstrip("?!. ")   # "news about X" -> "news X"
            return web_actions.search_web(q or raw)
    except Exception as e:                       # a broken web action must never crash the agent loop
        return f"❌ Web action failed: {e}"
 
    return None
 