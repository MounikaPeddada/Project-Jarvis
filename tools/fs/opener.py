"""
opener.py - opens a file with its normal app, but ONLY if it is a safe kind of file.

Three layers, checked in this order:
  1. NEVER_OPEN   programs, installers, shortcuts, macro documents, disk images ...
                  refused no matter what (even if you add an app for them in OPEN_WITH).
  2. SCRIPT_EXTS  .py, .js, .sh ...  a double-click would RUN them, so they are refused
                  unless you map that extension to an editor in jarvis_config.OPEN_WITH.
  3. Allow-list   only documents, images, audio, video and archives open by default.
                  Anything unknown is refused (safer than trying to list every bad type).
Every check runs on the RESOLVED path, so a shortcut named photo.png that points at an .exe
is judged by the .exe. Protected locations and secret-looking files are refused too.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import jarvis_config as config
from tools.fs import focus, safety
from tools.fs.safety import PathError, Zone

logger = logging.getLogger(__name__)

NEVER_OPEN = {
    # programs and installers
    ".exe", ".com", ".scr", ".pif", ".msi", ".msp", ".mst", ".appx", ".msix",
    ".appxbundle", ".msixbundle", ".application", ".appref-ms", ".gadget", ".jar",
    # shell and scripting hosts
    ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".ps1xml", ".vbs", ".vbe", ".wsf", ".wsh",
    ".jse", ".hta", ".reg", ".inf", ".scf", ".msc", ".cpl", ".diagcab",
    # libraries and drivers
    ".dll", ".sys", ".drv", ".ocx",
    # shortcuts and links that can launch things
    ".lnk", ".url", ".website", ".settingcontent-ms", ".library-ms", ".chm",
    # macro-enabled Office files
    ".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppam", ".sldm",
    # disk images
    ".iso", ".img", ".vhd", ".vhdx",
}

SCRIPT_EXTS = {".py", ".pyw", ".js", ".mjs", ".cjs", ".sh", ".rb", ".pl", ".php", ".lua"}

SAFE_OPEN = {
    # documents
    ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".ppt", ".pptx", ".odp",
    ".xls", ".xlsx", ".ods", ".csv", ".tsv", ".json", ".log", ".epub",
    # images
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic",
    # audio / video
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".mp4", ".mkv", ".avi", ".mov",
    ".wmv", ".webm",
    # archives (they only open in an archive viewer)
    ".zip", ".7z", ".rar",
}

_UNSAFE_DISPLAY = {ord(c): "?" for c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f"}
_UNSAFE_DISPLAY.update({i: "?" for i in range(32)})


def display_name(path) -> str:
    """Path text that is safe to show: hides right-to-left tricks like 'invoice_fdp.exe'."""
    return str(path).translate(_UNSAFE_DISPLAY)


def _open_with() -> dict:
    mapping = getattr(config, "OPEN_WITH", {}) or {}
    return {k.lower(): str(v) for k, v in mapping.items()}


def _extra_ext() -> set:
    return {e.lower() for e in (getattr(config, "EXTRA_OPEN_EXTENSIONS", set()) or set())}


def check_openable(p: Path) -> Optional[str]:
    """Return None if p may be opened, otherwise the reason it may not."""
    if safety.classify(p) == Zone.BLOCKED:
        return "That location is protected, so I won't open it."
    if not p.exists():
        return f"I can't find {display_name(p)}."
    if p.is_dir():
        return None                                    # opens in Explorer, harmless
    suffixes = [s.lower() for s in p.suffixes]
    bad = [s for s in suffixes if s in NEVER_OPEN]
    if bad:
        return (f"I never open program, installer, shortcut or script-host files ({bad[0]}), "
                "so I won't open that one.")
    ext = p.suffix.lower()
    app = _open_with().get(ext)
    if ext in SCRIPT_EXTS:
        if app and Path(app).exists():
            return None
        return (f"A {ext} file would run as code if I opened it normally, so I won't. "
                "(Map it to an editor in OPEN_WITH if you want it to open for editing.)")
    if ext in SAFE_OPEN or ext in _extra_ext() or (app and Path(app).exists()):
        return None
    return (f"I only open documents, images, audio, video and archives by default "
            f"('{ext or 'no extension'}' isn't on that list).")


def _launch(p: Path) -> None:
    """Hand the file to the OS. (Replaced in tests so nothing really opens.)"""
    app = _open_with().get(p.suffix.lower())
    if app and Path(app).exists():
        subprocess.Popen([app, str(p)])                # list form: no shell, no injection
    elif os.name == "nt":
        os.startfile(str(p))                           # noqa: S606 - checked by check_openable above
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


def open_path(path_text: str) -> str:
    """Open a file or folder after every safety check. Returns a message for the user."""
    try:
        p = safety.resolve_path(path_text)
    except PathError as e:
        return f"❌ {e}"
    focus.note(p)
    reason = check_openable(p)
    if reason:
        return f"❌ {reason}"
    try:
        _launch(p)
    except OSError as e:
        return f"❌ Windows couldn't open that: {e}"
    logger.info("Opened %s", display_name(p))
    kind = "folder" if p.is_dir() else "file"
    return f"✅ Opening the {kind} {display_name(p)}"


def open_file(path: str) -> str:
    """Tool: open a file or folder by path (aliases like downloads/x.pdf work)."""
    return open_path(path)
