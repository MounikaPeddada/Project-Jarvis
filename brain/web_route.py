"""
web_route.py - turns a typed or spoken sentence into a web action (or None if it isn't a web request).
 
Rules are anchored to the START of the sentence (after a polite opener such as "Jarvis, please"),
so ordinary sentences like "explain it like I'm five" or "google pixel is overpriced" don't get hijacked.
Extraction happens on the ORIGINAL text, so file paths and queries keep their capitalisation.
"""
import re
 
from brain import ai_commands, web_actions, web_browser, web_open
 
PROVIDERS = ("deepseek", "chatgpt", "gemini", "claude")
PROV = "|".join(PROVIDERS)
EXT = r"(?:txt|pdf|py|docx|png|jpg|md|json|csv|cs|java|cpp)"
PRE = (r"(?:(?:hey|hi|ok|okay|jarvis|please|pls|plz|thanks|thank\s+you|alright|all\s+right|so|well|um+|uh+|"
       r"can\s+(?:you|u)|could\s+(?:you|u)|would\s+(?:you|u))\b[,.!\s]*)*")
 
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
    r".{0,40}\b(?:my screen|this screen|the screen|this window|current window)\b|"
    r"\b(?:bugs?|errors?|issues?|problems?|glitch(?:es)?)\b.{0,30}\b(?:on|in)\s+(?:my|the|this)\s+(?:screen|window)\b|"
    r"\b(?:look\s+at|check|see|read|what(?:'s| is)\s+on)\s+(?:my|the|this)\s+screen\b",
    re.I,
)


FOLLOW_RE = re.compile(rf"^{PRE}(?:follow up|ask it|tell it)\b(?:\s+to\b)?\s*[:,\-]?\s*(?P<q>.+)$", re.I)
ASK_RE = re.compile(rf"^{PRE}(?:ask|use)\s+(?P<prov>{PROV})\b(?:\s+to\b|\s*:)?\s*(?P<q>.+)$", re.I)
THINK_RE = re.compile(rf"^{PRE}think hard about\s+(?P<q>.+)$", re.I)
SEARCH_RE = re.compile(
    rf"^{PRE}(?P<cmd>search the web for|search for|look up|google)\s+(?P<q>.+)$", re.I)
TAIL = r"(?:[,\s]+(?:jarvis|please|ma'am))*\s*[.!?]?\s*$"          # "... jarvis", "... please"
# "go to gemini and say hi to it" / "talk to claude and ask it what a mutex is" / "tell deepseek hello": talk to a web AI
GO_ASK_RE = re.compile(
    rf"^{PRE}(?:(?:so\s+)?i\s+(?:said|want\s+you\s+to)\s+)?(?:go\s+to|open|talk\s+to|speak\s+to|message|text)\s+(?P<prov>{PROV})\b"
    rf"[,\s]*(?:and\s+|then\s+)?(?:say|ask|tell|send)(?:\s+it)?\s+(?P<q>.+?)(?:\s+to\s+it)?{TAIL}", re.I)
TELL_RE = re.compile(rf"^{PRE}(?:tell|message|text)\s+(?P<prov>{PROV})\s+(?:to\s+)?(?P<q>.+?){TAIL}", re.I)
# "go to youtube and play wine pon you" / "open youtube and search for lofi"
YT_GO_RE = re.compile(
    rf"^{PRE}(?:(?:so\s+)?i\s+(?:said|want\s+you\s+to)\s+)?(?:go\s+to|open|launch)\s+youtube[,\s]*(?:and\s+|then\s+)?"
    rf"(?P<verb>play|put\s+on|search(?:\s+for)?)\s+(?P<q>.+?){TAIL}", re.I)
PLAY_RE = re.compile(rf"^{PRE}(?:play|put\s+on)\s+(?P<q>.+?)(?:\s+(?:on|in|from)\s+youtube)?{TAIL}", re.I)
YT_SEARCH_RE = re.compile(
    rf"^{PRE}search\s+(?:youtube\s+for\s+(?P<a>.+?)|(?:for\s+)?(?P<b>.+?)\s+on\s+youtube){TAIL}", re.I)
OPEN_RE = re.compile(rf"^{PRE}(?:open|go\s+to|launch)\s+(?:up\s+)?(?:the\s+)?(?P<site>\S+?){TAIL}", re.I)
# "open leetcode on firefox": a browser name after "on/in/with" (mishearings like "forefox" are fixed later)
OPEN_ON_RE = re.compile(
    rf"^{PRE}(?:open|go\s+to|launch|visit)\s+(?:up\s+)?(?:the\s+)?(?P<name>.+?)(?:\s+(?:website|web\s?site|site))?"
    rf"\s+(?:on|in|with|using)\s+(?P<browser>[a-z][a-z ]{{1,14}}?)(?:\s+browser)?{TAIL}", re.I)
# "open studiestimer website": the word "website" makes the intent clear even for a name Jarvis doesn't know
OPEN_SITE_RE = re.compile(
    rf"^{PRE}(?:open|go\s+to|launch|visit)\s+(?:up\s+)?(?:the\s+)?(?P<name>.+?)\s+(?:website|web\s?site|site){TAIL}", re.I)
PRONOUN_PLAY = {"it", "that", "this", "it again", "that again", "the same", "the song", "the video"}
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

    # 0. websites and YouTube. Must come before the YouTube skip below and before the file finder's "open ...".
    #    "open notes.txt" / "open chrome" are not websites, so they return None here and carry on.
    try:
        if m := YT_GO_RE.match(raw):
            return web_actions.play_youtube(m["q"].strip(), play=not m["verb"].lower().startswith("search"))
        if m := PLAY_RE.match(raw):
            q = m["q"].strip()
            return web_actions.play_last() if q.lower() in PRONOUN_PLAY else web_actions.play_youtube(q)
        if m := YT_SEARCH_RE.match(raw):
            return web_actions.play_youtube((m["a"] or m["b"]).strip(), play=False)
        spoken = re.sub(r"\s+dot\s+", ".", raw, flags=re.I)             # voice: "github dot com"
        if m := OPEN_ON_RE.match(spoken):
            browser, name = web_browser.match_browser(m["browser"]), m["name"].strip()
            is_file = ("/" in name or "\\" in name or bool(re.match(r"^[A-Za-z]:", name))
                       or (bool(re.search(r"\.[a-z0-9]{1,5}$", name, re.I)) and not web_open.looks_like_site(name)))
            if browser and not is_file:               # "open notes.txt on firefox" stays a file request
                return web_browser.open_site_in(browser, name)
        if m := OPEN_SITE_RE.match(spoken):
            return web_open.open_target(m["name"], allow_search=True)      # unknown name -> searched for, and says so
        if (m := OPEN_RE.match(spoken)) and (web_open.looks_like_site(m["site"])
                                              or m["site"].lower() in web_open.ALIASES):
            return web_open.open_target(m["site"])
    except Exception as e:
        return f"❌ Web action failed: {e}"

    about_youtube = "youtube" in t          # such a sentence is never a web SEARCH, but it can still be a question for an AI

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
 
        # 3a. talk to the web AIs, in any of the many ways people say it (brain/ai_commands.py)
        if req := ai_commands.parse(raw):
            return ai_commands.run(req, web_actions)

        # 3b. "go to gemini and say hi" / "tell claude hello"
        for rx in (GO_ASK_RE, TELL_RE):
            if (m := rx.match(raw)) and m["q"].strip():
                return web_actions.ask_ai(m["q"].strip(), m["prov"].lower())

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
        if (m := SEARCH_RE.match(raw)) and not about_youtube:
            cmd = m["cmd"].lower()
            if cmd in ("search for", "look up") and LOCAL_WORDS.search(t):
                return None
            q = m["q"].strip().rstrip("?!. ").strip()
            if q:
                return web_actions.search_web(q)
 
        # 7. news (search() already switches to news mode when the query contains "news")
        if NEWS_RE.search(raw) and not about_youtube:
            q = re.sub(r"^" + PRE + r"(?:what(?:'s| is)\s+)?(?:the\s+)?", "", raw, flags=re.I).strip()
            q = re.sub(r"\bnews\s+(?:about|on)\s+", "news ", q, flags=re.I).rstrip("?!. ")   # "news about X" -> "news X"
            return web_actions.search_web(q or raw)
    except Exception as e:                       # a broken web action must never crash the agent loop
        return f"❌ Web action failed: {e}"
 
    return None
 