"""
trash.py - Jarvis's own trash folder. Deleted files and old versions go here, never
straight into oblivion, so 'undo' always has something to restore.
(Moving across drives is a copy + delete, so big files from C: to D: take a moment.)
"""
from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path

import jarvis_config as config


def _new_slot() -> Path:
    slot = config.TRASH_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}_{uuid.uuid4().hex[:6]}"
    slot.mkdir(parents=True, exist_ok=True)
    return slot


def move_to_trash(path: Path) -> Path:
    """Move a file or folder into the trash and return its new location."""
    dest = _new_slot() / path.name
    shutil.move(str(path), str(dest))
    return dest


def backup_copy(path: Path) -> Path:
    """Copy a file into the trash (used to keep the old version before overwriting)."""
    dest = _new_slot() / path.name
    shutil.copy2(path, dest)
    return dest
