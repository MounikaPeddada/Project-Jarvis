"""
web_ai_tools.py (v2.1) - ask your own logged-in web AI accounts through a real browser.

    ask_chatgpt / ask_deepseek / ask_gemini / ask_claude (prompt, new_chat=True, attachments=())
    ask_with_fallback(prompt)  -> (provider, answer)   DeepSeek -> ChatGPT -> Gemini -> Claude (last)
    ask_followup(prompt)       -> continues the SAME chat with the provider that answered last

WHICH BROWSER (JARVIS_WEB_BROWSER):
    chrome  (default)  your installed Google Chrome, started NORMALLY (no automation flags) with its own
                       profile in browser_profile/chrome; Jarvis attaches to it over a local debug port.
    msedge             same thing with Microsoft Edge.
    firefox            Playwright's patched Firefox ("Nightly"). Many sites (Google sign-in, Cloudflare)
                       detect it and refuse logins, so use it only if you have no Chrome/Edge.

Setup (once):
    python -m pip install playwright            # the driver only; you do NOT need `playwright install`
    python brain/web_ai_tools.py --login deepseek     # a normal Chrome opens: log in, then CLOSE the window
    (repeat for chatgpt, gemini, claude)
    python brain/web_ai_tools.py --check              # tests every site and says exactly what broke
Your logins live in browser_profile/<browser> (keep browser_profile/ out of Git and out of synced folders).

SECURITY NOTE: while Jarvis's browser is open, its debug port (127.0.0.1 only) lets any program on this PC
drive your logged-in accounts. Close that browser when you aren't using Jarvis.

What v2 adds over v1
  * several fallback selectors per site, so a small page change doesn't break everything
  * fails FAST (no chat box in 12 s, no reply text in 45 s) and saves a screenshot + page HTML of the
    broken page to browser_profile/debug/ so the fix is obvious
  * a provider that just failed is skipped for 10 minutes (a dead site no longer costs 20 s per question)
  * attachments (screenshots/files) and same-chat follow-ups
  * `--check` health test per site
Threading: all Playwright work runs on ONE dedicated worker thread, so the ask_* functions can be
called from anywhere (including inside your agent's asyncio loop).
"""
from __future__ import annotations

import argparse
import atexit
import base64
import json
import logging
import mimetypes
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ settings
_PROJECT_ROOT = Path(__file__).resolve().parents[1]          # save this file in brain/
PROFILE_ROOT = Path(os.getenv("JARVIS_BROWSER_PROFILE", _PROJECT_ROOT / "browser_profile"))
BROWSER_TYPE = os.getenv("JARVIS_WEB_BROWSER", "chrome").lower()   # chrome | msedge | firefox
REAL_BROWSERS = ("chrome", "msedge")                         # started normally, attached over CDP
CDP_PORT = int(os.getenv("JARVIS_WEB_CDP_PORT", "9223"))
BROWSER_PATH = os.getenv("JARVIS_WEB_BROWSER_PATH", "")      # set this if Chrome/Edge isn't found
PROFILE_DIR = PROFILE_ROOT / BROWSER_TYPE                    # the saved browser profile (your logins)
DEBUG_DIR = PROFILE_ROOT / "debug"                           # screenshots of pages that broke
USAGE_FILE = PROFILE_ROOT / "usage.json"                     # daily Claude counter
HEADLESS = os.getenv("JARVIS_WEB_HEADLESS", "0") == "1"      # a visible window is the more reliable default
CLAUDE_DAILY_LIMIT = int(os.getenv("JARVIS_CLAUDE_DAILY_LIMIT", "5"))
DEFAULT_TIMEOUT_S = 120.0
BOX_TIMEOUT_MS = 30_000                                      # no chat box after 30 s = logged out / page changed
FIRST_TEXT_TIMEOUT_S = 45.0                                  # no reply text after 45 s = reply selector is wrong
COOLDOWN_S = 600                                             # skip a provider for 10 min after it fails
MAX_DEBUG_FILES = 30
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


# -------------------------------------------------------------------- errors
class WebAIError(RuntimeError):
    """Anything that stops a web AI from answering."""


class NotLoggedInError(WebAIError):
    """The chat box never appeared (logged out, captcha, or the page changed)."""


class ReplyTimeout(WebAIError):
    def __init__(self, message: str, partial: str = ""):
        super().__init__(message)
        self.partial = partial


class DailyLimitReached(WebAIError):
    pass


class AllProvidersFailed(WebAIError):
    pass


# --------------------------------------------------------------- site config
@dataclass(frozen=True)
class Site:
    key: str
    label: str                                   # how Jarvis says its name
    url: str                                     # opens a NEW chat
    input_sels: Tuple[str, ...]                  # the prompt box (first one that is visible wins)
    reply_sels: Tuple[str, ...]                  # assistant messages (the first that GROWS after sending wins)
    send_sels: Tuple[str, ...] = ()              # send button (empty -> press Enter)
    stop_sels: Tuple[str, ...] = ()              # visible ONLY while generating (empty -> rely on text settling)
    file_sel: str = 'input[type="file"]'         # where attachments go
    supports_images: bool = True
    stable_s: float = 2.0                        # seconds the text must stay unchanged to count as finished
    upload_wait_s: float = 2.5                   # pause after attaching, so the upload can finish
    # For sites with no <input type=file> until you press "+": each flow is a chain of clicks (open the
    # menu, ..., click "Upload files"); the LAST click is the one that opens the file picker.
    attach_flows: Tuple[Tuple[str, ...], ...] = ()


# ChatGPT: the long-standing test-ids. Verified logic, but sites change their pages.
CHATGPT = Site(
    key="chatgpt", label="ChatGPT", url="https://chatgpt.com/",
    input_sels=("#prompt-textarea",
                'div.ProseMirror[contenteditable="true"]',
                'textarea[placeholder*="Ask" i]',
                '[contenteditable="true"][role="textbox"]',
                'div[contenteditable="true"]'),
    send_sels=('button[data-testid="send-button"]',),
    stop_sels=('button[data-testid="stop-button"]',),
    reply_sels=('[data-message-author-role="assistant"]',),
    stable_s=1.5,
)
# The three below are STARTING POINTS I could not check against the live pages. If `--check` reports one
# as broken, run `--inspect <site>`, use the Inspector's "Pick locator" and add the selector to the tuple.
DEEPSEEK = Site(
    key="deepseek", label="DeepSeek", url="https://chat.deepseek.com/",
    input_sels=("textarea#chat-input", "textarea"),
    reply_sels=("div.ds-markdown",),
    supports_images=False,                       # its web chat reads text out of images but can't "see" them
    stable_s=4.0,                                # reasoning models pause while thinking
)
GEMINI = Site(
    key="gemini", label="Gemini", url="https://gemini.google.com/app",
    input_sels=('rich-textarea div[contenteditable="true"]', 'div.ql-editor[contenteditable="true"]',
                'div[role="textbox"]'),
    send_sels=('button[aria-label="Send message"]',),
    stop_sels=('button[aria-label="Stop response"]',),
    reply_sels=("message-content", "div.model-response-text"),
    # Starting points (not checked against the live page): "+" button -> "Upload files" menu item.
    attach_flows=(
        ('button[aria-label*="upload" i]', 'text=/upload files/i'),
        ('button[aria-label*="add" i]', 'text=/upload files/i'),
        ('button[aria-label*="upload" i]',),
    ),
)
CLAUDE = Site(
    key="claude", label="Claude", url="https://claude.ai/new",
    input_sels=('div[contenteditable="true"].ProseMirror', '[data-testid="chat-input"]',
                'div[contenteditable="true"]'),
    send_sels=('button[aria-label="Send message"]',),
    stop_sels=('button[aria-label="Stop response"]',),
    reply_sels=("div.font-claude-message", '[data-testid="assistant-message"]'),
)

SITES: Dict[str, Site] = {s.key: s for s in (CHATGPT, DEEPSEEK, GEMINI, CLAUDE)}


# ------------------------------------------- "is the answer finished?" logic
def wait_until_done(
    read_state: Callable[[], Tuple[str, bool]],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    stable_s: float = 2.0,
    poll_s: float = 0.4,
    first_text_timeout_s: Optional[float] = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """
    read_state() returns (current_answer_text, is_generating_flag).
    Finished = non-empty text, not generating, unchanged for stable_s seconds.
    first_text_timeout_s: if NO text has appeared by then (and the site isn't visibly generating), give up
    early: the reply selector is probably wrong, and waiting the full timeout would just waste minutes.
    """
    started = clock()
    deadline = started + timeout_s
    last_text, last_change = "", started
    while clock() < deadline:
        try:
            text, generating = read_state()
        except PlaywrightError:                 # page re-rendering mid-read: treat as still busy
            text, generating = last_text, True
        now = clock()
        if text != last_text:
            last_text, last_change = text, now
        if text and not generating and now - last_change >= stable_s:
            return text
        if (first_text_timeout_s is not None and not last_text and not generating
                and now - started >= first_text_timeout_s):
            raise ReplyTimeout(f"No reply text appeared after {first_text_timeout_s:.0f}s "
                               "(the reply selector probably no longer matches the page).")
        sleep(poll_s)
    raise ReplyTimeout(f"No finished answer after {timeout_s:.0f}s.", partial=last_text)


# ------------------------------------------------- real Chrome / Edge helpers
def _find_browser() -> Optional[str]:
    """Path of the installed Chrome/Edge (or None). Override with JARVIS_WEB_BROWSER_PATH."""
    if BROWSER_PATH and Path(BROWSER_PATH).is_file():
        return BROWSER_PATH
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    if BROWSER_TYPE == "msedge":
        tail = Path("Microsoft") / "Edge" / "Application" / "msedge.exe"
        bases, names = [pf86, pf], ["msedge"]
    else:
        tail = Path("Google") / "Chrome" / "Application" / "chrome.exe"
        bases, names = [pf, pf86, local], ["chrome", "google-chrome", "chromium"]
    for base in bases:
        if base and (Path(base) / tail).is_file():
            return str(Path(base) / tail)
    for n in names:
        found = shutil.which(n)
        if found:
            return found
    return None


def _cdp_up() -> bool:
    """Is Jarvis's browser already running with its debug port open?"""
    try:
        with socket.create_connection(("127.0.0.1", CDP_PORT), timeout=0.5):
            return True
    except OSError:
        return False


def _spawn_browser(url: str = "about:blank", debug_port: Optional[int] = None) -> subprocess.Popen:
    """Start the real browser normally (no Playwright, no automation flags) on Jarvis's own profile."""
    exe = _find_browser()
    if exe is None:
        raise WebAIError(
            f"Couldn't find {BROWSER_TYPE}. Install Google Chrome, or set JARVIS_WEB_BROWSER=msedge, "
            "or point JARVIS_WEB_BROWSER_PATH at the browser's .exe."
        )
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    args = [exe, f"--user-data-dir={PROFILE_DIR}", "--no-first-run", "--no-default-browser-check"]
    if debug_port:
        args.append(f"--remote-debugging-port={debug_port}")
        if HEADLESS:
            args.append("--headless=new")
    args.append(url)
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ------------------------------------------------------- browser session
class _Session:
    """One browser window with your saved logins, kept open between questions."""

    def __init__(self) -> None:
        self._pw = None
        self._browser = None                     # set in real-browser (CDP) mode
        self._launched = False                   # True if WE started that browser (so we close it on exit)
        self._ctx: Optional[BrowserContext] = None
        self._pages: Dict[str, Page] = {}

    def _attach_real_browser(self) -> BrowserContext:
        """Start (if needed) your real Chrome/Edge and attach to it. Logins are the ones you made by hand."""
        self._pw = sync_playwright().start()
        try:
            if not _cdp_up():
                _spawn_browser(debug_port=CDP_PORT)
                self._launched = True
                for _ in range(80):              # up to ~20 s for the browser to open its debug port
                    if _cdp_up():
                        break
                    time.sleep(0.25)
                else:
                    raise WebAIError(
                        f"{BROWSER_TYPE} didn't open its debug port. If a {BROWSER_TYPE} window that was started "
                        f"with `--login` is still open, close it (all of its windows) and try again."
                    )
            self._browser = self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
        except WebAIError:
            self._reset()
            raise
        except PlaywrightError as e:
            self._reset()
            raise WebAIError(f"Couldn't attach to {BROWSER_TYPE} ({e})") from e
        log.info("Attached to %s (profile %s)", BROWSER_TYPE, PROFILE_DIR)
        return self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()

    def context(self) -> BrowserContext:
        if self._ctx is None:
            if BROWSER_TYPE in REAL_BROWSERS:
                self._ctx = self._attach_real_browser()
                return self._ctx
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            self._pw = sync_playwright().start()
            try:
                launcher = getattr(self._pw, BROWSER_TYPE)
                self._ctx = launcher.launch_persistent_context(
                    str(PROFILE_DIR), headless=HEADLESS, viewport={"width": 1280, "height": 900}
                )
            except PlaywrightError as e:
                self._pw.stop()
                self._pw = None
                raise WebAIError(
                    f"Couldn't open the browser profile. Is another Firefox using {PROFILE_DIR}? ({e})"
                ) from e
            log.info("Opened %s with profile %s", BROWSER_TYPE, PROFILE_DIR)
        return self._ctx

    def page_for(self, site: Site) -> Page:
        page = self._pages.get(site.key)
        if page is not None and not page.is_closed():
            return page
        try:
            page = self.context().new_page()
        except PlaywrightError:                  # window was closed by hand: start fresh once
            self._reset()
            page = self.context().new_page()
        self._pages[site.key] = page
        return page

    def _reset(self) -> None:
        self._pages.clear()
        self._ctx = None
        self._browser = None
        self._launched = False
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def close(self) -> None:
        try:
            if self._browser is not None:
                if self._launched:               # we started it: ask it to quit cleanly so cookies are saved
                    try:
                        self._browser.new_browser_cdp_session().send("Browser.close")
                    except Exception:
                        pass
                else:                            # it was already running: just disconnect
                    self._browser.close()
            elif self._ctx is not None:
                self._ctx.close()
        except Exception:
            pass
        self._reset()


class _Worker:
    """Runs every Playwright call on one dedicated thread (see module docstring)."""

    def __init__(self) -> None:
        self._q: "queue.Queue" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def _loop(self) -> None:
        while True:
            fn, args, kwargs, fut = self._q.get()
            if fn is None:
                return
            try:
                fut.set_result(fn(*args, **kwargs))
            except BaseException as e:           # hand every error back to the caller
                fut.set_exception(e)

    def run(self, fn, *args, _timeout: Optional[float] = None, **kwargs):
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="web-ai", daemon=True)
                self._thread.start()
        fut: Future = Future()
        self._q.put((fn, args, kwargs, fut))
        return fut.result(timeout=_timeout)

    def stop(self) -> None:
        """Ask the thread to finish and wait for it, so a later run() starts a clean one."""
        with self._lock:
            thread = self._thread
            if thread is not None and thread.is_alive():
                self._q.put((None, (), {}, None))
                thread.join(timeout=5)
            self._thread = None


_SESSION = _Session()
_WORKER = _Worker()


def _shutdown() -> None:
    """Close the browser on exit. Never blocks Jarvis for more than ~15 seconds."""
    try:
        thread = _WORKER._thread
        if thread is not None and thread.is_alive():
            _WORKER.run(_SESSION.close, _timeout=10)
            _WORKER.stop()
    except Exception:
        pass


atexit.register(_shutdown)


# -------------------------------------------------------------- diagnostics
def _scrub_html(html: str) -> str:
    """Drop <script>/<style> bodies: they are huge (the 200 KB cap used to cut off the real page) and they
    hold tokens and account details that shouldn't sit in a debug file."""
    html = re.sub(r"(?is)<script\b.*?</script>", "", html)
    html = re.sub(r"(?is)<style\b.*?</style>", "", html)
    return html[:200_000]


def _save_debug(page: Page, site: Site, reason: str) -> Optional[Path]:
    """Screenshot + HTML of the page that just failed, so the broken selector is easy to find."""
    try:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        base = DEBUG_DIR / f"{site.key}_{time.strftime('%Y%m%d-%H%M%S')}"
        page.screenshot(path=str(base.with_suffix(".png")))
        base.with_suffix(".html").write_text(_scrub_html(page.content()), encoding="utf-8")
        base.with_suffix(".txt").write_text(reason, encoding="utf-8")
        files = sorted(DEBUG_DIR.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[MAX_DEBUG_FILES:]:
            try:
                old.unlink()
            except OSError:
                pass
        return base.with_suffix(".png")
    except Exception as e:                      # diagnostics must never hide the real error
        log.debug("Couldn't save debug files: %s", e)
        return None


# ------------------------------------------------------------- the engine
def _find_box(page: Page, site: Site):
    """First VISIBLE prompt box; logs which selector matched."""
    deadline = time.monotonic() + BOX_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        try:
            for sel in site.input_sels:
                loc = page.locator(f"{sel}:visible").first   # :visible skips hidden look-alikes
                if loc.count():
                    log.info("%s: chat box found with selector %s", site.key, sel)
                    return loc
            # shortcut: role fallback is last because it could match an unrelated textbox (e.g. search)
            loc = page.get_by_role("textbox").locator("visible=true").first
            if loc.count():
                log.warning("%s: chat box found only via role=textbox; check the selectors", site.key)
                return loc
        except PlaywrightError:                  # page navigating/re-rendering: retry
            pass
        page.wait_for_timeout(500)
    raise NotLoggedInError(
        f"{site.label}: chat box not found. Log in again with: "
        f"python brain/web_ai_tools.py --login {site.key}"
    )


def _counts(page: Page, sels: Sequence[str]) -> Dict[str, int]:
    return {sel: page.locator(sel).count() for sel in sels}


def _generating(page: Page, site: Site) -> bool:
    return any(page.locator(sel).first.is_visible() for sel in site.stop_sels)


_PASTE_JS = """
async ({files}) => {
  const dt = new DataTransfer();
  for (const f of files) {
    const bin = atob(f.b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    dt.items.add(new File([bytes], f.name, {type: f.mime}));
  }
  const el = document.activeElement || document.body;
  el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
}
"""


def _paste_files(page: Page, box, files: Sequence[str]) -> None:
    """Last resort: paste the files into the chat box, exactly like Ctrl+V of an image."""
    payload = []
    for f in files:
        p = Path(f)
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        payload.append({"name": p.name, "mime": mime, "b64": base64.b64encode(p.read_bytes()).decode("ascii")})
    box.focus()
    page.evaluate(_PASTE_JS, {"files": payload})


def _attach_files(page: Page, site: Site, box, attachments: Sequence[Path]) -> None:
    """Get the files into the chat: (1) a file input that already exists, (2) the site's upload
    button + the browser's file picker, (3) paste into the chat box."""
    files = [str(p) for p in attachments]
    last_error: Optional[Exception] = None

    try:                                                           # 1. an <input type=file> is on the page
        page.locator(site.file_sel).first.set_input_files(files, timeout=5_000)
        return
    except PlaywrightError as e:
        last_error = e

    for flow in site.attach_flows:                                 # 2. press the upload button(s)
        try:
            with page.expect_file_chooser(timeout=6_000) as chooser:
                for sel in flow:
                    page.locator(sel).first.click(timeout=3_000)
            chooser.value.set_files(files)
            return
        except PlaywrightError as e:
            last_error = e

    try:                                                           # 3. paste
        _paste_files(page, box, files)
        return
    except (PlaywrightError, OSError) as e:
        last_error = e
    raise WebAIError(f"{site.label}: couldn't attach the file ({last_error})")


def _ask(site: Site, prompt: str, new_chat: bool, timeout_s: float,
         attachments: Sequence[Path] = ()) -> str:
    """Runs on the worker thread. Steps: open -> find box -> (attach) -> type -> send -> wait -> read."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Prompt must be a non-empty string.")
    page = _SESSION.page_for(site)
    try:
        return _ask_on_page(page, site, prompt, new_chat, timeout_s, attachments)
    except WebAIError as e:
        shot = _save_debug(page, site, str(e))
        if shot is not None:
            e.args = (f"{e} [page saved to {shot}]",)
        raise


def _ask_on_page(page: Page, site: Site, prompt: str, new_chat: bool, timeout_s: float,
                 attachments: Sequence[Path]) -> str:
    # 0. a follow-up needs the earlier chat to still be open
    if not new_chat and page.url in ("about:blank", ""):
        raise WebAIError(f"{site.label}: the earlier chat is no longer open, so I can't follow up.")

    # 1. open a fresh chat (skip the reload when we're already looking at an empty new chat)
    try:
        at_new_chat = page.url.rstrip("/") == site.url.rstrip("/")
        already_fresh = at_new_chat and sum(_counts(page, site.reply_sels).values()) == 0
        if (new_chat and not already_fresh) or page.url in ("about:blank", ""):
            page.goto(site.url, wait_until="domcontentloaded")
    except PlaywrightError as e:
        raise WebAIError(f"{site.label}: couldn't open {site.url} ({e})") from e

    # 2. the chat box; if it never shows up you are logged out / blocked / the page changed
    box = _find_box(page, site)
    before = _counts(page, site.reply_sels)

    # 3. attachments first (so the upload can finish while we type)
    if attachments:
        _attach_files(page, site, box, attachments)
        page.wait_for_timeout(int(site.upload_wait_s * 1000))

    # 4. type the prompt (fill() works for <textarea> and contenteditable boxes) and send
    box.focus()
    box.fill(prompt)
    sent = False
    if site.send_sels:
        try:
            page.locator(", ".join(site.send_sels)).first.click(timeout=30_000 if attachments else 5_000)
            sent = True
        except PlaywrightTimeout:
            log.info("%s: send button not clickable, pressing Enter instead", site.key)
    if not sent:
        page.keyboard.press("Enter")

    # 5. wait for the answer to finish, then read it
    def read_state() -> Tuple[str, bool]:
        generating = _generating(page, site)
        for sel in site.reply_sels:                  # the first candidate that GREW holds the new answer
            loc = page.locator(sel)
            n = loc.count()
            if n > before[sel]:
                return loc.nth(n - 1).inner_text(), generating
        return "", generating

    return wait_until_done(read_state, timeout_s=timeout_s, stable_s=site.stable_s,
                           first_text_timeout_s=FIRST_TEXT_TIMEOUT_S).strip()


# --------------------------------------------------- Claude usage counter
def _load_usage() -> Dict[str, int]:
    try:
        return json.loads(USAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _claude_calls_today() -> int:
    return int(_load_usage().get(date.today().isoformat(), 0))


def _count_claude_call() -> None:
    today = date.today().isoformat()
    usage = {today: _claude_calls_today() + 1}      # keeping only today's count keeps the file tiny
    try:
        PROFILE_ROOT.mkdir(parents=True, exist_ok=True)
        USAGE_FILE.write_text(json.dumps(usage), encoding="utf-8")
    except OSError as e:
        log.warning("Couldn't save Claude usage counter: %s", e)


# -------------------------------------------------- the public ask_* tools
_LAST: Dict[str, Optional[str]] = {"provider": None}      # who answered last (for follow-ups)


def _ask_site(site: Site, prompt: str, new_chat: bool, timeout_s: float,
              attachments: Sequence[Path] = ()) -> str:
    if site.key == "claude" and _claude_calls_today() >= CLAUDE_DAILY_LIMIT:
        raise DailyLimitReached(f"Claude budget for today is used up ({CLAUDE_DAILY_LIMIT} questions).")
    try:
        answer = _WORKER.run(_ask, site, prompt, new_chat, timeout_s, tuple(Path(p) for p in attachments))
    except PlaywrightError as e:                # normalise: callers only need to catch WebAIError
        raise WebAIError(f"{site.key}: {e}") from e
    if site.key == "claude":
        _count_claude_call()
    _LAST["provider"] = site.key
    return answer


def ask_chatgpt(prompt: str, new_chat: bool = True, timeout_s: float = DEFAULT_TIMEOUT_S,
                attachments: Sequence[Path] = ()) -> str:
    """Ask ChatGPT in your logged-in session and return the finished answer text."""
    return _ask_site(CHATGPT, prompt, new_chat, timeout_s, attachments)


def ask_deepseek(prompt: str, new_chat: bool = True, timeout_s: float = DEFAULT_TIMEOUT_S,
                 attachments: Sequence[Path] = ()) -> str:
    return _ask_site(DEEPSEEK, prompt, new_chat, timeout_s, attachments)


def ask_gemini(prompt: str, new_chat: bool = True, timeout_s: float = DEFAULT_TIMEOUT_S,
               attachments: Sequence[Path] = ()) -> str:
    return _ask_site(GEMINI, prompt, new_chat, timeout_s, attachments)


def ask_claude(prompt: str, new_chat: bool = True, timeout_s: float = DEFAULT_TIMEOUT_S,
               attachments: Sequence[Path] = ()) -> str:
    """Last resort: refuses once today's budget (CLAUDE_DAILY_LIMIT) is used up."""
    return _ask_site(CLAUDE, prompt, new_chat, timeout_s, attachments)


def ask_followup(prompt: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> Tuple[str, str]:
    """Continue the SAME chat with whoever answered last. Returns (provider, answer)."""
    key = _LAST["provider"]
    if key is None:
        raise WebAIError("There's no earlier web AI conversation to follow up on.")
    return key, _ask_site(SITES[key], prompt, False, timeout_s)


# --------------------------------------------------------- fallback chain
ASKERS: Dict[str, Callable[..., str]] = {
    "chatgpt": ask_chatgpt,
    "deepseek": ask_deepseek,
    "gemini": ask_gemini,
    "claude": ask_claude,
}
DEFAULT_ORDER: Sequence[str] = ("gemini", "deepseek", "chatgpt", "claude")   # Claude stays last (it has a daily limit)

_COOLDOWN: Dict[str, float] = {}


def reset_cooldowns() -> None:
    _COOLDOWN.clear()


def _cooling(name: str) -> bool:
    return time.time() < _COOLDOWN.get(name, 0.0)


def ask_with_fallback(
    prompt: str,
    order: Sequence[str] = DEFAULT_ORDER,
    allow_claude: bool = True,
    attachments: Sequence[Path] = (),
    **kwargs,
) -> Tuple[str, str]:
    """
    Try each provider in turn; returns (provider_name, answer). Claude is always moved to the end.
    Providers that failed in the last 10 minutes are skipped (unless nothing else is left), and
    when an attachment is an image, providers that can't see images are skipped.
    """
    names = [n for n in order if n != "claude"]
    if allow_claude and "claude" in order:
        names.append("claude")
    if any(Path(p).suffix.lower() in IMAGE_EXTS for p in attachments):
        names = [n for n in names if n in SITES and SITES[n].supports_images]
    ready = [n for n in names if not _cooling(n)]
    skipped = [n for n in names if n not in ready]
    errors: List[str] = [f"{n}: skipped (failed recently)" for n in skipped] if ready else []
    for name in (ready or names):
        asker = ASKERS.get(name)
        if asker is None:
            errors.append(f"{name}: unknown provider")
            continue
        try:
            log.info("Trying %s ...", name)
            call_kwargs = dict(kwargs)
            if attachments:
                call_kwargs["attachments"] = attachments
            return name, asker(prompt, **call_kwargs)
        except DailyLimitReached as e:
            errors.append(f"{name}: {e}")
        except Exception as e:                   # any failure -> next provider, and rest this one
            log.warning("%s failed: %s", name, e)
            _COOLDOWN[name] = time.time() + COOLDOWN_S
            errors.append(f"{name}: {e}")
    raise AllProvidersFailed("; ".join(errors) or "No providers to try.")


# ----------------------------------------------------------- health check
def check_site(key: str) -> Tuple[bool, str]:
    """Send a tiny test question and report what worked. Used by `--check`."""
    site = SITES[key]
    try:
        answer = _ask_site(site, "Reply with exactly the single word: PONG", True, 60.0)
    except NotLoggedInError as e:
        return False, f"chat box not found (logged out, or the input selector changed). {e}"
    except ReplyTimeout as e:
        return False, f"the prompt was sent but no reply could be read. {e}"
    except WebAIError as e:
        return False, str(e)
    if "PONG" in answer.upper():
        return True, "works"
    return False, f"replied, but not as expected: {answer[:60]!r}"


# ------------------------------------------------------------------- CLI
def _open_for_login(site_key: str, pause_inspector: bool = False) -> None:
    """Open a window on the saved profile so you can log in by hand (or pick selectors)."""
    site = SITES[site_key]
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    if BROWSER_TYPE in REAL_BROWSERS:
        if _cdp_up():
            print(f"Jarvis's {BROWSER_TYPE} is already open. Close ALL of its windows first, then run this again.")
            return
        if pause_inspector:                      # the Inspector needs a Playwright-launched browser
            channel = "msedge" if BROWSER_TYPE == "msedge" else "chrome"
            with sync_playwright() as pw:
                ctx = pw.chromium.launch_persistent_context(
                    str(PROFILE_DIR), channel=channel, headless=False,
                    viewport={"width": 1280, "height": 900},
                    ignore_default_args=["--enable-automation"],
                    args=["--disable-blink-features=AutomationControlled"],
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(site.url)
                print("Playwright Inspector is open: use 'Pick locator' to copy selectors. Click Resume when done.")
                page.pause()
                ctx.close()
            return
        proc = _spawn_browser(site.url, debug_port=None)      # a completely normal browser window
        print(f"A normal {BROWSER_TYPE} window opened on Jarvis's profile.\n"
              f"Log in to {site.label} there, then CLOSE the window (all of it) to save the login.")
        proc.wait()
        print("Done. Run:  python brain/web_ai_tools.py --check")
        return

    with sync_playwright() as pw:                # Firefox (Playwright build)
        ctx = getattr(pw, BROWSER_TYPE).launch_persistent_context(
            str(PROFILE_DIR), headless=False, viewport={"width": 1280, "height": 900}
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(site.url)
        if pause_inspector:
            print("Playwright Inspector is open: use 'Pick locator' to copy selectors. Click Resume when done.")
            page.pause()
        else:
            input(f"Log in to {site.label} in the browser window, then press Enter here to save and close... ")
        ctx.close()


def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    ap = argparse.ArgumentParser(description="Web AI helpers")
    ap.add_argument("--login", choices=sorted(SITES), help="open a window to log in once")
    ap.add_argument("--inspect", choices=sorted(SITES), help="open the Playwright Inspector to pick selectors")
    ap.add_argument("--check", nargs="?", const="all", metavar="SITE",
                    help="test one site, or all except Claude (to save its message limit)")
    ap.add_argument("--ask", nargs=2, metavar=("SITE", "PROMPT"), help="ask one site")
    ap.add_argument("--chain", metavar="PROMPT", help="ask using the fallback chain")
    args = ap.parse_args()
    if args.login:
        _open_for_login(args.login)
    elif args.inspect:
        _open_for_login(args.inspect, pause_inspector=True)
    elif args.check:
        reset_cooldowns()
        keys = [k for k in DEFAULT_ORDER if k != "claude"] if args.check == "all" else [args.check]
        print()
        for key in keys:
            if key not in SITES:
                print(f"  ?  {key}: unknown site")
                continue
            ok, message = check_site(key)
            print(f"  {'OK ' if ok else 'BAD'}  {SITES[key].label:<9} {message}")
        print(f"\nScreenshots of any broken page are in {DEBUG_DIR}")
    elif args.ask:
        site, prompt = args.ask
        print(ASKERS[site](prompt))
    elif args.chain:
        provider, answer = ask_with_fallback(args.chain)
        print(f"[{provider}]\n{answer}")
    else:
        ap.print_help()


if __name__ == "__main__":
    _main()