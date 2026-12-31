"""
web_actions.py - what Jarvis DOES with web search and the web AIs.

  search_web(q)        local search first: DuckDuckGo -> read pages -> local model answers with citations.
                       If the sources can't answer, Jarvis offers to ask DeepSeek/ChatGPT/Gemini instead.
  ask_ai(prompt)       ask a web AI (one you name, or the fallback chain), then shorten long answers
  followup(prompt)     continue the same chat with the AI that answered last
  ask_about_file(...)  "summarise report.pdf with deepseek" (always asks before anything leaves your PC)
  debug_screen(...)    capture the screen after a countdown and have a vision-capable AI find the bug
  open_site(name)      open a website ("youtube", "github.com") in your normal browser
  play_youtube(q)      open the first YouTube video for q (or just the results page) in your normal browser

Privacy rule: nothing about your files or screen is ever sent without a yes, and the question names
the cloud service. Secret-looking files and protected folders are refused outright, and so are files
whose TEXT looks like it contains keys, tokens or passwords.
"""
from __future__ import annotations

import logging
import re
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus, urlparse
from typing import Callable, List, Optional, Sequence, Tuple

import jarvis_config as config
from tools.fs import action_log, focus, safety
from tools.fs.confirm import confirm_manager
from tools.fs.opener import display_name
from tools.fs.safety import Zone

logger = logging.getLogger(__name__)

SETUP_MSG = ("Web AI isn't set up yet, ma'am. Run: python -m pip install playwright  then  "
             "python -m playwright install firefox  then  python brain/web_ai_tools.py --login deepseek")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
NO_IMAGE_PROVIDERS = {"deepseek"}          # its web chat reads text out of images but cannot "see" them
DEFAULT_TEXT_EXTENSIONS = {".txt", ".md", ".py", ".json", ".csv", ".cs", ".java", ".cpp",
                           ".js", ".html", ".css", ".yml", ".yaml", ".toml", ".log"}

# Things that should never be uploaded even from an ordinary-looking file.
_SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bsk-[A-Za-z0-9_\-]{20,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{30,}"
    r"|\b(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*\S{6,}",
    re.I,
)


class SetupNeeded(Exception):
    pass


def _cfg(name: str, default):
    return getattr(config, name, default)


def _web():
    """The Playwright module, imported only when needed (it is slow to import and may not be installed)."""
    try:
        from brain import web_ai_tools as w
    except ImportError as e:
        if getattr(e, "name", "") and not str(e.name).startswith("playwright"):
            raise                                 # a real bug in web_ai_tools: don't hide it as "not set up"
        raise SetupNeeded(SETUP_MSG) from e
    return w


def _llm(llm: Optional[Callable]) -> Callable:
    if llm is not None:
        return llm
    from brain.brain import call_llm
    return call_llm


def _label(provider: Optional[str]) -> str:
    names = {"deepseek": "DeepSeek", "chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude"}
    return names.get(provider or "", "Gemini (or DeepSeek/ChatGPT if it's unavailable)")


# --------------------------------------------------------- presenting answers
def _save_answer(provider: str, question: str, answer: str) -> Optional[Path]:
    try:
        folder = config.SANDBOX / "web_answers"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}_{provider}.md"
        heading = " ".join(question.split())[:200]          # one short line, never a whole prompt
        path.write_text(f"# {heading}\n\n_Answered by {provider}_\n\n{answer}\n", encoding="utf-8")
        action_log.notify("create", None, str(path))      # makes "read it" work and keeps the index current
        return path
    except OSError as e:
        logger.warning("Couldn't save the full answer: %s", e)
        return None


def _shorten(answer: str, question: str, llm: Optional[Callable]) -> str:
    prompt = (f"Question: {question[:300]}\n\nAnswer to condense:\n{answer[:3500]}\n\n"
              "Write 2 or 3 plain sentences for ma'am that keep the key points. No code blocks, no markdown.")
    try:
        text = _llm(llm)(prompt, system="You are Jarvis, a polite British butler. Address the user as ma'am.",
                         temperature=0.3, max_tokens=180).strip()
        if len(text) > 20:
            return text
    except Exception as e:
        logger.info("Local summary failed (%s); trimming instead", e)
    return answer[:600].rsplit(" ", 1)[0] + "…"


def present_answer(provider: str, answer: str, question: str, llm: Optional[Callable] = None) -> str:
    """Answers are shown whole (long ones are also saved to a file). Set WEB_SUMMARISE = True in the config to have
    the local model summarise long ones instead.
    `question` should be a SHORT title, never a prompt that contains a file's text."""
    if len(answer) <= _cfg("WEB_SHORTEN_OVER", 900):
        return f"[{provider}] {answer}"
    path = _save_answer(provider, question, answer)
    if not _cfg("WEB_SUMMARISE", False):               # default: show the whole answer; speech says it is on the screen
        return f"[{provider}] {answer}" + (f"\n(Also saved to {display_name(path)}.)" if path else "")
    summary = _shorten(answer, question, llm)
    note = f"\n(Full answer saved to {display_name(path)}. Say 'read it' to see all of it.)" if path else ""
    return f"[{provider}] {summary}{note}"


# ------------------------------------------------------------- asking AIs
def ask_ai(prompt: str, provider: Optional[str] = None, attachments: Sequence[Path] = (),
           llm: Optional[Callable] = None, title: Optional[str] = None) -> str:
    """Ask a named web AI, or the whole chain (DeepSeek -> ChatGPT -> Gemini -> Claude last)."""
    try:
        w = _web()
    except SetupNeeded as e:
        return str(e)
    if provider and provider not in w.ASKERS:
        return f"❌ I don't know a web AI called '{provider}', ma'am."
    images = any(Path(p).suffix.lower() in IMAGE_EXTS for p in attachments)
    if provider and images and not w.SITES[provider].supports_images:
        return (f"❌ {_label(provider)}'s chat can't look at images. Try ChatGPT, Gemini or Claude, "
                "or leave the provider out and I'll pick one that can.")
    print(f"Jarvis: asking {_label(provider)}, this can take a minute...", flush=True)
    try:
        if provider:
            kwargs = {"attachments": list(attachments)} if attachments else {}
            name, answer = provider, w.ASKERS[provider](prompt, timeout_s=90, **kwargs)
        else:
            name, answer = w.ask_with_fallback(prompt, timeout_s=90, attachments=list(attachments))
    except w.WebAIError as e:
        return f"❌ Web AI failed: {e}"
    except ValueError as e:                       # e.g. empty prompt
        return f"❌ {e}"
    return present_answer(name, answer, title or prompt[:200], llm)


def followup(prompt: str, llm: Optional[Callable] = None) -> str:
    """Continue the same chat with whoever answered last."""
    try:
        w = _web()
    except SetupNeeded as e:
        return str(e)
    print("Jarvis: following up in the same chat...", flush=True)
    try:
        name, answer = w.ask_followup(prompt, timeout_s=90)
    except w.WebAIError as e:
        return f"❌ {e}"
    return present_answer(name, answer, prompt[:200], llm)


# ------------------------------------------------------------- web search
def _offer_escalation(query: str, reason: str, llm: Optional[Callable]) -> str:
    if _cfg("WEB_AUTO_ESCALATE", False):
        return ask_ai(query, llm=llm)
    return confirm_manager.add(
        "ask DeepSeek instead",
        lambda: ask_ai(query, llm=llm),
        question=(f"I couldn't settle that from the web alone, ma'am ({reason}). "
                  "Shall I ask DeepSeek instead? It may fall back to ChatGPT or Gemini."),
    )


def search_web(query: str, llm: Optional[Callable] = None, answerer: Optional[Callable] = None) -> str:
    """Search the web myself and answer from what I read; offer a bigger AI if that isn't enough."""
    try:
        from brain import web_search as ws
    except ImportError as e:
        return f"❌ Web search needs a library that isn't installed: {e}. Run: pip install requests beautifulsoup4 ddgs"
    print("Jarvis: searching the web...", flush=True)
    wa = (answerer or ws.answer_from_web)(query, llm=llm)
    if wa.answer:
        return ws.format_answer(wa)

    if wa.error and ("Missing ddgs" in wa.error or "isn't installed" in wa.error):
        return f"❌ {wa.error}"
    if getattr(wa, "setup_needed", False):
        return f"❌ {wa.error}"

    reason = wa.error or "the pages I read didn't answer it"
    return _offer_escalation(query, reason, llm)


# ------------------------------------------------------- questions about files
_INSTRUCTIONS = {
    "summarize": "Summarize this in 3 short sentences.",
    "summarise": "Summarize this in 3 short sentences.",
    "explain": "Explain briefly what this is and what it does.",
    "review": "Review this for mistakes and suggest concrete fixes. Be concise.",
    "check": "Check this for mistakes and suggest concrete fixes. Be concise.",
    "proofread": "Proofread this and list the corrections.",
    "debug": "Find the bugs in this code and suggest fixes. Be concise.",
}


def _read_pdf_text(path: Path, limit: int) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise ValueError("PDF reading needs pypdf. Run: python -m pip install pypdf") from e
    try:
        reader = PdfReader(str(path))
        if getattr(reader, "is_encrypted", False):
            raise ValueError("That PDF is encrypted, so I can't read it.")
        text = []
        for page in reader.pages:
            text.append(page.extract_text() or "")
            if sum(len(t) for t in text) > limit:
                break
        return "\n".join(text)
    except ValueError:
        raise
    except Exception as e:                        # pypdf's own errors (corrupt file, bad xref, ...)
        raise ValueError(f"I couldn't read that PDF: {e}") from e


def _size_text(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1024 ** 2 else f"{n / 1024 ** 2:.1f} MB"


def _target_path(target: str) -> Tuple[Optional[Path], bool, str]:
    """(path, guessed, error). 'it' means whatever we were just talking about."""
    if focus.is_pronoun_only(target):
        p = focus.current()
        if p is None:
            return None, False, ("I'm afraid I don't have a file in mind yet, ma'am. "
                                 "Tell me which one (or find it first).")
        return p, False, ""
    from tools.fs.archives import _locate
    return _locate(target)


def ask_about_file(target: str, verb: str = "summarize", provider: Optional[str] = None,
                   llm: Optional[Callable] = None) -> str:
    """Send a file's text (or an image) to a web AI, after asking. Refuses anything private."""
    path, guessed, err = _target_path(target)
    if err:
        return err
    if safety.classify(path) == Zone.BLOCKED or path.is_dir():
        return "❌ I won't send that anywhere: it's protected or it's a folder."
    ext = path.suffix.lower()
    limit = _cfg("WEB_FILE_INLINE_CHARS", 12000)
    text_exts = set(_cfg("TEXT_EXTENSIONS", DEFAULT_TEXT_EXTENSIONS))
    attachments: List[Path] = []
    body = ""
    try:
        size = path.stat().st_size
        if ext in IMAGE_EXTS:
            if size > 8 * 1024 * 1024:
                return "❌ That image is over 8 MB, too big to upload."
            attachments = [path]
        elif ext == ".pdf":
            body = _read_pdf_text(path, limit)
        elif ext in text_exts:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                body = f.read(limit + 1)
        else:
            return f"❌ I can send text files, PDFs and images to a web AI, but not '{ext or 'that kind of file'}'."
    except ValueError as e:
        return f"❌ {e}"
    except OSError as e:
        return f"❌ Couldn't read that file: {e}"
    if not attachments and not body.strip():
        return "❌ I couldn't find any text in that file to send."
    if body and _SECRET_RE.search(body):
        return "❌ That file looks like it contains a key, token or password, so I won't send it anywhere."

    if attachments and provider in NO_IMAGE_PROVIDERS:     # refuse BEFORE asking you to approve an upload
        return (f"❌ {_label(provider)}'s chat can't look at images. Try ChatGPT, Gemini or Claude, "
                "or leave the provider out and I'll pick one that can.")
    instruction = _INSTRUCTIONS.get(verb.lower(), _INSTRUCTIONS["summarize"])
    if attachments:
        prompt = f"{instruction} (The file is attached.)"
        what = f"this image ({_size_text(size)})"
    else:
        truncated = len(body) > limit
        body = body[:limit]
        prompt = f"{instruction}\n\nFile: {path.name}\n\n---\n{body}\n---" + (
            "\n(The file was cut off after the first part.)" if truncated else "")
        what = f"the first {len(body):,} characters of its text" if truncated else "its text"

    shown = str(path) if guessed else display_name(path)   # a fuzzy match: show the full path so you can check
    question = (f"Ma'am, this will send {what} from {shown} to "
                f"{_label(provider)} in the cloud. Shall I send it?")
    title = f"{verb} {path.name}"
    return confirm_manager.add(
        f"send {path.name} to {_label(provider)}",
        lambda: ask_ai(prompt, provider, attachments, llm, title=title),
        question=question,
    )


# ------------------------------------------------------------ screenshot debug
def capture_screen(delay: float = 5.0) -> Path:
    """Wait `delay` seconds (so you can switch windows), then save the primary monitor as a PNG."""
    import mss
    import mss.tools
    time.sleep(delay)
    folder = config.SANDBOX / "screens"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screen_{time.strftime('%Y%m%d-%H%M%S')}.png"
    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[1])
        try:
            from PIL import Image
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            img.thumbnail((1920, 1920))                  # smaller upload, still readable
            img.save(path, "PNG", optimize=True)
        except ImportError:
            mss.tools.to_png(shot.rgb, shot.size, output=str(path))
    return path


def debug_screen(provider: Optional[str] = None, capture: Optional[Callable] = None,
                 llm: Optional[Callable] = None) -> str:
    """Capture the screen (after asking) and have a vision-capable AI find the bug."""
    delay = _cfg("WEB_SCREENSHOT_DELAY", 5)
    capture = capture or capture_screen
    if provider in NO_IMAGE_PROVIDERS:
        return (f"❌ {_label(provider)}'s chat can't look at images. Try ChatGPT, Gemini or Claude, "
                "or leave it out and I'll pick one that can.")
        who = _label(provider) if provider else "Gemini (or ChatGPT/Claude if it's unavailable)"
    prompt = ("This is a screenshot of my screen. Find the bug or error shown, explain the cause in plain "
              "words, and give the fix. Keep it short.")

    def run() -> str:
        print(f"Jarvis: capturing your screen in {delay} seconds. Switch to the window with the problem...", flush=True)
        try:
            shot = capture(delay)
        except Exception as e:
            return f"❌ I couldn't capture the screen: {e}"
        try:
            return ask_ai(prompt, provider, [shot], llm, title="screen debug")
        finally:
            if not _cfg("WEB_KEEP_SCREENSHOTS", False):    # screenshots can show private things: don't keep them
                try:
                    Path(shot).unlink()
                except OSError:
                    pass

    return confirm_manager.add(
        "capture and upload your screen", run,
        question=(f"Ma'am, I'll capture your screen in {delay} seconds and upload it to {who}, a cloud "
                  "service. Switch to the window with the problem, and make sure nothing private is visible. "
                  "Shall I?"),
    )


# ------------------------------------------------------- open websites / YouTube
KNOWN_SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "gmail": "https://mail.google.com", "github": "https://github.com",
    "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com", "deepseek": "https://chat.deepseek.com",
    "leetcode": "https://leetcode.com", "hackerrank": "https://www.hackerrank.com",
    "linkedin": "https://www.linkedin.com", "whatsapp": "https://web.whatsapp.com",
    "notion": "https://www.notion.so", "stackoverflow": "https://stackoverflow.com",
}
# Only real domains: "notes.txt" must stay a FILE, so the ending has to be a known web TLD.
_DOMAIN_RE = re.compile(
    r"^(?:https?://)?(?:[a-z0-9-]+\.)+(?:com|org|net|in|io|ai|edu|dev|app|co|gov|ac)(?:/\S*)?$", re.I)
_YT_VIDEO_RE = re.compile(r'"videoRenderer":\{"videoId":"([\w-]{11})"')   # organic videos (skips Shorts and ads)

_LAST = {"query": None}      # what "play it" means: the last YouTube query


def resolve_site(name: str) -> Optional[str]:
    """A known name ("youtube") or a plain domain ("github.com") -> an http(s) URL; anything else -> None."""
    n = name.strip().strip("\"'").rstrip(".,!?")
    if n.lower() in KNOWN_SITES:
        return KNOWN_SITES[n.lower()]
    if _DOMAIN_RE.match(n):
        return n if n.lower().startswith(("http://", "https://")) else "https://" + n
    return None


def _open_url(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except webbrowser.Error as e:
        logger.warning("Couldn't open the browser: %s", e)
        return False


def _spoken_name(url: str) -> str:
    """'youtube' or 'github.com', never a full URL, so text-to-speech doesn't read out https://www..."""
    for name, known in KNOWN_SITES.items():
        if known == url:
            return name
    return (urlparse(url).hostname or url).removeprefix("www.")


def open_site(name: str) -> str:
    url = resolve_site(name)
    if url is None:
        return f"❌ I don't know a website called '{name}', ma'am."
    return f"Opening {_spoken_name(url)}, ma'am." if _open_url(url) else "❌ I couldn't open your browser, ma'am."


def _first_video_id(query: str) -> Optional[str]:
    from brain import web_search as ws                    # reuses its checked fetcher (public URLs only)
    _, html = ws.fetch_page("https://www.youtube.com/results?search_query=" + quote_plus(query))
    m = _YT_VIDEO_RE.search(html)
    return m.group(1) if m else None


def play_youtube(query: str, play: bool = True) -> str:
    """Open the first YouTube video for `query` in your normal (logged-in) browser.
    play=False, or any trouble finding a video, opens the results page instead."""
    query = " ".join((query or "").split())[:150]
    if not query:
        return "❌ What should I look up on YouTube, ma'am?"
    url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
    _LAST["query"] = query
    played = False
    if play:
        try:
            vid = _first_video_id(query)      # shortcut: scrapes YouTube's page; falls back to results if it changes
            if vid:
                url, played = f"https://www.youtube.com/watch?v={vid}", True
        except Exception as e:
            logger.info("YouTube lookup failed (%s); opening the results page", e)
    if not _open_url(url):
        return "❌ I couldn't open your browser, ma'am."
    if played:
        return f"Playing {query}, ma'am."
    if play:
        return f"I couldn't start it directly, ma'am, so I've opened the YouTube results for {query}."
    return f"Here are the YouTube results for {query}, ma'am."


def play_last() -> str:
    """\"play it\" / \"play that again\": replay the last YouTube query."""
    if not _LAST["query"]:
        return "What shall I play, ma'am?"
    return play_youtube(_LAST["query"])