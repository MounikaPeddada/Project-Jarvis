
import re

from tools.time_tools import get_time, get_date

from brain.find_route import route_find
from brain.archive_route import route_archive
from brain.web_route import route_web

TIME_RE = re.compile(
    r"\b(what('?s| is) the time|what time is it|time now|current time|tell me the (time|clock))\b"
)

DATE_RE = re.compile(
    r"\b(what('?s| is) (the |today'?s )?date|today'?s date|what day is (it|today))\b"
)


def route(text: str):
    """Return a reply if a local or web rule can handle the command, else None."""

    t = text.lower().strip()

    # 1. Web actions: screen debugging, web AI, web search, etc.
    web_result = route_web(text)
    if web_result:
        return web_result

    # 2. File Finder
    found = route_find(t)
    if found:
        return found

    # 3. Archive / Organizer
    archive = route_archive(t)
    if archive:
        return archive

    # 4. Time / Date
    if TIME_RE.search(t):
        return f"It's {get_time()}, ma'am."

    if DATE_RE.search(t):
        return f"Today is {get_date()}, ma'am."

    return None
