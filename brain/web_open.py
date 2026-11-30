"""
web_open.py - open any website in your NORMAL browser (not Jarvis's automation Chrome, whose profile
holds your AI logins).

    "open github.com"                 -> https://github.com
    "go to https://example.com/docs"  -> that exact link
    "open localhost:3000"             -> http://localhost:3000   (your own dev server; any port is fine here)
    "open the github website"         -> a known name from ALIASES
    "open the zorblax website"        -> not recognised: searched for, and Jarvis says so

Only http and https are ever opened. file:, javascript:, data:, ftp: and friends are refused, and so are links
with a hidden user:password@ part, and anything that looks like a file name or a local path.
"""
from __future__ import annotations

import re
import urllib.parse
import webbrowser
from typing import Callable, Optional, Tuple


# Plain names Jarvis knows. Add your own favourites here.
ALIASES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "github": "https://github.com",
    "google": "https://www.google.com", "reddit": "https://www.reddit.com", "wikipedia": "https://www.wikipedia.org",
    "stackoverflow": "https://stackoverflow.com", "stack overflow": "https://stackoverflow.com",
    "linkedin": "https://www.linkedin.com", "twitter": "https://x.com",
    "chatgpt": "https://chatgpt.com", "gemini": "https://gemini.google.com",
    "deepseek": "https://chat.deepseek.com", "claude": "https://claude.ai",
}

# "report.pdf" looks like a web address (a name, a dot, letters) but it is a file.
FILE_EXTS = {
    "txt", "pdf", "py", "docx", "doc", "xlsx", "xls", "csv", "png", "jpg", "jpeg", "gif", "webp", "md", "json",
    "exe", "zip", "rar", "7z", "js", "ts", "html", "htm", "css", "cpp", "c", "h", "java", "cs", "mp3", "mp4",
    "wav", "ppt", "pptx", "log", "ini", "yml", "yaml", "toml", "bat", "ps1", "sh", "sql", "xml", "tmp", "bak",
    "msi", "iso", "dll", "svg", "ico", "rtf", "odt", "epub",
}

_HOST = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}"
DOMAIN_RE = re.compile(rf"^{_HOST}(?::\d{{1,5}})?(?:[/?#]\S*)?$", re.I)
LOCAL_RE = re.compile(r"^(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d{1,5})?(?:[/?#]\S*)?$", re.I)
_BAD_SCHEME = re.compile(r"^(?:javascript|data|file|vbscript|about|blob|chrome|ftp|ms-[a-z]+)\s*:", re.I)


def _clean(target: str) -> str:
    """Strip quotes and filler words: 'the github website' -> 'github'."""
    t = (target or "").strip().strip("\"'<>`").strip()
    t = re.sub(r"^(?:the\s+)?(?:website|web\s?site|site|page|link|url)\s+(?:called\s+|named\s+)?", "", t, flags=re.I)
    t = re.sub(r"\s+(?:website|web\s?site|site|web\s?page|page|link|url)$", "", t, flags=re.I)
    t = re.sub(r"^the\s+", "", t, flags=re.I)
    return t.strip().rstrip("?!,;.").strip()


def _tld(t: str) -> str:
    host = re.split(r"[/?#:]", t, maxsplit=1)[0]
    return host.rsplit(".", 1)[-1].lower()


def looks_like_site(target: str) -> bool:
    """True for something that is clearly an address (not a bare name, not a file name)."""
    t = _clean(target)
    if re.match(r"^https?://", t, re.I) or LOCAL_RE.match(t):
        return True
    return bool(DOMAIN_RE.match(t)) and _tld(t) not in FILE_EXTS


def resolve(target: str) -> Tuple[Optional[str], str]:
    """(url, error). (None, "") means 'not recognisable': the caller may search for it instead."""
    t = _clean(target)
    if not t:
        return None, "Tell me which website to open."
    if re.match(r"^[a-z]:[\\/]", t, re.I) or t.startswith(("\\\\", "/", "~")):
        return None, "That looks like a file path, not a website."
    if re.match(r"^https?://", t, re.I):
        url = t
    elif "://" in t or _BAD_SCHEME.match(t):
        return None, "I only open http and https websites."
    elif re.search(r"\s", t) and t.lower() not in ALIASES:
        return None, ""
    elif LOCAL_RE.match(t):
        url = "http://" + t
    elif DOMAIN_RE.match(t) and _tld(t) not in FILE_EXTS:
        url = "https://" + t
    elif t.lower() in ALIASES:
        url = ALIASES[t.lower()]
    else:
        return None, ""

    try:
        parsed = urllib.parse.urlparse(url)
        parsed.port                                   # raises ValueError on a bad port
    except ValueError:
        return None, "That address doesn't look valid."
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None, "That address doesn't look valid."
    if parsed.username or parsed.password or "@" in parsed.netloc:
        return None, "That link has a username or password hidden in it, so I won't open it."
    if re.search(r"\s", url):
        return None, "That address has spaces in it."
    return url, ""


def search_url(query: str) -> str:
    return "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(query)


def open_target(target: str, opener: Callable[[str], bool] = webbrowser.open, allow_search: bool = False) -> str:
    """Open a website in the default browser and say exactly what was opened."""
    url, err = resolve(target)
    if err:
        return f"❌ {err}"
    note = ""
    if url is None:
        if not allow_search:
            return "❌ I couldn't tell which website that is, ma'am. Give me an address like example.com."
        url = search_url(_clean(target))
        note = " I wasn't sure of the address, so this is a search for it."
    try:
        ok = opener(url)
    except Exception as e:
        return f"❌ I couldn't open the browser: {e}"
    if ok is False:
        return "❌ Your default browser didn't open."
    return f"Opening {url}.{note}"

def is_site(target: str) -> bool:
    t = _clean(target)
    return looks_like_site(t) or t.lower() in ALIASES