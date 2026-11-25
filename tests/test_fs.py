"""
Phase 3A self-test.
Run from the Project-Jarvis folder with the venv active:   python tests/test_fs.py
It works inside sandbox/_selftest and cleans up after itself. (Its trash/undo entries stay
in jarvis_trash/ and the file_actions table; that's harmless.)
"""
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jarvis_config as config
from brain.prompts import looks_like_file_request
from tools.fs import basic_ops, safety
from tools.fs.confirm import confirm_manager, interpret
from tools.fs.safety import Decision, PathError, Zone

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok    {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


sb = config.SANDBOX
root = config.PROJECT_ROOT

print("\nSafety rules")
check("sandbox file is in the sandbox zone", safety.classify(sb / "a.txt") == Zone.SANDBOX)
check(".env is blocked", safety.classify(root / ".env") == Zone.BLOCKED)
check(".env inside the sandbox is blocked too", safety.classify(sb / ".env") == Zone.BLOCKED)
check("project code is blocked", safety.classify(root / "agent" / "agent.py") == Zone.BLOCKED)
check("trash folder is blocked", safety.classify(config.TRASH_DIR / "x.txt") == Zone.BLOCKED)
check("sandbox/../.env resolves to blocked", safety.classify(safety.resolve_path("sandbox/../.env")) == Zone.BLOCKED)
check("sandbox/../agent escape is blocked", safety.classify(safety.resolve_path("sandbox/../agent/agent.py")) == Zone.BLOCKED)
check("private key names are blocked", safety.classify(sb / "id_rsa") == Zone.BLOCKED)
check("bare name resolves into the sandbox", safety.resolve_path("notes.txt") == (sb / "notes.txt").resolve())
check("downloads alias resolves", safety.classify(safety.resolve_path("downloads/x.pdf")) == Zone.USER)
probe = config.HOME / "jarvis_zone_probe.txt"
check("unlisted folders are read-only (read ok)", safety.check("read", probe).decision == Decision.ALLOW)
check("unlisted folders are read-only (write denied)", safety.check("write", probe).decision == Decision.DENY)
check("create in sandbox is allowed", safety.check("create", sb / "new.txt").decision == Decision.ALLOW)
check("delete always asks", safety.check("delete", sb / "new.txt").decision == Decision.CONFIRM)
check("user-zone create asks", safety.check("create", safety.resolve_path("downloads/new.txt")).decision == Decision.CONFIRM)
check("sandbox root can't be deleted", safety.check("delete", sb).decision == Decision.DENY)
check("creating .bat is denied", safety.check("create", sb / "x.bat").decision == Decision.DENY)
check("renaming into .exe is denied", safety.check("rename", sb / "a.txt", sb / "a.exe").decision == Decision.DENY)
check("moving an existing .exe is allowed", safety.check("move", sb / "a.exe", sb / "b" / "a.exe").decision == Decision.ALLOW)
try:
    safety.resolve_path("a\x0bb.txt")
    check("control characters are rejected", False)
except PathError:
    check("control characters are rejected", True)
if os.name == "nt":
    check("C:\\Windows is blocked", safety.classify(Path(r"C:\Windows\System32\notepad.exe")) == Zone.BLOCKED)
    check("AppData is blocked", safety.classify(config.HOME / "AppData" / "Local" / "x") == Zone.BLOCKED)
    try:
        safety.resolve_path(r"\\server\share\x.txt")
        check("network paths are rejected", False)
    except PathError:
        check("network paths are rejected", True)

print("\nConfirmation words")
for w in ["yes", "yes ma'am", "ok", "okay jarvis", "do it", "go ahead", "yes please"]:
    check(f"'{w}' means yes", interpret(w) == "yes")
for w in ["no", "cancel", "don't", "no do not delete it"]:
    check(f"'{w}' means no", interpret(w) == "no")
for w in ["what time is it", "ok what time is it", "maybe", "delete everything", "yes but not the second one please"]:
    check(f"'{w}' is NOT an answer", interpret(w) is None)

print("\nFile hint routing")
for w in ["list my downloads", "rename notes.txt to todo.txt", "undo that", "make a folder called x"]:
    check(f"'{w}' gets file tools", looks_like_file_request(w))
for w in ["what time is it", "add a task to buy milk", "remember my exam is friday"]:
    check(f"'{w}' does not", not looks_like_file_request(w))

print("\nFile operations (inside sandbox/_selftest)")
T = "sandbox/_selftest"
tdir = sb / "_selftest"
try:
    out = basic_ops.make_folder(T)
    check("make_folder works", tdir.is_dir())
    out = basic_ops.create_file(f"{T}/a.txt", "hello")
    check("create_file works", (tdir / "a.txt").read_text() == "hello")
    out = basic_ops.create_file(f"{T}/a.txt", "again")
    check("create_file never overwrites", "already exists" in out and (tdir / "a.txt").read_text() == "hello")
    basic_ops.append_file(f"{T}/a.txt", "world")
    check("append_file adds a new line", (tdir / "a.txt").read_text() == "hello\nworld\n")
    check("read_file shows content", "world" in basic_ops.read_file(f"{T}/a.txt"))
    check("list_files shows the file", "a.txt" in basic_ops.list_files(T))
    check("file_info works", "Size" in basic_ops.file_info(f"{T}/a.txt"))
    check("read_file refuses .env", "protected" in basic_ops.read_file(".env"))
    check("read_file refuses ../ escape", "protected" in basic_ops.read_file("sandbox/../.env"))

    basic_ops.rename_file(f"{T}/a.txt", "b.txt")
    check("rename_file works", (tdir / "b.txt").exists() and not (tdir / "a.txt").exists())
    check("rename refuses folders in the name", "just a name" in basic_ops.rename_file(f"{T}/b.txt", "x/y.txt"))
    basic_ops.make_folder(f"{T}/sub")
    basic_ops.move_file(f"{T}/b.txt", f"{T}/sub/")
    check("move_file works", (tdir / "sub" / "b.txt").exists())
    check("undo moves it back", "Undone" in basic_ops.undo_last() and (tdir / "b.txt").exists())

    # delete needs a yes
    out = basic_ops.delete_file(f"{T}/b.txt")
    check("delete asks first", "shall I" in out and (tdir / "b.txt").exists() and confirm_manager.has_pending())
    check("'no' cancels", "Cancelled" in confirm_manager.handle("no") and (tdir / "b.txt").exists())
    basic_ops.delete_file(f"{T}/b.txt")
    check("an unrelated message drops the pending delete", confirm_manager.handle("what time is it") is None
          and not confirm_manager.has_pending() and (tdir / "b.txt").exists())
    basic_ops.delete_file(f"{T}/b.txt")
    confirm_manager.handle("yes")
    check("'yes' deletes (to trash)", not (tdir / "b.txt").exists())
    check("undo restores the deleted file", "Undone" in basic_ops.undo_last() and (tdir / "b.txt").exists())

    # overwrite keeps the old version
    out = basic_ops.write_file(f"{T}/b.txt", "NEW")
    check("overwrite asks first", "shall I" in out and (tdir / "b.txt").read_text() == "hello\nworld\n")
    confirm_manager.handle("yes")
    check("overwrite happens after yes", (tdir / "b.txt").read_text() == "NEW")
    basic_ops.undo_last()
    check("undo restores the old version", (tdir / "b.txt").read_text() == "hello\nworld\n")

    # nested creation is one undo
    basic_ops.create_file(f"{T}/deep/er/c.txt", "x")
    check("missing parent folders are created", (tdir / "deep" / "er" / "c.txt").exists())
    basic_ops.undo_last()
    check("one undo removes the file and the new folders", not (tdir / "deep").exists())

    # two risky actions in one turn
    basic_ops.delete_file(f"{T}/b.txt")
    out = basic_ops.delete_file(f"{T}/sub")
    check("two pending actions share one question", "2 actions" in out)
    confirm_manager.handle("yes")
    check("one yes runs both", not (tdir / "b.txt").exists() and not (tdir / "sub").exists())
finally:
    confirm_manager.clear()
    shutil.rmtree(tdir, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
