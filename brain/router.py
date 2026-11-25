import re
from tools.time_tools import get_time, get_date

# ✅ NEW IMPORTS for Phase 3B and 3D
from brain.find_route import route_find
from brain.archive_route import route_archive

TIME_RE = re.compile(r"\b(what('?s| is) the time|what time is it|time now|current time|tell me the (time|clock))\b")
DATE_RE = re.compile(r"\b(what('?s| is) (the |today'?s )?date|today'?s date|what day is (it|today))\b")


def route(text: str):
    """Return a reply if a local rule can handle the command, else None."""
    t = text.lower().strip()
    
    # ✅ 1. Check for File Finder commands (Phase 3B)
    found = route_find(t)
    if found:
        return found

    # ✅ 2. Check for Archive/Organizer commands (Phase 3D)
    archive = route_archive(t)
    if archive:
        return archive

    # 3. Check for Time/Date commands
    if TIME_RE.search(t):
        return f"It's {get_time()}, ma'am."
    if DATE_RE.search(t):
        return f"Today is {get_date()}, ma'am."
        
    return None