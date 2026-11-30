"""
finder.py - Phase 3B: find a file by an approximate name anywhere on your drives.

  FileIndex   scans your drives in a background thread into SQLite (filenames only, never contents)
  search()    rapidfuzz ranks names by closeness, then recency and a few small bonuses
  find_file   tool: best match -> "Is this the one, ma'am? ... Shall I open it?" -> yes opens it,
              no shows the next match
Nothing here reads file contents. Opening goes through opener.py (hard deny-list).
"""
from __future__ import annotations

import importlib.util
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import jarvis_config as config
from tools.fs import action_log, focus, safety
from tools.fs.confirm import confirm_manager
from tools.fs.opener import check_openable, display_name, open_path

logger = logging.getLogger(__name__)


def _cfg(name: str, default):
    return getattr(config, name, default)


# ------------------------------------------------------------ what to skip
_HIDDEN_SYSTEM = 0x2 | 0x4          # Windows FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
_DEFAULT_SKIP_DIRS = {
    "node_modules", "__pycache__", ".cache", "site-packages", ".gradle", ".m2", ".npm",
    "$recycle.bin", "system volume information", "windows.old", "onedrivetemp",
}
_LEGACY_JUNCTIONS = {                # old Windows aliases that loop back into your profile
    "application data", "local settings", "my documents", "my music", "my pictures",
    "my videos", "cookies", "nethood", "printhood", "recent", "sendto", "start menu",
    "templates", "documents and settings",
}
_NOISE_FILES = {"desktop.ini", "thumbs.db", ".ds_store", "ntuser.ini"}


# ----------------------------------------------------------- text handling
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS = re.compile(r"[_\-.\s]+")


def normalize(text: str) -> str:
    """'Mounika_ResumeFinal-v2' -> 'mounika resume final v2' (what we compare against)."""
    return _SEPARATORS.sub(" ", _CAMEL.sub(" ", text)).strip().lower()


_STOPWORDS = {
    "my", "the", "a", "an", "file", "files", "named", "called", "document", "please", "find",
    "open", "for", "me", "that", "this", "one", "of", "in", "on", "i", "want", "need", "where",
    "is", "with", "about", "like", "similar", "to", "name", "jarvis", "ma'am", "maam", "up",
}
_EXT_WORDS = {
    "pdf": {".pdf"}, "doc": {".doc", ".docx"}, "docx": {".docx", ".doc"}, "word": {".docx", ".doc"},
    "excel": {".xlsx", ".xls", ".csv"}, "xlsx": {".xlsx"}, "xls": {".xls"}, "csv": {".csv"},
    "spreadsheet": {".xlsx", ".xls", ".csv"}, "ppt": {".pptx", ".ppt"}, "pptx": {".pptx"},
    "slides": {".pptx", ".ppt"}, "powerpoint": {".pptx", ".ppt"}, "txt": {".txt"},
    "png": {".png"}, "jpg": {".jpg", ".jpeg"}, "jpeg": {".jpg", ".jpeg"},
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp"}, "photo": {".jpg", ".jpeg", ".png", ".heic"},
    "picture": {".jpg", ".jpeg", ".png"}, "zip": {".zip"}, "video": {".mp4", ".mkv", ".mov", ".avi"},
    "mp4": {".mp4"}, "mp3": {".mp3"}, "song": {".mp3", ".m4a", ".wav"}, "py": {".py"},
}
_KNOWN_EXTS = {e for exts in _EXT_WORDS.values() for e in exts}
_FOLDER_WORDS = {"folder", "folders", "directory", "directories", "dir"}


def parse_query(query: str) -> Tuple[str, Set[str], Optional[str]]:
    """
    'find my resume pdf'  -> ('resume', {'.pdf'}, None)
    'invoice_march.pdf'   -> ('invoice march', {'.pdf'}, None)
    'my demolearn folder' -> ('demolearn', set(), 'folder')
    """
    tokens = [t for t in re.split(r"\s+", query.strip().lower()) if t]
    exts: Set[str] = set()
    kind: Optional[str] = None
    kept: List[str] = []
    for tok in tokens:
        tok = tok.strip("?!,;:\"'")
        if not tok:
            continue
        if "." in tok[1:] and "." + tok.rsplit(".", 1)[1] in _KNOWN_EXTS:
            exts.add("." + tok.rsplit(".", 1)[1])
            tok = tok.rsplit(".", 1)[0]
        if tok in _FOLDER_WORDS:
            kind = "folder"
            continue
        if tok in _EXT_WORDS:
            exts |= _EXT_WORDS[tok]
            kept.append(tok)                       # may still be part of the name ("pdf tools")
            continue
        kept.append(tok)
    content = [t for t in kept if t not in _STOPWORDS]
    name_words = [t for t in content if t not in _EXT_WORDS] or content or kept
    return normalize(" ".join(name_words)), exts, kind


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def fmt_when(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    out = f"{dt:%b} {dt.day}"
    return out if dt.year == datetime.now().year else f"{out}, {dt.year}"


@dataclass(frozen=True)
class Match:
    id: int
    path: str
    name: str
    size: int
    mtime: float
    is_dir: bool
    score: float        # fuzzy closeness, 0-100
    rank: float         # score plus recency / extension / location bonuses

    @property
    def display(self) -> str:
        return display_name(self.path)

    def describe(self) -> str:
        what = "folder" if self.is_dir else fmt_size(self.size)
        return f"{self.display} ({what}, modified {fmt_when(self.mtime)})"


@dataclass
class _Bucket:
    ids: List[int] = field(default_factory=list)
    norms: List[str] = field(default_factory=list)


# ------------------------------------------------------------------ the index
class FileIndex:
    def __init__(self, db_path=None, roots=None, priority_roots=None, protected=None,
                 skip_dir_names=None, max_depth=None):
        default_db = Path(config.PROJECT_ROOT) / "memory" / "jarvis_index.db"
        self.db_path = Path(db_path or _cfg("INDEX_DB", default_db))
        if roots is None:
            roots = _cfg("INDEX_ROOTS", [Path("C:/"), Path("D:/")] if os.name == "nt" else [Path.home()])
        self.roots = [Path(r) for r in roots]
        if priority_roots is None:     # your own folders first, so searches work early in the scan
            priority_roots = [p for p in config.USER_ROOTS if p.parent != p] + [config.SANDBOX]
        self.priority_roots = [Path(p) for p in priority_roots]
        if protected is None:
            protected = config.PROTECTED_ROOTS
        self._protected = [self._prefix(p) for p in protected]
        self._sandbox = self._prefix(config.SANDBOX)     # carved out of the protected project folder
        self._protected_names = {n.lower() for n in config.PROTECTED_NAMES}
        self.skip_dir_names = {n.lower() for n in (skip_dir_names or _cfg("INDEX_SKIP_DIRS", _DEFAULT_SKIP_DIRS))}
        self.max_depth = max_depth if max_depth is not None else _cfg("INDEX_MAX_DEPTH", 25)

        self._stop = threading.Event()
        self._scan_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._progress: Dict[str, object] = {"current": None}
        self._version = 0
        self._cache_version = -1
        self._cache_lock = threading.Lock()
        self._files = _Bucket()
        self._dirs = _Bucket()
        self._init_db()

    # ----- database
    @staticmethod
    def _prefix(p) -> str:
        return str(Path(p).resolve(strict=False)).lower().rstrip("\\/")

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS file_index (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    name_norm TEXT NOT NULL,
                    ext TEXT,
                    size INTEGER,
                    mtime REAL,
                    is_dir INTEGER DEFAULT 0,
                    scan_id INTEGER
                )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_file_index_scan ON file_index(scan_id)")
            conn.execute("CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _get_meta(conn, key: str) -> Optional[str]:
        row = conn.execute("SELECT value FROM index_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _set_meta(conn, key: str, value: str) -> None:
        conn.execute("INSERT INTO index_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ----- scanning (runs in a background thread; never blocks the terminal)
    def start_background(self, force: bool = False) -> str:
        if self._thread is not None and self._thread.is_alive():
            return "The index is already being built."
        if not force and self._is_fresh():
            return "The file index is up to date."
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_scan, name="file-index", daemon=True)
        self._thread.start()
        return "Started indexing your files in the background."

    def stop(self) -> None:
        self._stop.set()

    def _run_scan(self) -> None:
        try:
            total = self.scan_once()
            logger.info("File index ready: %s items", f"{total:,}")
        except Exception:
            logger.exception("File indexing failed")

    def _is_fresh(self) -> bool:
        conn = self._connect()
        try:
            last = self._get_meta(conn, "last_finished")
            has_rows = conn.execute("SELECT 1 FROM file_index LIMIT 1").fetchone() is not None
        finally:
            conn.close()
        max_age = _cfg("INDEX_REFRESH_HOURS", 12) * 3600
        return bool(last and has_rows and time.time() - float(last) < max_age)

    def scan_once(self) -> int:
        """Scan every root now (blocking). The background thread calls this."""
        if not self._scan_lock.acquire(blocking=False):
            return 0
        conn = self._connect()
        try:
            scan_id = int(self._get_meta(conn, "scan_id") or 0) + 1
            self._set_meta(conn, "scan_id", str(scan_id))
            conn.commit()
            total = 0
            priority = [p for p in self.priority_roots if p.exists()]
            skip_prefixes = [self._prefix(p) for p in priority]
            for root in priority:
                total += self._scan_root(conn, root, scan_id, [])
            for root in self.roots:
                if root.exists() and not self._stop.is_set():
                    total += self._scan_root(conn, root, scan_id, skip_prefixes)
            if not self._stop.is_set():          # only drop vanished files after a COMPLETE scan
                conn.execute("DELETE FROM file_index WHERE scan_id < ?", (scan_id,))
                self._set_meta(conn, "last_finished", str(time.time()))
                conn.commit()
                self._version += 1
            self._progress["current"] = None
            return total
        finally:
            conn.close()
            self._scan_lock.release()

    def _blocked_dir(self, full_lower: str, skip_prefixes: List[str]) -> bool:
        in_sandbox = full_lower == self._sandbox or full_lower.startswith(self._sandbox + os.sep)
        if not in_sandbox:
            for pre in self._protected:
                if full_lower == pre or full_lower.startswith(pre + os.sep):
                    return True
        for pre in skip_prefixes:
            if full_lower == pre or full_lower.startswith(pre + os.sep):
                return True
        return False

    _UPSERT = ("INSERT INTO file_index (path, name, name_norm, ext, size, mtime, is_dir, scan_id) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
               "ON CONFLICT(path) DO UPDATE SET name=excluded.name, name_norm=excluded.name_norm, "
               "ext=excluded.ext, size=excluded.size, mtime=excluded.mtime, "
               "is_dir=excluded.is_dir, scan_id=excluded.scan_id")

    # ----- live updates: Jarvis's own file changes reach the index immediately
    @staticmethod
    def _like_escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def _delete_tree(self, conn, path: str) -> None:
        prefix = path.rstrip("\\/") + os.sep
        conn.execute("DELETE FROM file_index WHERE path = ? OR path LIKE ? ESCAPE '\\'",
                     (path, self._like_escape(prefix) + "%"))

    def _upsert_path(self, conn, p: Path) -> None:
        try:
            st = os.lstat(p)
        except OSError:
            return
        if safety.is_sensitive_name(p.name) or safety.classify(p) == safety.Zone.BLOCKED:
            return
        is_dir = stat.S_ISDIR(st.st_mode)
        stem, ext = (p.name, "") if is_dir else os.path.splitext(p.name)
        scan_id = int(self._get_meta(conn, "scan_id") or 1)
        conn.execute(self._UPSERT, (str(p), p.name, normalize(stem), ext.lower(),
                                    0 if is_dir else st.st_size, st.st_mtime, int(is_dir), scan_id))
        if is_dir:                                    # e.g. a freshly extracted folder
            self._scan_root(conn, p, scan_id, [])

    def apply_change(self, op: str, src: Optional[str], dst: Optional[str]) -> None:
        """Keep the index in step with a change Jarvis just made (no rescan needed)."""
        if not (src or dst):
            return
        conn = self._connect()
        try:
            if src and op in ("delete", "move", "rename"):
                self._delete_tree(conn, src)
            if dst and op in ("create", "mkdir", "write", "append", "move", "rename"):
                self._upsert_path(conn, Path(dst))
            conn.commit()
            self._version += 1
        except sqlite3.Error:
            logger.exception("Couldn't update the file index")
        finally:
            conn.close()

    def _scan_root(self, conn, root: Path, scan_id: int, skip_prefixes: List[str]) -> int:
        sql = self._UPSERT
        stack = [(str(root), 0)]
        batch: List[tuple] = []
        count = 0
        while stack and not self._stop.is_set():
            dirpath, depth = stack.pop()
            self._progress["current"] = dirpath
            try:
                with os.scandir(dirpath) as it:
                    entries = list(it)
            except OSError:                       # no permission / vanished: just move on
                continue
            for e in entries:
                try:
                    name = e.name
                    if e.is_symlink():
                        continue
                    is_dir = e.is_dir(follow_symlinks=False)
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if getattr(st, "st_file_attributes", 0) & _HIDDEN_SYSTEM:
                    continue
                low = name.lower()
                if safety.is_sensitive_name(name):
                    continue
                if is_dir:
                    if low in self.skip_dir_names or low in self._protected_names or low in _LEGACY_JUNCTIONS:
                        continue
                    if self._blocked_dir(e.path.lower(), skip_prefixes):
                        continue
                    if depth < self.max_depth:
                        stack.append((e.path, depth + 1))
                    stem, ext = name, ""
                else:
                    if low in _NOISE_FILES or low.startswith("~$"):
                        continue
                    stem, ext = os.path.splitext(name)
                batch.append((e.path, name, normalize(stem), ext.lower(),
                              0 if is_dir else st.st_size, st.st_mtime, 1 if is_dir else 0, scan_id))
                count += 1
                if len(batch) >= 2000:
                    conn.executemany(sql, batch)
                    conn.commit()
                    self._version += 1
                    batch = []
        if batch:
            conn.executemany(sql, batch)
            conn.commit()
            self._version += 1
        return count

    # ----- status
    def status(self) -> Dict[str, object]:
        conn = self._connect()
        try:
            items = conn.execute("SELECT COUNT(*) FROM file_index").fetchone()[0]
            last = self._get_meta(conn, "last_finished")
        finally:
            conn.close()
        return {
            "items": items,
            "scanning": bool(self._thread is not None and self._thread.is_alive()),
            "last_finished": float(last) if last else None,
            "current": self._progress.get("current"),
        }

    def describe(self) -> str:
        s = self.status()
        parts = [f"My file index has {s['items']:,} items."]
        if s["last_finished"]:
            hours = (time.time() - s["last_finished"]) / 3600
            parts.append("Last full scan: " + (f"{hours:.1f} hours ago." if hours >= 1 else "less than an hour ago."))
        elif not s["scanning"]:
            parts.append("It has never finished a full scan.")
        if s["scanning"]:
            parts.append(f"I'm scanning right now ({display_name(s['current'] or '...')}).")
        return " ".join(parts)

    # ----- searching
    def _ensure_cache(self) -> None:
        with self._cache_lock:
            if self._cache_version == self._version:
                return
            files, dirs = _Bucket(), _Bucket()
            conn = self._connect()
            try:
                for id_, norm, is_dir in conn.execute("SELECT id, name_norm, is_dir FROM file_index"):
                    bucket = dirs if is_dir else files
                    bucket.ids.append(id_)
                    bucket.norms.append(norm)
            finally:
                conn.close()
            self._files, self._dirs, self._cache_version = files, dirs, self._version

    @staticmethod
    def _extract(bucket: _Bucket, text: str, cutoff: float, limit: int) -> List[Tuple[int, float]]:
        from rapidfuzz import fuzz, process
        if not bucket.norms:
            return []
        # ✅ Changed back to WRatio for typos
        hits = process.extract(text, bucket.norms, scorer=fuzz.WRatio, limit=limit, score_cutoff=cutoff)
        return [(bucket.ids[idx], score) for _choice, score, idx in hits]

    def search(self, query: str, kind: str = "any", limit: int = 5, location: str | None = None) -> List[Match]:
        """Best matches first. kind: 'any' | 'file' | 'folder'. location: filter by folder name."""
        if importlib.util.find_spec("rapidfuzz") is None:
            raise RuntimeError("rapidfuzz is not installed. Run: python -m pip install rapidfuzz")
        text, exts, kind_hint = parse_query(query)
        if kind == "any" and kind_hint:
            kind = kind_hint
        if kind not in ("any", "file", "folder"):
            kind = "any"
        if not text:
            return []
        self._ensure_cache()
        cutoff = _cfg("FIND_MIN_SCORE", 85)
        scored: Dict[int, float] = {}
        if kind in ("any", "file"):
            scored.update(self._extract(self._files, text, cutoff, 300))
        if kind in ("any", "folder"):
            scored.update(self._extract(self._dirs, text, cutoff, 100))
        if not scored:
            return []

        ids = list(scored)
        conn = self._connect()
        try:
            rows = []
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                rows += conn.execute(
                    "SELECT id, path, name, ext, size, mtime, is_dir FROM file_index WHERE id IN (%s)"
                    % ",".join("?" * len(chunk)), chunk).fetchall()
        finally:
            conn.close()

        now = time.time()
        home_prefixes = [self._prefix(p) for p in self.priority_roots]
        user_home = self._prefix(config.HOME) # e.g. C:\Users\Intel
        
        # ✅ Resolve location if provided
        loc_path = None
        if location:
            loc_path = str(config.FOLDER_ALIASES.get(location.lower(), location)).lower()

        out: List[Match] = []
        for id_, path, name, ext, size, mtime, is_dir in rows:
            if not os.path.exists(path) or safety.classify(Path(path)) == safety.Zone.BLOCKED:
                continue
                
            # ✅ Filter by location if requested
            if loc_path and loc_path not in path.lower():
                continue
                
            age_days = max(0.0, (now - (mtime or 0)) / 86400)
            bonus = 8.0 * 0.5 ** (age_days / 60.0)
            if exts and ext in exts:
                bonus += 10.0
            if is_dir and kind == "any":
                bonus -= 3.0
            
            low = path.lower()
            # ✅ Huge boost for your actual user folders (C:\Users\Intel)
            if low.startswith(user_home):
                bonus += 15.0
            elif any(low.startswith(pre + os.sep) for pre in home_prefixes):
                bonus += 5.0
                
            out.append(Match(id_, path, name, size or 0, mtime or 0.0, bool(is_dir),
                             scored[id_], scored[id_] + bonus))
        out.sort(key=lambda m: (-m.rank, m.name.lower()))
        return out[:limit]


# ------------------------------------------------------------- shared state
_INDEX: Optional[FileIndex] = None
_INDEX_LOCK = threading.Lock()
_LAST_MATCHES: List[Match] = []


def get_index() -> FileIndex:
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None:
            _INDEX = FileIndex()
        return _INDEX


def _index_note(idx: FileIndex) -> str:
    s = idx.status()
    if s["scanning"]:
        return f" (I'm still indexing, {s['items']:,} items so far, so this may not be everything.)"
    if s["items"] == 0:
        return " (My file index is empty. Say 'rebuild index' and give me a minute.)"
    return ""


# ----------------------------------------------------------------- the tools
def _offer(matches: List[Match], i: int) -> str:
    while i < len(matches) and not os.path.exists(matches[i].path):
        i += 1                                             # vanished since indexing: skip
    if i >= len(matches):
        return ("That was the last match I had, ma'am. Tell me a bit more of the name "
                "and I'll look again.")
    m = matches[i]
    position = f" ({i + 1} of {len(matches)})" if len(matches) > 1 else ""
    question = f"Is this the one, ma'am? {m.describe()}. Shall I open it?{position}"
    focus.note(Path(m.path))
    return confirm_manager.add(
        description=f"open {m.display}",
        execute=lambda path=m.path: open_path(path),
        question=question,
        on_decline=lambda: _offer(matches, i + 1),
    )


def find_file(query: str, kind: str = "any", location: str = None) -> str:
    if focus.is_pronoun_only(query):
        return "❌ Which one do you mean, ma'am? Give me a name to look for."
    idx = get_index()
    try:
        matches = idx.search(query, kind=kind, limit=_cfg("FIND_MAX_RESULTS", 5), location=location)
    except RuntimeError as e:
        return f"❌ {e}"
    note = _index_note(idx)
    if not matches:
        return f"I couldn't find anything close to '{query}', ma'am.{note}"
    _LAST_MATCHES[:] = matches
    openable = [m for m in matches if check_openable(Path(m.path)) is None]
    if not openable:
        reason = check_openable(Path(matches[0].path))
        return f"The closest match is {matches[0].describe()}, but I can't open it: {reason}{note}"
    reply = _offer(openable, 0)
    return reply + note if note and "Is this the one" in reply else reply


def search_files(query: str, kind: str = "any", location: str = None) -> str:
    if focus.is_pronoun_only(query):
        return "❌ Which one do you mean, ma'am? Give me a name to look for."
    idx = get_index()
    try:
        matches = idx.search(query, kind=kind, limit=6, location=location)
    except RuntimeError as e:
        return f"❌ {e}"
    note = _index_note(idx)
    if not matches:
        return f"I couldn't find anything close to '{query}', ma'am.{note}"
    _LAST_MATCHES[:] = matches
    lines = [f"Closest matches for '{query}':"]
    for n, m in enumerate(matches, 1):
        flag = "" if check_openable(Path(m.path)) is None else "   [I won't open this type]"
        lines.append(f"  {n}. {m.describe()}{flag}")
    lines.append("Say 'open 1' (or another number) to open one.")
    return "\n".join(lines) + note


def open_match(number: int) -> str:
    """Open one of the matches from the last search, by its number."""
    try:
        n = int(number)
    except (TypeError, ValueError):
        return "❌ Tell me which number from the list, like 'open 2'."
    if not _LAST_MATCHES:
        return "❌ I don't have a list of matches yet. Ask me to find something first."
    if not 1 <= n <= len(_LAST_MATCHES):
        return f"❌ Pick a number from 1 to {len(_LAST_MATCHES)}."
    return open_path(_LAST_MATCHES[n - 1].path)


def index_status() -> str:
    return get_index().describe()


def rebuild_index() -> str:
    return get_index().start_background(force=True)


def _on_file_action(op: str, src: Optional[str], dst: Optional[str]) -> None:
    try:
        get_index().apply_change(op, src, dst)
    except Exception:
        logger.exception("Index update failed")


action_log.add_listener(_on_file_action)
