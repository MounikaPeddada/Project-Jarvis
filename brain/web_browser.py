"""
web_browser.py - open a website in a SPECIFIC browser ("open github on firefox").
Plain "open github" still uses your default browser (see web_open.py).
"""
import difflib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from brain import web_open

_EXES = {                                    # where each browser normally lives, under Program Files / LocalAppData
    "firefox": r"Mozilla Firefox\firefox.exe",
    "chrome": r"Google\Chrome\Application\chrome.exe",
    "edge": r"Microsoft\Edge\Application\msedge.exe",
    "brave": r"BraveSoftware\Brave-Browser\Application\brave.exe",
}
_ON_PATH = {"firefox": "firefox", "chrome": "chrome", "edge": "msedge", "brave": "brave"}
_SAID = {"fire fox": "firefox", "mozilla": "firefox", "mozilla firefox": "firefox",
         "google chrome": "chrome", "microsoft edge": "edge"}


def match_browser(spoken: str) -> Optional[str]:
    """'forefox' -> 'firefox', 'google chrome' -> 'chrome', 'downloads' -> None (tolerates mishearing)."""
    s = _SAID.get(spoken.lower().strip(), spoken.lower().strip())
    if s in _EXES:
        return s
    hit = difflib.get_close_matches(s, list(_EXES), n=1, cutoff=0.75)
    return hit[0] if hit else None


def _find_exe(browser: str) -> Optional[str]:
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base and (Path(base) / _EXES[browser]).is_file():
            return str(Path(base) / _EXES[browser])
    return shutil.which(_ON_PATH[browser])


def open_site_in(browser: str, target: str) -> str:
    """Open a website (or a search for an unknown name) in the named browser. The reply never contains a URL."""
    url, err = web_open.resolve(target)          # same safety rules as web_open: http/https only, no hidden passwords
    if err:
        return f"❌ {err}"
    searched = url is None
    if searched:
        url = web_open.search_url(target.strip())
    exe = _find_exe(browser)
    if exe is None:
        return f"❌ I couldn't find {browser.title()} on this PC, ma'am."
    try:
        subprocess.Popen([exe, url])             # a list, never a shell string
    except OSError as e:
        return f"❌ I couldn't start {browser.title()}: {e}"
    if searched:
        return f"I wasn't sure of that address, ma'am, so I've searched for {target.strip()} in {browser.title()}."
    return f"Opening {target.strip()} in {browser.title()}, ma'am."