"""
organizer.py - Phase 3D (part 2): tidy a folder into sub-folders, with a preview first.

  organize_folder("downloads")            -> shows the plan, asks, then moves everything in ONE
                                             batch, so a single "undo" puts every file back
  by="type" (default) | "date" | "both"   -> Images/  Documents/  ...   or  2026-03/   or  Images/2026-03/

Rules
  * Top-level files only (never recurses, never touches sub-folders).
  * Never overwrites: a name clash becomes "name (2).ext".
  * Leaves alone: unrecognised types, secret-looking files, hidden/system files, partial
    downloads and anything modified in the last couple of minutes (probably still in use).
  * Refuses project folders (.git, package.json, requirements.txt ...), whole drives, and
    anywhere Jarvis may not change files.
"""
from __future__ import annotations

import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

import jarvis_config as config
from tools.fs import action_log, safety
from tools.fs.archives import unique_path
from tools.fs.basic_ops import _make_missing_parents, _resolve
from tools.fs.confirm import confirm_manager
from tools.fs.opener import display_name
from tools.fs.safety import Decision, Zone

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES: Dict[str, set] = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".svg"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".epub"},
    "Spreadsheets": {".xls", ".xlsx", ".csv", ".tsv", ".ods"},
    "Presentations": {".ppt", ".pptx", ".odp"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi"},
    "Code": {".py", ".js", ".ts", ".c", ".cpp", ".h", ".java", ".html", ".css", ".json", ".ipynb", ".sql", ".sh"},
}
_PARTIAL = {".crdownload", ".part", ".tmp", ".download", ".partial", ".opdownload", ".jarvis_part"}
_PROJECT_MARKERS = {".git", "package.json", "requirements.txt", "pyproject.toml", "setup.py",
                    "cargo.toml", "pom.xml", "cmakelists.txt", "makefile", ".vscode", ".idea"}
_HIDDEN_SYSTEM = 0x2 | 0x4


def _categories() -> Dict[str, set]:
    return getattr(config, "ORGANIZE_CATEGORIES", None) or DEFAULT_CATEGORIES


def _category_of(ext: str) -> str:
    for label, exts in _categories().items():
        if ext in exts:
            return label
    return ""


@dataclass
class OrganizePlan:
    folder: Path
    moves: List[Tuple[Path, Path]] = field(default_factory=list)
    groups: Dict[str, List[str]] = field(default_factory=dict)
    left_alone: Dict[str, int] = field(default_factory=dict)
    over_cap: int = 0

    def skip(self, reason: str) -> None:
        self.left_alone[reason] = self.left_alone.get(reason, 0) + 1


def _normalize_by(by: str) -> str:
    text = (by or "type").lower()
    if "both" in text or ("type" in text and "date" in text):
        return "both"
    return "date" if "date" in text or "month" in text else "type"


def _project_marker(folder: Path) -> str:
    try:
        for entry in os.scandir(folder):
            low = entry.name.lower()
            if low in _PROJECT_MARKERS or low.endswith((".sln", ".csproj")):
                return entry.name
    except OSError:
        pass
    return ""


def build_plan(folder: Path, by: str = "type") -> OrganizePlan:
    by = _normalize_by(by)
    plan = OrganizePlan(folder)
    min_age = getattr(config, "ORGANIZE_MIN_AGE_SECONDS", 120)
    cap = getattr(config, "ORGANIZE_MAX_FILES", 1000)
    now = time.time()
    claimed = set()                                    # target names already planned (case-insensitive)
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except OSError:
        return plan
    for e in entries:
        try:
            if e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                plan.skip("folders")
                continue
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        name = e.name
        ext = os.path.splitext(name)[1].lower()
        if getattr(st, "st_file_attributes", 0) & _HIDDEN_SYSTEM:
            plan.skip("hidden or system files")
            continue
        if safety.is_sensitive_name(name):
            plan.skip("private-looking files")
            continue
        if ext in _PARTIAL:
            plan.skip("downloads still in progress")
            continue
        if now - st.st_mtime < min_age:
            plan.skip("files modified in the last few minutes")
            continue
        label = _category_of(ext)
        if not label:
            plan.skip("files of types I don't recognise")
            continue
        month = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m")
        rel = {"type": label, "date": month, "both": f"{label}/{month}"}[by]
        if len(plan.moves) >= cap:
            plan.over_cap += 1
            continue
        src = Path(e.path)
        dst = folder / rel / name
        if dst.exists() or str(dst).lower() in claimed:
            n = 2
            stem, suffix = os.path.splitext(name)
            while (folder / rel / f"{stem} ({n}){suffix}").exists() or \
                    str(folder / rel / f"{stem} ({n}){suffix}").lower() in claimed:
                n += 1
            dst = folder / rel / f"{stem} ({n}){suffix}"
        if safety.check("move", src, dst).decision == Decision.DENY:
            plan.skip("files I'm not allowed to move")
            continue
        claimed.add(str(dst).lower())
        plan.moves.append((src, dst))
        plan.groups.setdefault(rel, []).append(name)
    return plan


def preview(plan: OrganizePlan) -> str:
    lines = [f"Here's my plan for {display_name(plan.folder)}, ma'am. I'd move {len(plan.moves)} "
             f"file{'s' if len(plan.moves) != 1 else ''} into {len(plan.groups)} "
             f"folder{'s' if len(plan.groups) != 1 else ''}:"]
    for rel, names in sorted(plan.groups.items()):
        sample = ", ".join(display_name(n) for n in names[:3])
        more = f", +{len(names) - 3} more" if len(names) > 3 else ""
        lines.append(f"  {rel.replace('/', ' / ')} ({len(names)}): {sample}{more}")
    if plan.over_cap:
        lines.append(f"  ({plan.over_cap} more files are over my per-run limit; ask me again afterwards.)")
    if plan.left_alone:
        left = ", ".join(f"{n} {reason}" for reason, n in plan.left_alone.items())
        lines.append(f"I'd leave alone: {left}.")
    lines.append("Nothing is overwritten, and one 'undo' puts everything back. Shall I go ahead?")
    return "\n".join(lines)


def organize_folder(path: str, by: str = "type") -> str:
    """Show a plan for tidying a folder and ask before moving anything."""
    folder, err = _resolve(path)
    if err:
        return err
    if not folder.exists():
        return f"❌ I can't find {display_name(folder)}."
    if not folder.is_dir():
        return "❌ That's a file. Tell me which folder to organize."
    if folder.parent == folder:
        return "❌ I won't organize a whole drive. Pick a folder inside it."
    if safety.classify(folder) not in (Zone.SANDBOX, Zone.USER):
        return "❌ I can only organize my sandbox or your personal folders."
    marker = _project_marker(folder)
    if marker:
        return (f"❌ This looks like a project folder (it contains {marker}), and moving its files "
                "would break it, so I won't organize it.")
    plan = build_plan(folder, by)
    if not plan.moves:
        reasons = ", ".join(f"{n} {r}" for r, n in plan.left_alone.items())
        return f"There's nothing to organize in {display_name(folder)}, ma'am." + (f" (Left alone: {reasons}.)" if reasons else "")

    def run() -> str:
        batch = action_log.new_batch_id()
        moved = failed = 0
        made = set()
        for src, dst in plan.moves:
            try:
                if not src.exists() or safety.check("move", src, dst).decision == Decision.DENY:
                    failed += 1
                    continue
                if dst.exists():
                    dst = unique_path(dst)
                _make_missing_parents(dst, batch)
                shutil.move(str(src), str(dst))
                action_log.log_action("move", src=str(src), dst=str(dst), batch_id=batch)
                moved += 1
                made.add(dst.parent)
            except OSError:
                failed += 1
        msg = (f"✅ Moved {moved} file{'s' if moved != 1 else ''} into {len(made)} "
               f"folder{'s' if len(made) != 1 else ''}. Say 'undo' to put everything back.")
        if failed:
            msg += f" ({failed} couldn't be moved and were left where they were.)"
        return msg

    return confirm_manager.add(f"organize {display_name(folder)}", run, question=preview(plan))
