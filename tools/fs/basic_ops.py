"""
basic_ops.py - Phase 3A file tools.

Every tool returns a plain string. Risky ones don't act straight away: they register a
pending action with the confirmation manager and only run after the user says yes
(handled in agent code, never by the AI model).
"""
from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional, Tuple

import jarvis_config as config
from tools.fs import action_log, focus, safety, trash
from tools.fs.confirm import confirm_manager
from tools.fs.safety import Decision, PathError, Zone

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------- helpers
def _resolve(raw: str) -> Tuple[Optional[Path], Optional[str]]:
    try:
        p = safety.resolve_path(raw)
    except PathError as e:
        return None, f"❌ {e}"
    focus.note(p)                       # remembered so "it" can refer to this later
    return p, None


def _human_size(n: float) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _guarded(op: str, paths: list, run: Callable[[], str]) -> Callable[[], str]:
    """Wrap an executor: re-check the rules at execution time, turn OS errors into messages."""
    def inner() -> str:
        verdict = safety.check(op, *paths)
        if verdict.decision == Decision.DENY:
            return f"❌ {verdict.reason}"
        try:
            return run()
        except PermissionError:
            return "❌ Windows says that file is in use or protected (permission denied)."
        except FileNotFoundError:
            return "❌ That file or folder disappeared before I could finish."
        except OSError as e:
            return f"❌ File error: {e}"
    return inner


def _gate(op: str, desc: str, paths: list, run: Callable[[], str]) -> str:
    """Apply the safety policy: deny, ask for confirmation, or run now."""
    verdict = safety.check(op, *paths)
    if verdict.decision == Decision.DENY:
        return f"❌ {verdict.reason}"
    action = _guarded(op, paths, run)
    if verdict.decision == Decision.CONFIRM:
        return confirm_manager.add(desc, action)
    return action()


def _make_missing_parents(target: Path, batch: str) -> None:
    """Create any missing folders above target, logging each so undo can remove them."""
    missing = []
    cur = target.parent
    while not cur.exists():
        missing.append(cur)
        cur = cur.parent
        if len(missing) > 5:
            raise OSError("That would create too many new folders at once.")
    for d in reversed(missing):
        d.mkdir()
        action_log.log_action("mkdir", dst=str(d), batch_id=batch)


def _folder_stats(p: Path, cap: int = 5000) -> Tuple[int, int, bool]:
    count = total = 0
    for root, _dirs, files in os.walk(p):
        for name in files:
            count += 1
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
            if count >= cap:
                return count, total, True
    return count, total, False


# ------------------------------------------------------------ read-only tools
def list_files(path: str = "sandbox") -> str:
    p, err = _resolve(path or "sandbox")
    if err:
        return err
    verdict = safety.check("list", p)
    if verdict.decision == Decision.DENY:
        return f"❌ {verdict.reason}"
    if not p.exists():
        return f"❌ I can't find '{path}'."
    if p.is_file():
        return file_info(path)

    shown, truncated = [], False
    try:
        with os.scandir(p) as it:
            for i, entry in enumerate(it):
                if i >= config.MAX_SCAN_ENTRIES:
                    truncated = True
                    break
                if safety.classify(Path(entry.path)) == Zone.BLOCKED:
                    continue
                shown.append(entry)
    except PermissionError:
        return "❌ Windows won't let me open that folder (permission denied)."
    if not shown:
        return f"📂 {p} is empty."

    shown.sort(key=lambda e: (not e.is_dir(), e.name.lower()))
    plural = "s" if len(shown) != 1 else ""
    lines = [f"📂 {p} ({len(shown)}{'+' if truncated else ''} item{plural})"]
    for entry in shown[:config.MAX_LIST_ITEMS]:
        if entry.is_dir():
            lines.append(f"  📁 {entry.name}/")
        else:
            try:
                size = _human_size(entry.stat().st_size)
            except OSError:
                size = "?"
            lines.append(f"  📄 {entry.name} ({size})")
    extra = len(shown) - config.MAX_LIST_ITEMS
    if extra > 0:
        lines.append(f"  ... and {extra} more")
    return "\n".join(lines)


def file_info(path: str) -> str:
    p, err = _resolve(path)
    if err:
        return err
    verdict = safety.check("info", p)
    if verdict.decision == Decision.DENY:
        return f"❌ {verdict.reason}"
    if not p.exists():
        return f"❌ I can't find '{path}'."
    st = p.stat()
    kind = "Folder" if p.is_dir() else "File"
    modified = datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y, %I:%M %p")
    lines = [f"ℹ️ {p.name}", f"  Type: {kind}", f"  Location: {p.parent}"]
    if p.is_file():
        lines.append(f"  Size: {_human_size(st.st_size)}")
    lines.append(f"  Modified: {modified}")
    lines.append(f"  Zone: {safety.ZONE_LABELS[safety.classify(p)]}")
    return "\n".join(lines)


def read_file(path: str) -> str:
    p, err = _resolve(path)
    if err:
        return err
    verdict = safety.check("read", p)
    if verdict.decision == Decision.DENY:
        return f"❌ {verdict.reason}"
    if not p.exists():
        return f"❌ I can't find '{path}'."
    if p.is_dir():
        return "❌ That's a folder. Try listing its files instead."
    if p.suffix.lower() not in config.TEXT_EXTENSIONS:
        return (f"❌ I can only read plain-text files for now "
                f"('{p.suffix or 'no extension'}' isn't one). PDF and Word support comes later.")
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(config.MAX_READ_CHARS + 1)
    except PermissionError:
        return "❌ Windows won't let me open that file (permission denied)."
    if "\x00" in text:
        return "❌ That file looks binary, so I can't show it as text."
    truncated = len(text) > config.MAX_READ_CHARS
    text = text[:config.MAX_READ_CHARS]
    if not text.strip():
        return f"📄 {p.name} is empty."
    note = "\n... (showing only the first part)" if truncated else ""
    return f"📄 {p.name}:\n{text}{note}"


# -------------------------------------------------------------- creating tools
def create_file(path: str, content: str = "") -> str:
    p, err = _resolve(path)
    if err:
        return err
    content = content if isinstance(content, str) else str(content)
    if len(content.encode("utf-8")) > config.MAX_WRITE_BYTES:
        return "❌ That's too much text for one write (limit is 1 MB)."
    if p.exists():
        return f"❌ '{p.name}' already exists. I won't replace it unless you ask me to overwrite it."

    def run() -> str:
        if p.exists():
            return f"❌ '{p.name}' already exists."
        batch = action_log.new_batch_id()
        _make_missing_parents(p, batch)
        p.write_text(content, encoding="utf-8")
        action_log.log_action("create", dst=str(p), batch_id=batch)
        return f"✅ Created {p}"

    return _gate("create", f"create the file {p}", [p], run)


def make_folder(path: str) -> str:
    p, err = _resolve(path)
    if err:
        return err
    if p.exists():
        return f"❌ '{p}' already exists."

    def run() -> str:
        if p.exists():
            return f"❌ '{p}' already exists."
        batch = action_log.new_batch_id()
        _make_missing_parents(p, batch)
        p.mkdir()
        action_log.log_action("mkdir", dst=str(p), batch_id=batch)
        return f"✅ Created folder {p}"

    return _gate("mkdir", f"create the folder {p}", [p], run)


# --------------------------------------------------------------- editing tools
def write_file(path: str, content: str) -> str:
    """Replace a file's whole content (the old version is kept for undo)."""
    p, err = _resolve(path)
    if err:
        return err
    content = content if isinstance(content, str) else str(content)
    if len(content.encode("utf-8")) > config.MAX_WRITE_BYTES:
        return "❌ That's too much text for one write (limit is 1 MB)."
    if not p.exists():
        return create_file(path, content)
    if p.is_dir():
        return "❌ That's a folder, not a file."
    size = p.stat().st_size
    if size > config.MAX_BACKUP_BYTES:
        return "❌ That file is too big for me to overwrite safely."

    def run() -> str:
        backup = trash.backup_copy(p)
        p.write_text(content, encoding="utf-8")
        action_log.log_action("write", dst=str(p), backup=str(backup))
        return f"✅ Replaced the contents of {p.name}. Say 'undo' to restore the old version."

    return _gate("write", f"overwrite {p} ({_human_size(size)}) with new content; the old version is kept for undo",
                 [p], run)


def append_file(path: str, content: str) -> str:
    p, err = _resolve(path)
    if err:
        return err
    content = content if isinstance(content, str) else str(content)
    if len(content.encode("utf-8")) > config.MAX_WRITE_BYTES:
        return "❌ That's too much text for one write (limit is 1 MB)."
    if not p.exists():
        return create_file(path, content)
    if p.is_dir():
        return "❌ That's a folder, not a file."
    size = p.stat().st_size
    if size > config.MAX_BACKUP_BYTES:
        return "❌ That file is too big for me to edit safely."

    def run() -> str:
        backup = trash.backup_copy(p)
        prefix = ""
        if p.stat().st_size > 0:
            with open(p, "rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    prefix = "\n"
        suffix = "" if content.endswith("\n") else "\n"
        with open(p, "a", encoding="utf-8") as f:
            f.write(prefix + content + suffix)
        action_log.log_action("append", dst=str(p), backup=str(backup))
        return f"✅ Added to {p.name}. Say 'undo' to take it back."

    return _gate("append", f"add text to the end of {p}", [p], run)


def _move(op: str, src: Path, dst: Path) -> str:
    def run() -> str:
        if dst.exists():
            return f"❌ '{dst}' already exists, so I didn't move anything."
        batch = action_log.new_batch_id()
        _make_missing_parents(dst, batch)
        shutil.move(str(src), str(dst))
        action_log.log_action(op, src=str(src), dst=str(dst), batch_id=batch)
        verb = "Renamed" if op == "rename" else "Moved"
        return f"✅ {verb} {src.name} -> {dst}. Say 'undo' to reverse it."

    verb = "rename" if op == "rename" else "move"
    return _gate(op, f"{verb} {src} to {dst}", [src, dst], run)


def move_file(source: str, destination: str) -> str:
    src, err = _resolve(source)
    if err:
        return err
    dst, err = _resolve(destination)
    if err:
        return err
    if not src.exists():
        return f"❌ I can't find '{source}'."
    folder_hint = destination.strip().endswith(("/", "\\"))
    if dst.is_dir() or (folder_hint and not dst.exists()):
        dst = dst / src.name
    if src == dst:
        return "❌ The source and destination are the same."
    if dst.exists():
        return f"❌ '{dst}' already exists, so I didn't move anything."
    if src.is_dir() and (dst == src or src in dst.parents):
        return "❌ I can't move a folder into itself."
    return _move("move", src, dst)


def rename_file(path: str, new_name: str) -> str:
    src, err = _resolve(path)
    if err:
        return err
    if not src.exists():
        return f"❌ I can't find '{path}'."
    if not isinstance(new_name, str) or not new_name.strip() or any(c in new_name for c in "\\/"):
        return "❌ The new name must be just a name, like report_final.pdf. To change folders, use a move instead."
    new_name = new_name.strip()
    try:
        safety.validate_name(new_name)
    except PathError as e:
        return f"❌ {e}"
    dst = src.with_name(new_name)
    if dst == src:
        return "❌ That's already its name."
    if dst.exists():
        return f"❌ '{dst.name}' already exists in that folder."
    return _move("rename", src, dst)


# ------------------------------------------------------------- deleting / undo
def delete_file(path: str) -> str:
    """Move a file or folder to Jarvis's trash (always asks first; undo brings it back)."""
    p, err = _resolve(path)
    if err:
        return err
    if not p.exists():
        return f"❌ I can't find '{path}'."

    if p.is_dir():
        count, total, capped = _folder_stats(p)
        desc = (f"move the folder {p} ({count}{'+' if capped else ''} files, "
                f"{_human_size(total)}) to the trash")
    else:
        desc = f"move {p} ({_human_size(p.stat().st_size)}) to the trash"

    def run() -> str:
        trashed = trash.move_to_trash(p)
        action_log.log_action("delete", src=str(p), backup=str(trashed))
        return f"🗑️ Moved {p.name} to the trash. Say 'undo' to bring it back."

    return _gate("delete", desc, [p], run)


def _undo_row(row: dict) -> Tuple[bool, str]:
    op = row["op"]
    src = Path(row["src"]) if row.get("src") else None
    dst = Path(row["dst"]) if row.get("dst") else None
    backup = Path(row["backup"]) if row.get("backup") else None

    for p in (src, dst):
        if p is not None and safety.classify(p) == Zone.BLOCKED:
            return False, "that location is protected now, so I left it alone"
    try:
        if op == "create":
            if not dst.exists():
                return True, f"{dst.name} was already gone"
            trash.move_to_trash(dst)
            action_log.notify("delete", str(dst))
            return True, f"removed {dst.name}"
        if op == "mkdir":
            if not dst.exists():
                return True, f"folder {dst.name} was already gone"
            if any(dst.iterdir()):
                return False, f"folder {dst.name} isn't empty, so I left it"
            dst.rmdir()
            action_log.notify("delete", str(dst))
            return True, f"removed folder {dst.name}"
        if op in ("write", "append"):
            if backup is None or not backup.exists():
                return False, f"the saved old version of {dst.name} is gone"
            shutil.copy2(backup, dst)
            action_log.notify("write", None, str(dst))
            return True, f"restored the previous version of {dst.name}"
        if op in ("move", "rename"):
            if not dst.exists():
                return False, f"{dst.name} is no longer at {dst.parent}"
            if src.exists():
                return False, f"something already exists at {src}"
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            action_log.notify("move", str(dst), str(src))
            return True, f"moved {src.name} back to {src.parent}"
        if op == "delete":
            if backup is None or not backup.exists():
                return False, f"{src.name} is no longer in the trash"
            if src.exists():
                return False, f"something already exists at {src}"
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(backup), str(src))
            action_log.notify("create", None, str(src))
            return True, f"restored {src.name}"
    except OSError as e:
        return False, f"file error: {e}"
    return False, f"I don't know how to undo '{op}'"


def undo_last() -> str:
    rows = action_log.latest_batch()
    if not rows:
        return "There's nothing to undo, ma'am."
    done_ids, notes, ok_all = [], [], True
    for row in rows:  # newest first, so folders are removed after their contents
        ok, msg = _undo_row(row)
        notes.append(msg)
        if not ok:
            ok_all = False
            break
        done_ids.append(row["id"])
    action_log.mark_undone(done_ids)
    if ok_all:
        return "↩️ Undone: " + "; ".join(notes) + "."
    return "⚠️ I couldn't finish the undo: " + "; ".join(notes) + "."
