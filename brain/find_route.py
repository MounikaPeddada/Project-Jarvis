"""
find_route.py - plain-Python rules for 'find ...' and 'open ...' commands (no AI model needed).
Put route_find() in your router AFTER route_web() and BEFORE the time/date rules.
If you later add an app launcher ("open chrome"), put it BEFORE this one.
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
_NUMBER = re.compile(r"^(?:number\s+|match\s+|result\s+|option\s+)?(\d{1,2})$", re.IGNORECASE)


def _looks_like_path(text: str) -> bool:
    return "/" in text or "\\" in text or bool(re.match(r"^[A-Za-z]:", text))


def route_find(text: str):
    """Return the reply for a find/open command, or None if this isn't one."""
    m = _SHOW.match(text)
    if m:
        from tools.fs.finder import search_files
        return search_files(m.group(1))
    m = _FIND.match(text)
    if m:
        from tools.fs.finder import find_file
        return find_file(m.group(1))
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
        return find_file(target)
    return None
