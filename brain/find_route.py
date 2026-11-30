"""
find_route.py - plain-Python rules for 'find ...' and 'open ...' commands.
"""
import re

_PREFIX = r"^\s*(?:hey\s+)?(?:jarvis[\s,]+)?(?:please\s+)?(?:(?:can|could|would)\s+you\s+)?"
_ARTICLE = r"(?:(?:my|the|a|an)\s+)?"

_FIND = re.compile(
    _PREFIX + r"(?:find|locate|look\s+for|where(?:'s|\s+is))\s+(?:me\s+)?" + _ARTICLE + r"(.+?)\s*[?.!]?\s*$",
    re.IGNORECASE,
)
_SHOW = re.compile(
    _PREFIX + r"(?:show|list)\s+(?:me\s+)?(?:all\s+)?(?:the\s+)?(?:files|documents)\s+(?:like|named|called|matching)\s+(.+?)\s*[?.!]?\s*$",
    re.IGNORECASE,
)
_OPEN = re.compile(
    _PREFIX + r"open\s+(?:up\s+)?" + _ARTICLE + r"(.+?)\s*[?.!]?\s*$",
    re.IGNORECASE,
)

# ✅ Now captures the location as a group
_LOCATION = re.compile(
    r"\s+(?:in|from|inside|within|under)\s+(?:my\s+|the\s+)?(?P<loc>downloads?|desktop|documents?|pictures?|videos?|music)(?:\s+folder)?$",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"^(?:number\s+|match\s+|result\s+|option\s+)?(\d{1,2})$", re.IGNORECASE)


def _looks_like_path(text: str) -> bool:
    return "/" in text or "\\" in text or bool(re.match(r"^[A-Za-z]:", text))


def _parse_target(text: str) -> tuple[str, str | None]:
    """Returns (query, location)"""
    text = text.strip()
    loc = None
    if m := _LOCATION.search(text):
        loc = m.group("loc").lower()
        # Remove the location phrase from the search query
        text = text[:m.start()].strip()
    return text, loc


def route_find(text: str):
    """Return the reply for a find/open command, or None if this isn't one."""
    m = _SHOW.match(text)
    if m:
        from tools.fs.finder import search_files
        q, loc = _parse_target(m.group(1))
        return search_files(q, location=loc)
        
    m = _FIND.match(text)
    if m:
        from tools.fs.finder import find_file
        q, loc = _parse_target(m.group(1))
        return find_file(q, location=loc)
        
    m = _OPEN.match(text)
    if m:
        target = m.group(1).strip().strip("\"'")
        number = _NUMBER.match(target)
        if number:
            from tools.fs.finder import open_match
            return open_match(int(number.group(1)))
        if _looks_like_path(target):
            from tools.fs.opener import open_file
            return open_file(target)
            
        from tools.fs.finder import find_file
        q, loc = _parse_target(target)
        return find_file(q, location=loc)
        
    return None