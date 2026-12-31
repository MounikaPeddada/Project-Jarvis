"""speech_text.py - turns on-screen replies into what should be SPOKEN: no paths, sizes, dates, URLs or lists."""
import re

_URL = re.compile(r"https?://(?:www\.)?([^/\s]+)\S*")
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)[^\s\"'<>|?*]*[^\s\"'<>|?*.,;:!?)]")   # shortcut: paths with spaces stop at the space
_CONFIRM = re.compile(r"Is this the one, ma'am\?\s*(?P<path>.+?)\s*\((?P<info>[^)]*)\)\.?\s*Shall I open it\?", re.I | re.S)
_ASIDE = re.compile(r"\s*\((?:yes\s*/\s*no|\d+\s+of\s+\d+|[^)]*(?:\b[KMG]?B\b|modified|folder)[^)]*)\)", re.I)
_LIST_ITEM = re.compile(r"^\s*\d+\.\s", re.M)
_DIR_HEAD = re.compile(r"^\W*📂\s*(?P<path>.+?)\s*\((?P<n>\d+)\s+items?\)", re.M)
_DIR_DIR = re.compile(r"^\s*📁\s*(?P<name>.+?)/?\s*$", re.M)
_DIR_FILE = re.compile(r"^\s*📄\s*(?P<name>.+?)\s*(?:\(\s*[\d.,]+\s*[KMGT]?B\s*\))?\s*$", re.M)
_JUNK = re.compile(r"^(?:~\$|\.)|^(?:desktop\.ini|thumbs\.db)$|\.(?:tmp|bak)$", re.I)     # temp and system files nobody wants read out
_NOTION_HEAD = re.compile(r"^\W*📝\s*(?P<page>[A-Za-z]+)\s*[—-]\s*(?P<n>\d+)\s+pending", re.M)
_NOTION_TASK = re.compile(r"^\s*☐\s*(?P<t>.+?)\s*$", re.M)
_PRETTY = {"deepseek": "DeepSeek", "chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude"}
_ANY_TAG = re.compile(r"^\s*\[(deepseek|chatgpt|gemini|claude)\]", re.M | re.I)
_SAVED_NOTE = re.compile(r"\n?\(\s*(?:Full answer|Also saved)[^)]*\)", re.I)
SHORT_ANSWER = 200                 # an answer this short, with no code or lists, is simply read out
_PROVIDER_TAG = re.compile(r"^\s*\[(?:deepseek|chatgpt|gemini|claude)\]\s*", re.I)
_CODE_BLOCK = re.compile(r"```.*?(?:```|$)", re.S)
_CITE = re.compile(r"\[cite:[^\]]*\]|\[\d+(?:,\s*\d+)*\]")
_FILE_CHIP = re.compile(r"\b[\w\-]+\.(?:png|jpe?g|webp|gif|pdf)\b\.{0,3}", re.I)   # "screen_2026....png" attachment labels
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
MAX_CHARS = 300                  # longer replies are summarised for speech; the full text stays on screen
WEB_SENTENCES = 2                # a web AI answer: only the first sentences are spoken
ON_SCREEN = " The full answer is on your screen, ma'am."


def _friendly(name: str) -> str:
    """'Paystub_202609.pdf' -> 'Paystub': drop the extension and stop at the first underscore."""
    stem = re.sub(r"\.\w{1,5}$", "", name)
    return stem.split("_")[0].replace("-", " ").strip() or stem


def _last_part(path: str) -> str:
    return [p for p in re.split(r"[\\/]+", path) if p][-1]


def _path_words(m: "re.Match") -> str:
    parts = [p for p in re.split(r"[\\/]+", m.group(0)) if p]
    if len(parts) == 1:                                    # "D:" alone
        return f"the {parts[0].rstrip(':')} drive"
    name = _friendly(parts[-1])
    return f"the {name}" if re.search(r"\.\w{1,5}$", parts[-1]) else f"the {name} folder"


def _shorten(text: str, max_sentences: int, max_chars: int):
    """(spoken text, was it cut?) - whole sentences only, up to max_sentences and max_chars."""
    out = ""
    for i, sentence in enumerate(_SENTENCE.split(text)):
        candidate = f"{out} {sentence}".strip()
        if i >= max_sentences or (out and len(candidate) > max_chars):
            return out, True
        out = candidate
    if len(out) > max_chars:                                      # one very long sentence
        return out[:max_chars].rsplit(" ", 1)[0] + ".", True
    return out, False


def _list_name(name: str) -> str:
    """'jarvis_memory.zip' -> 'jarvis memory', 'Paystub_202609.pdf' -> 'Paystub' (long numbers are dropped)."""
    stem = re.sub(r"\.\w{1,5}$", "", name)
    words = [w for w in re.split(r"[_\s]+", stem) if w and not re.fullmatch(r"\d{3,}", w)]
    return " ".join(words) or stem


def _join(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _folder_listing(text: str):
    """'📂 C:\\Users\\Intel\\Downloads (13 items) ...' -> a short spoken summary, or None if this isn't a listing."""
    head = _DIR_HEAD.search(text)
    if not head:
        return None
    where = _last_part(head["path"])
    where = f"the {where[:-1]} drive" if where.endswith(":") else where
    n = int(head["n"])
    if n == 0:
        return f"{where} is empty, ma'am."
    dirs = [m["name"].strip() for m in _DIR_DIR.finditer(text)]
    files = [m["name"].strip() for m in _DIR_FILE.finditer(text)]
    junk = [x for x in dirs + files if _JUNK.search(x)]
    dirs = [_list_name(d) for d in dirs if not _JUNK.search(d)]
    files = [_list_name(f) for f in files if not _JUNK.search(f)]
    out = f"{where[0].upper() + where[1:]} has {n} item{'s' if n != 1 else ''}, ma'am."
    if dirs:
        label = "Folder" if len(dirs) == 1 else "Folders"
        out += f" {label}: " + (_join(dirs) if len(dirs) <= 5 else f"{', '.join(dirs[:4])}, and {len(dirs) - 4} more") + "."
    if files:
        out += " Files include " + (_join(files) if len(files) <= 3 else f"{', '.join(files[:3])}, and {len(files) - 3} more") + "."
    if junk:
        out += " Plus a few temporary files."
    return out + " The full list is on your screen."


def _notion_summary(text: str):
    """'📝 November — 5 pending ...' -> a short spoken summary, or None."""
    head = _NOTION_HEAD.search(text)
    if not head:
        return None
    tasks = [m["t"] for m in _NOTION_TASK.finditer(text)]
    n = int(head["n"])
    out = f"You have {n} pending task{'s' if n != 1 else ''} on your {head['page']} page, ma'am."
    if tasks:
        shown = tasks if len(tasks) <= 4 else tasks[-4:]                     # the newest ones are at the bottom of the page
        out += (" It is: " if len(shown) == 1 else " They are: " if len(tasks) <= 4 else " The latest are: ") + _join(shown) + "."
    return out + " The full list is on your screen."


def _web_answer_speech(text: str, tags: list):
    """An answer from another AI: read it only if it is short and plain; otherwise just say it is on the screen."""
    names = list(dict.fromkeys(_PRETTY[t.lower()] for t in tags))
    if len(tags) == 1:
        body = _SAVED_NOTE.sub("", _PROVIDER_TAG.sub("", text, count=1)).strip()
        plain = " ".join(body.split())
        if plain and len(plain) <= SHORT_ANSWER and "```" not in body and body.count("\n") <= 2:
            return to_speech(plain)
        return f"I'm displaying {names[0]}'s answer on your screen, ma'am."
    return f"I'm displaying the answers from {_join(names)} on your screen, ma'am."


def to_speech(text: str) -> str:
    text = text or ""
    if tags := _ANY_TAG.findall(text):
        return _web_answer_speech(text, tags)
    notion = _notion_summary(text)
    if notion:
        return notion
    listing = _folder_listing(text)
    if listing:
        return listing
    n = len(_LIST_ITEM.findall(text))
    if n >= 2 and re.search(r"\bsay 'open", text, re.I):          # a list of matches: never read it out
        return f"I found {n} matches, ma'am. They're on the screen. Say open and a number."
    if m := _CONFIRM.search(text):                                 # "Is this the one? <path> (size, date). Shall I open it?"
        name = _friendly(_last_part(m["path"]))
        kind = " folder" if "folder" in m["info"].lower() else ""
        return f"Shall I open the {name}{kind}, ma'am?"
    web = bool(_PROVIDER_TAG.match(text))                          # "[gemini] ..." = an answer from a web AI
    had_code = "```" in text
    text = _PROVIDER_TAG.sub("", text)
    text = _CODE_BLOCK.sub(" ", text)                              # code is for reading, never for speaking
    text = _CITE.sub("", text)
    if web:
        text = _FILE_CHIP.sub("", text)
    text = _ASIDE.sub("", text)                                    # "(yes / no)", "(130 KB, modified Nov 28)"
    text = _URL.sub(r"\1", text)
    text = _PATH.sub(_path_words, text)
    text = re.sub(r"[❌✅⚠️*`#]", "", text)
    text = " ".join(text.split())                                  # newlines and double spaces -> single spaces
    spoken, cut = _shorten(text, WEB_SENTENCES if web else 99, MAX_CHARS)
    return spoken + (ON_SCREEN if (cut or had_code) and spoken else "")
