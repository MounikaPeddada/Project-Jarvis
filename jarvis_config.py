"""
jarvis_config.py - central settings for Jarvis's file tools.

Edit the lists below to change what Jarvis may read or change.

Zones
  sandbox     Jarvis may create, edit, move and delete here (deletes still ask first).
  user zones  Jarvis may read freely; ANY change asks for your confirmation.
  protected   Jarvis never touches these (system folders, its own code, secrets).
  everything else on the PC is read-only.
"""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
SANDBOX = PROJECT_ROOT / "sandbox"
TRASH_DIR = PROJECT_ROOT / "jarvis_trash"
HOME = Path.home()

SANDBOX.mkdir(parents=True, exist_ok=True)


def _first_existing(*candidates: Path) -> Path:
    """Return the first folder that exists (handles OneDrive-redirected folders)."""
    for c in candidates:
        if c.exists():
            return c
    return candidates[-1]


# 1. Standard Friendly Names
FOLDER_ALIASES = {
    "desktop": _first_existing(HOME / "OneDrive" / "Desktop", HOME / "Desktop"),
    "documents": _first_existing(HOME / "OneDrive" / "Documents", HOME / "Documents"),
    "downloads": HOME / "Downloads",
    "pictures": _first_existing(HOME / "OneDrive" / "Pictures", HOME / "Pictures"),
    "videos": HOME / "Videos",
    "music": HOME / "Music",
    "sandbox": SANDBOX,
}

# 2. Your own named places
CUSTOM_PLACES = {
    "shuri": Path("D:/Build with Shuri"),
    "backups": Path("D:/Backups"),
    "ipl": Path("D:/ipl"),
    "demolearn": Path("D:/demolearn"),
    "demoipl": Path("D:/demoipl"),
    "jarvis": Path("D:/Jarvis"),
    "git": Path("D:/Git"),
}

# Merge custom places into the main aliases
FOLDER_ALIASES.update(CUSTOM_PLACES)

# 3. Synonyms for standard folders
SYNONYMS = {
    "download": "downloads", "dl": "downloads", "dls": "downloads",
    "doc": "documents", "docs": "documents", "document": "documents",
    "pic": "pictures", "pics": "pictures", "picture": "pictures", "photos": "pictures", "photo": "pictures",
    "video": "videos", "movies": "videos", "movie": "videos",
    "song": "music", "songs": "music", "audio": "music",
}

# Zone B: readable, changes need your confirmation.
USER_ROOTS = [
    FOLDER_ALIASES["desktop"],
    FOLDER_ALIASES["documents"],
    FOLDER_ALIASES["downloads"],
    FOLDER_ALIASES["pictures"],
    FOLDER_ALIASES["videos"],
    FOLDER_ALIASES["music"],
    Path("D:/"),  # remove this line if you don't want Jarvis near the D: drive
]
# ✅ Add all custom D: folders to the allowed USER_ROOTS
USER_ROOTS.extend(list(CUSTOM_PLACES.values()))

# Zone C: never touched (not even read).
PROTECTED_ROOTS = [
    Path(os.environ.get("SystemRoot", r"C:\Windows")),
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    "CrossDevice",
    "D:\\Git",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    Path(os.environ.get("ProgramData", r"C:\ProgramData")),
    HOME / "AppData",
    PROJECT_ROOT,          # Jarvis's own code, .env, databases (the sandbox is carved out)
    TRASH_DIR,
    Path("D:/ollama"),
]

# Any folder with one of these names is protected, wherever it is.
PROTECTED_NAMES = {
    ".git", ".ssh", ".gnupg", ".venv", "venv",
    "$recycle.bin", "system volume information",
}

# File names that are never read, changed or listed (matched case-insensitively).
SENSITIVE_PATTERNS = [
    ".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "*.ovpn",
    "id_rsa*", "id_ed25519*", "wallet.dat", "ntuser.dat*",
    "*password*", "*passwd*", "*credential*", "*secret*",
]

# Jarvis will not create, write or rename-into these (programs and scripts that run on their own).
BLOCKED_WRITE_EXTENSIONS = {
    ".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".msi",
    ".scr", ".lnk", ".reg", ".com", ".hta", ".sys",
}

# File types read_file can show as text.
TEXT_EXTENSIONS = {
    ".txt", ".md", ".rst", ".py", ".json", ".csv", ".tsv", ".log", ".ini", ".cfg",
    ".yaml", ".yml", ".toml", ".html", ".htm", ".css", ".js", ".ts", ".c", ".cpp",
    ".h", ".hpp", ".java", ".sql", ".xml",
}

# Append to jarvis_config.py
OPEN_WITH = {
    ".pdf": r"C:\Program Files\Mozilla Firefox\firefox.exe",
    # ".py": r"C:\Users\Intel\AppData\Local\Programs\Microsoft VS Code\Code.exe", # ✅ Removed
}
FIND_MIN_SCORE = 85
INDEX_REFRESH_HOURS = 12

# Limits
MAX_LIST_ITEMS = 40
MAX_SCAN_ENTRIES = 1000
MAX_READ_CHARS = 2000
MAX_WRITE_BYTES = 1_000_000
MAX_BACKUP_BYTES = 5_000_000
CONFIRM_TTL_SECONDS = 600