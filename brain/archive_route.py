"""
archive_route.py - plain-Python rules for zip / unzip / organize commands (no AI model needed).
Put route_archive() in your router right AFTER route_find().
"""
import re

_PREFIX = r"^\s*(?:hey\s+)?(?:jarvis[\s,]+)?(?:please\s+)?(?:(?:can|could|would)\s+you\s+)?"
_ARTICLE = r"(?:(?:my|the|a|an)\s+)?"
_END = r"\s*[?.!]?\s*$"

_UNZIP = re.compile(
    _PREFIX + r"(?:unzip|extract|decompress|unpack)\s+" + _ARTICLE + r"(.+?)(?:\s+(?:to|into)\s+(.+?))?" + _END, re.I)
_ZIP = re.compile(_PREFIX + r"(?:zip|compress)(?:\s+up)?\s+" + _ARTICLE + r"(.+?)" + _END, re.I)
_PEEK = re.compile(
    _PREFIX + r"(?:what(?:'s|\s+is)\s+in(?:side)?|peek\s+(?:in|inside)|list\s+(?:the\s+)?contents\s+of)\s+" + _ARTICLE + r"(.+?)" + _END, re.I)
_ORGANIZE = re.compile(
    _PREFIX + r"(?:organi[sz]e|tidy(?:\s+up)?|sort(?:\s+out)?)\s+" + _ARTICLE
    + r"(.+?)(?:\s+folder)?(?:\s+by\s+(type|date|both|type\s+and\s+date))?" + _END, re.I)


def route_archive(text: str):
    """Return the reply for a zip/unzip/organize command, or None if this isn't one."""
    m = _PEEK.match(text)
    if m and re.search(r"zip|archive", m.group(1), re.I):
        from tools.fs.archives import list_archive
        return list_archive(m.group(1))
    m = _UNZIP.match(text)
    if m:
        from tools.fs.archives import unzip_file
        return unzip_file(m.group(1), m.group(2) or "")
    m = _ORGANIZE.match(text)
    if m:
        from tools.fs.organizer import organize_folder
        return organize_folder(m.group(1), m.group(2) or "type")
    m = _ZIP.match(text)
    if m:
        from tools.fs.archives import zip_files
        return zip_files(m.group(1))
    return None
