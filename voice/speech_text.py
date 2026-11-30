"""speech_text.py - turns on-screen replies into what should be SPOKEN: no paths, sizes, dates, URLs or lists."""
import re

_URL = re.compile(r"https?://(?:www\.)?([^/\s]+)\S*")
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)[^\s\"'<>|?*]*[^\s\"'<>|?*.,;:!?)]")   # shortcut: paths with spaces stop at the space
_CONFIRM = re.compile(r"Is this the one, ma'am\?\s*(?P<path>.+?)\s*\((?P<info>[^)]*)\)\.?\s*Shall I open it\?", re.I | re.S)
_ASIDE = re.compile(r"\s*\((?:yes\s*/\s*no|\d+\s+of\s+\d+|[^)]*(?:\b[KMG]?B\b|modified|folder)[^)]*)\)", re.I)
_LIST_ITEM = re.compile(r"^\s*\d+\.\s", re.M)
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


def to_speech(text: str) -> str:
    text = text or ""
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