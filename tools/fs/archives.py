"""
archives.py - Phase 3D (part 1): zip, unzip and peek inside zip files, safely.

Safety rules built in
  * unzip always extracts into a NEW folder: it never merges into an existing one or overwrites.
  * "zip slip" paths (../, absolute paths, drive letters) abort the whole extraction.
  * zip bombs (huge expansion, too many files, too big) are refused before anything is written.
  * Programs, installers and shortcuts inside a zip are NOT extracted. Files written by Python lose
    Windows' "downloaded from the internet" warning, so Jarvis skips them (use Explorer if you
    really need one).
  * Links inside archives are skipped; password-protected archives are refused.
  * Zipping leaves out secret-looking files and protected folders.
  * Everything is undoable ("undo" moves the new zip / folder to Jarvis's trash).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import List, Optional, Tuple

import jarvis_config as config
from tools.fs import action_log, finder, focus, safety
from tools.fs.basic_ops import _guarded, _human_size, _resolve
from tools.fs.confirm import confirm_manager
from tools.fs.opener import NEVER_OPEN, display_name
from tools.fs.safety import Decision, PathError, Zone

logger = logging.getLogger(__name__)


def _limit(name: str, default):
    return getattr(config, name, default)


# ----------------------------------------------------------------- helpers
def unique_path(path: Path, is_dir: bool = False) -> Path:
    """name.zip -> name (2).zip, folder -> folder (2). Never returns something that exists."""
    if not path.exists():
        return path
    stem = path.name if is_dir else path.stem
    suffix = "" if is_dir else path.suffix
    for i in range(2, 1000):
        candidate = path.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists():
            return candidate
    raise OSError("Too many items with that name already exist.")


def _looks_like_path(text: str) -> bool:
    return "/" in text or "\\" in text or bool(re.match(r"^[A-Za-z]:", text))


def _names(items: List[str], n: int = 4) -> str:
    shown = ", ".join(display_name(i) for i in items[:n])
    return shown + (f" and {len(items) - n} more" if len(items) > n else "")


def _locate(text: str, ext: Optional[str] = None) -> Tuple[Optional[Path], bool, str]:
    """
    Turn what the user said into a real path.
    Returns (path, guessed, error_message). `guessed` means "I picked this myself, so ask first".
      * an exact path (or an alias like downloads/x.zip) wins
      * when looking for an archive, "sandbox" can mean sandbox.zip (next to it, or inside it)
      * otherwise the name index is searched
    """
    if focus.is_pronoun_only(text):
        return None, False, ("❌ Which one do you mean, ma'am? Give me a name, or say 'it' right after "
                             "we've worked on something.")
    try:
        p = safety.resolve_path(text)
    except PathError as e:
        return None, False, f"❌ {e}"

    if ext:
        if p.is_file() and p.suffix.lower() == ext:
            if safety.classify(p) == Zone.BLOCKED:
                return None, False, "❌ That location is protected, so I won't touch it."
            focus.note(p)
            return p, False, ""
        for cand in (p.with_name(p.name + ext), p / (p.name + ext)):
            if cand.is_file() and safety.classify(cand) != Zone.BLOCKED:
                focus.note(cand)
                return cand, True, ""
        if p.exists():
            what = "a folder" if p.is_dir() else f"not a {ext} file"
            query = f"{p.name} {ext.strip('.')}"
        elif _looks_like_path(text):
            return None, False, f"❌ I can't find {display_name(p)}."
        else:
            what, query = "", (text if ext.strip(".") in text.lower() else f"{text} {ext.strip('.')}")
        try:
            for m in finder.get_index().search(query, kind="file", limit=10):
                if Path(m.path).suffix.lower() == ext:
                    focus.note(Path(m.path))
                    return Path(m.path), True, ""
        except RuntimeError as e:
            return None, False, f"❌ {e}"
        if what:
            return None, False, f"❌ {display_name(p.name)} is {what}, and I couldn't find a {ext} file named like it."
        return None, False, f"❌ I couldn't find anything like '{text}'."

    if p.exists():
        if safety.classify(p) == Zone.BLOCKED:
            return None, False, "❌ That location is protected, so I won't touch it."
        focus.note(p)
        return p, False, ""
    if _looks_like_path(text):
        return None, False, f"❌ I can't find {display_name(p)}."
    try:
        for m in finder.get_index().search(text, kind="any", limit=10):
            focus.note(Path(m.path))
            return Path(m.path), True, ""
    except RuntimeError as e:
        return None, False, f"❌ {e}"
    return None, False, f"❌ I couldn't find anything like '{text}'."


def _gate(op: str, desc: str, paths: list, run, force_confirm: bool = False) -> str:
    verdict = safety.check(op, *paths)
    if verdict.decision == Decision.DENY:
        return f"❌ {verdict.reason}"
    action = _guarded(op, paths, run)
    if verdict.decision == Decision.CONFIRM or force_confirm:
        return confirm_manager.add(desc, action)
    return action()


def _nearest_existing(p: Path) -> Path:
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


# --------------------------------------------------------- reading a zip
@dataclass
class ArchivePlan:
    files: List[Tuple[zipfile.ZipInfo, Tuple[str, ...]]] = field(default_factory=list)
    dirs: List[Tuple[str, ...]] = field(default_factory=list)
    programs: List[str] = field(default_factory=list)
    other_skipped: List[str] = field(default_factory=list)
    total_bytes: int = 0
    error: Optional[str] = None


def plan_extract(infos) -> ArchivePlan:
    """Inspect every entry BEFORE anything is written. plan.error means: do not extract at all."""
    plan = ArchivePlan()
    seen = set()
    max_files = _limit("MAX_ARCHIVE_FILES", 20_000)
    max_bytes = _limit("MAX_ARCHIVE_BYTES", 2 * 1024 ** 3)
    ratio = _limit("ARCHIVE_BOMB_RATIO", 200)
    for info in infos:
        raw = info.filename
        if "\x00" in raw:
            plan.error = "it contains an invalid file name"
            return plan
        name = raw.replace("\\", "/")
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            plan.error = "it contains absolute paths (a 'zip slip' trick)"
            return plan
        parts = tuple(p for p in name.split("/") if p not in ("", "."))
        if ".." in parts:
            plan.error = "it tries to write outside its own folder (a 'zip slip' trick)"
            return plan
        if not parts:
            continue
        if info.flag_bits & 0x1:
            plan.error = "it is password-protected"
            return plan
        shown = "/".join(parts)
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            plan.other_skipped.append(shown + " (link)")
            continue
        try:
            for part in parts:
                safety.validate_name(part)
        except PathError:
            plan.other_skipped.append(shown)
            continue
        key = tuple(p.lower() for p in parts)
        if key in seen:
            plan.other_skipped.append(shown + " (duplicate name)")
            continue
        seen.add(key)
        if raw.endswith(("/", "\\")) or info.is_dir():
            plan.dirs.append(parts)
            continue
        suffixes = [s.lower() for s in PurePosixPath(parts[-1]).suffixes]
        if any(s in NEVER_OPEN for s in suffixes):
            plan.programs.append(shown)
            continue
        if info.file_size > 50 * 1024 * 1024 and info.file_size / max(info.compress_size, 1) > ratio:
            plan.error = "it looks like a zip bomb (it expands enormously)"
            return plan
        plan.files.append((info, parts))
        plan.total_bytes += info.file_size
        if len(plan.files) > max_files:
            plan.error = f"it has more than {max_files:,} files"
            return plan
        if plan.total_bytes > max_bytes:
            plan.error = f"it would unpack to more than {_human_size(max_bytes)}"
            return plan
    return plan


def _skip_note(plan: ArchivePlan) -> str:
    bits = []
    if plan.programs:
        bits.append(f"{len(plan.programs)} program/script file(s) will be skipped for safety: {_names(plan.programs)}")
    if plan.other_skipped:
        bits.append(f"{len(plan.other_skipped)} unusable entr{'y' if len(plan.other_skipped) == 1 else 'ies'} skipped")
    return "; ".join(bits)


def _extract(zf: zipfile.ZipFile, plan: ArchivePlan, dest: Path) -> int:
    """Write into dest.jarvis_part, then rename. Any failure removes the partial folder."""
    tmp = dest.with_name(dest.name + ".jarvis_part")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    root = tmp.resolve()
    written = 0
    try:
        for parts in plan.dirs:
            d = root.joinpath(*parts).resolve()
            if not d.is_relative_to(root):
                raise ValueError("unsafe folder path")
            d.mkdir(parents=True, exist_ok=True)
        for info, parts in plan.files:
            target = root.joinpath(*parts).resolve()
            if not target.is_relative_to(root):
                raise ValueError("unsafe file path")
            target.parent.mkdir(parents=True, exist_ok=True)
            size = 0
            with zf.open(info) as src, open(target, "wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > info.file_size:
                        raise ValueError("an entry is bigger than its header says")
                    out.write(chunk)
            try:
                stamp = time.mktime(tuple(info.date_time) + (0, 0, -1))
                os.utime(target, (stamp, stamp))
            except (OverflowError, ValueError, OSError):
                pass
            written += 1
        os.replace(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return written


# ------------------------------------------------------------------- tools
def list_archive(archive: str) -> str:
    """Peek inside a zip without extracting anything."""
    src, fuzzy, err = _locate(archive, ".zip")
    if err:
        return err
    if not src.is_file():
        return "❌ That's a folder, not a zip file."
    try:
        with zipfile.ZipFile(src) as zf:
            infos = zf.infolist()
            plan = plan_extract(infos)
    except zipfile.BadZipFile:
        return f"❌ {display_name(src.name)} isn't a valid zip file."
    except OSError as e:
        return f"❌ Couldn't read that archive: {e}"
    entries = [i for i in infos if not i.is_dir()]
    total = sum(i.file_size for i in entries)
    lines = [f"📦 {display_name(src)}: {len(entries)} files, {_human_size(total)} unpacked"]
    for i in entries[:20]:
        lines.append(f"  {display_name(i.filename)} ({_human_size(i.file_size)})")
    if len(entries) > 20:
        lines.append(f"  ... and {len(entries) - 20} more")
    if plan.error:
        lines.append(f"⚠️ I wouldn't extract this one: {plan.error}.")
    else:
        note = _skip_note(plan)
        if note:
            lines.append(f"⚠️ {note}.")
    return "\n".join(lines)


def unzip_file(archive: str, destination: str = "") -> str:
    """Extract a zip into a NEW folder (next to it by default). Asks first when needed."""
    src, fuzzy, err = _locate(archive, ".zip")
    if err:
        return err
    if not src.is_file():
        return "❌ That's a folder, not a zip file."
    try:
        with zipfile.ZipFile(src) as zf:
            plan = plan_extract(zf.infolist())
    except zipfile.BadZipFile:
        return (f"❌ {display_name(src.name)} isn't a valid zip file "
                "(other archive types like .rar and .7z aren't supported yet).")
    except OSError as e:
        return f"❌ Couldn't read that archive: {e}"
    if plan.error:
        return f"❌ I won't extract {display_name(src.name)}: {plan.error}."
    if not plan.files and not plan.dirs:
        note = _skip_note(plan)
        return "❌ There's nothing I'm allowed to extract from that archive." + (f" ({note})" if note else "")

    if destination.strip():
        d, err = _resolve(destination)
        if err:
            return err
        if d.exists() and not d.is_dir():
            return "❌ That destination is a file, not a folder."
        dest = unique_path(d / src.stem, True) if d.exists() else unique_path(d, True)
    else:
        dest = unique_path(src.parent / src.stem, True)
        if safety.check("mkdir", dest).decision == Decision.DENY:      # e.g. the zip sits in a read-only place
            dest = unique_path(config.SANDBOX / src.stem, True)

    free = shutil.disk_usage(_nearest_existing(dest.parent)).free
    if plan.total_bytes * 1.1 > free:
        return f"❌ Not enough free disk space (need about {_human_size(plan.total_bytes)})."

    desc = (f"extract {display_name(src)} ({len(plan.files)} files, {_human_size(plan.total_bytes)}) "
            f"into the new folder {display_name(dest)}")
    note = _skip_note(plan)
    if note:
        desc += f" ({note})"

    def run() -> str:
        if dest.exists():
            return f"❌ {display_name(dest)} already exists."
        try:
            with zipfile.ZipFile(src) as zf:
                count = _extract(zf, plan, dest)
        except (zipfile.BadZipFile, ValueError, RuntimeError, NotImplementedError) as e:
            return f"❌ Extraction stopped and nothing was kept: {e}"
        action_log.log_action("create", dst=str(dest))
        msg = f"✅ Extracted {count} files ({_human_size(plan.total_bytes)}) into {display_name(dest)}."
        if note:
            msg += f" Skipped: {note.split(': ', 1)[-1] if plan.programs else note}."
        return msg + " Say 'undo' to remove it."

    return _gate("mkdir", desc, [dest], run, force_confirm=fuzzy)


def _collect(src: Path, exclude: set) -> Tuple[List[Tuple[Path, str]], int, int, Optional[str]]:
    """Files to zip as (path, name inside the zip), plus (skipped_count, total_bytes, problem)."""
    max_files = _limit("MAX_ARCHIVE_FILES", 20_000)
    max_bytes = _limit("MAX_ARCHIVE_BYTES", 2 * 1024 ** 3)
    protected_names = {n.lower() for n in config.PROTECTED_NAMES}
    files: List[Tuple[Path, str]] = []
    skipped = total = 0

    def add(fp: Path, arc: str) -> Optional[str]:
        nonlocal total
        try:
            size = fp.stat().st_size
        except OSError:
            return None
        total += size
        files.append((fp, arc))
        if len(files) > max_files:
            return f"that has more than {max_files:,} files"
        if total > max_bytes:
            return f"that is bigger than {_human_size(max_bytes)}"
        return None

    if src.is_file():
        problem = add(src, src.name)
        return files, 0, total, problem
    for root, dirs, names in os.walk(src, followlinks=False):
        keep = []
        for d in dirs:
            dp = Path(root) / d
            if (d.lower() in protected_names or safety.is_sensitive_name(d) or dp.is_symlink()
                    or safety.classify(dp) == Zone.BLOCKED):
                skipped += 1
                continue
            keep.append(d)
        dirs[:] = keep
        for n in names:
            fp = Path(root) / n
            if safety.is_sensitive_name(n) or fp.is_symlink() or str(fp) in exclude:
                skipped += 1
                continue
            arc = (Path(src.name) / fp.relative_to(src)).as_posix()
            problem = add(fp, arc)
            if problem:
                return files, skipped, total, problem
    return files, skipped, total, None


def zip_files(source: str, name: str = "") -> str:
    """Zip a file or folder into a new .zip next to it (never overwrites)."""
    src, fuzzy, err = _locate(source)
    if err:
        return err
    base = (src.name if src.is_dir() else src.stem)
    if name.strip():
        fname = name.strip()
        if any(c in fname for c in "\\/"):
            return "❌ The zip name must be just a name, like backup.zip."
        if not fname.lower().endswith(".zip"):
            fname += ".zip"
        try:
            safety.validate_name(fname)
        except PathError as e:
            return f"❌ {e}"
    else:
        fname = base + ".zip"
    dest = unique_path(src.parent / fname)
    if safety.check("create", dest).decision == Decision.DENY:
        dest = unique_path(config.SANDBOX / fname)
    tmp = dest.with_name(dest.name + ".part")

    files, skipped, total, problem = _collect(src, {str(dest), str(tmp)})
    if problem:
        return f"❌ I won't zip {display_name(src.name)}: {problem}."
    if not files:
        return "❌ There's nothing I'm allowed to zip in there."

    desc = f"zip {display_name(src)} ({len(files)} files, {_human_size(total)}) into {display_name(dest)}"
    if skipped:
        desc += f" (leaving out {skipped} private or protected item{'s' if skipped != 1 else ''})"

    def run() -> str:
        if dest.exists():
            return f"❌ {display_name(dest)} already exists."
        written = failed = 0
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for fp, arc in files:
                    try:
                        zf.write(fp, arc)
                        written += 1
                    except OSError:
                        failed += 1
            os.replace(tmp, dest)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        action_log.log_action("create", dst=str(dest))
        msg = (f"✅ Zipped {written} files ({_human_size(total)} -> {_human_size(dest.stat().st_size)}) "
               f"into {display_name(dest)}.")
        if skipped:
            msg += f" Left out {skipped} private or protected item{'s' if skipped != 1 else ''}."
        if failed:
            msg += f" {failed} file(s) couldn't be read and were left out."
        return msg + " Say 'undo' to remove it."

    return _gate("create", desc, [dest], run, force_confirm=fuzzy)
