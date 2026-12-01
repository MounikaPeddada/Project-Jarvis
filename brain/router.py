import re
import os
import webbrowser
from tools.time_tools import get_time, get_date
from brain.find_route import route_find
from brain.archive_route import route_archive
from brain.web_route import route_web
from brain.notion_route import route_notion
from urllib.parse import quote

# ✅ THE STICKY NOTE: Remembers what app you just opened
_ACTIVE_CONTEXT = None

TIME_RE = re.compile(r"\b(what('?s| is) the time|what time is it|time now|current time|tell me the (time|clock))\b", re.I)
DATE_RE = re.compile(r"\b(what('?s| is) (the |today'?s )?date|today'?s date|what day is (it|today))\b", re.I)

# Catches "open youtube", "open chrome", "open spotify"
OPEN_APP_RE = re.compile(r"^open\s+(youtube|chrome|spotify|google|github|gmail|notion)$", re.I)
# Catches "play lofi girl", "play despacito"
PLAY_RE = re.compile(r"^play\s+(.+)$", re.I)

def route(text: str):
    """Return a reply if a local rule can handle the command, else None."""
    global _ACTIVE_CONTEXT
    t = text.lower().strip()

    # 1. Notion Routing
    notion = route_notion(t)
    if notion:
        _ACTIVE_CONTEXT = "notion"
        return notion

    # 2. Web Actions (Search, Ask AI)
    web = route_web(t)
    if web:
        return web

    # 3. Context-Aware "Play" Command
    if m := PLAY_RE.match(t):
        query = m.group(1).strip()
        if _ACTIVE_CONTEXT == "youtube":
            # ✅ Uses the context to search YouTube directly!
            webbrowser.open(f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}")
            return f"Playing '{query}' on YouTube, ma'am."
        elif _ACTIVE_CONTEXT == "spotify":
            webbrowser.open(f"https://open.spotify.com/search/{quote(query)}")
            return f"Searching for '{query}' on Spotify, ma'am."
        else:
            # If we don't know the context, default to YouTube
            webbrowser.open(f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}")
            return f"Playing '{query}' on YouTube, ma'am."

    # 4. Open App / Website (Sets the Context)
    if m := OPEN_APP_RE.match(t):
        target = m.group(1).lower()
        _ACTIVE_CONTEXT = target  # ✅ Save the context!
        websites = ["youtube", "google", "github", "gmail", "notion"]
        
        if target in websites:
            webbrowser.open(f"https://www.{target}.com")
            return f"Opening {target.capitalize()} in your browser, ma'am."
        else:
            try:
                os.startfile(target)
                return f"Opening {target}."
            except:
                return None

    # 5. File Finder
    found = route_find(t)
    if found:
        return found

    # 6. Archives
    archive = route_archive(t)
    if archive:
        return archive

    # 7. Time & Date
    if TIME_RE.search(t):
        _ACTIVE_CONTEXT = None # Reset context for unrelated commands
        return f"It's {get_time()}, ma'am."
    if DATE_RE.search(t):
        _ACTIVE_CONTEXT = None
        return f"Today is {get_date()}, ma'am."
        
    return None