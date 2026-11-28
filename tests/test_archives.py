"""
Phase 3D self-test (zip / unzip / organize).  Run from Project-Jarvis with the venv active:
    python tests/test_archives.py
Works inside sandbox/_archtest and cleans up. Includes deliberately MALICIOUS zips
(path tricks, zip bombs, fake links) to prove they are refused.
"""
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jarvis_config as config
from brain.archive_route import route_archive
from tools.fs import archives, basic_ops, finder, organizer
from tools.fs.confirm import confirm_manager
from tools.fs.finder import FileIndex

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok    {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


ROOT = config.SANDBOX / "_archtest"
S = "sandbox/_archtest/"


def make(rel, text="x", age=0):
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    t = time.time() - age
    os.utime(p, (t, t))
    return p


def craft(name, entries):
    """entries: list of (name, bytes) or (ZipInfo, bytes)."""
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry, data in entries:
            zf.writestr(entry, data)
    return path


try:
    shutil.rmtree(ROOT, ignore_errors=True)
    ROOT.mkdir(parents=True)
    config.ORGANIZE_MIN_AGE_SECONDS = 0

    print("\nZipping")
    make("proj_data/a.txt", "alpha")
    make("proj_data/sub/b.csv", "1,2")
    make("proj_data/notes.txt", "n")
    make("proj_data/.env", "SECRET=1")
    make("proj_data/id_rsa", "key")
    make("proj_data/.git/HEAD", "ref")
    out = archives.zip_files(S + "proj_data")
    z1 = ROOT / "proj_data.zip"
    check("zips a folder next to it (sandbox needs no question)", out.startswith("✅") and z1.exists())
    names = zipfile.ZipFile(z1).namelist()
    check("files are stored under the folder name", "proj_data/a.txt" in names and "proj_data/sub/b.csv" in names)
    check("secrets and .git are left out", not any(".env" in n or "id_rsa" in n or ".git" in n for n in names))
    check("the result says it left items out", "Left out 3" in out)
    out = archives.zip_files(S + "proj_data")
    check("a second zip never overwrites (adds ' (2)')", (ROOT / "proj_data (2).zip").exists() and "(2).zip" in out)
    basic_ops.undo_last()
    check("undo removes the new zip", not (ROOT / "proj_data (2).zip").exists() and z1.exists())
    archives.zip_files(S + "proj_data", name="backup")
    check("custom name gets .zip added", (ROOT / "backup.zip").exists())
    check("a bad zip name is refused", "just a name" in archives.zip_files(S + "proj_data", name="a/b"))
    archives.zip_files(S + "proj_data/notes.txt")
    check("a single file can be zipped", zipfile.ZipFile(ROOT / "proj_data" / "notes.zip").namelist() == ["notes.txt"])
    config.MAX_ARCHIVE_FILES = 2
    check("too many files is refused", "won't zip" in archives.zip_files(S + "proj_data") and "more than 2" in archives.zip_files(S + "proj_data"))
    del config.MAX_ARCHIVE_FILES
    check("protected folders are refused", "protected" in archives.zip_files("sandbox/../tools"))

    print("\nPeeking")
    peek = archives.list_archive(S + "proj_data.zip")
    check("list_archive shows count and names", "3 files" in peek and "a.txt" in peek)

    print("\nUnzipping")
    out = archives.unzip_file(S + "proj_data.zip")
    d2 = ROOT / "proj_data (2)"
    check("extracts into a NEW folder, never merging into the existing one", d2.is_dir() and (d2 / "proj_data" / "a.txt").read_text() == "alpha")
    check("the original folder was not touched", (ROOT / "proj_data" / "a.txt").read_text() == "alpha")
    basic_ops.undo_last()
    check("undo removes the extracted folder", not d2.exists())

    print("\nMalicious zips are refused")
    evil = {
        "../evil.txt": "dotdot",
        "/abs/evil.txt": "absolute",
        "C:\\evil.txt": "drive",
        "ok/../../evil.txt": "nested dotdot",
        "..\\evil.txt": "backslash dotdot",
    }
    for entry, label in evil.items():
        craft("evil.zip", [(entry, b"pwned")])
        out = archives.unzip_file(S + "evil.zip")
        check(f"refuses {label} ({entry!r})", out.startswith("❌") and "won't extract" in out)
    check("nothing was written outside the folder", not (ROOT / "evil.txt").exists() and not (ROOT.parent / "evil.txt").exists()
          and not (ROOT.parent.parent / "evil.txt").exists() and not list(ROOT.glob("evil (*")))
    craft("bomb.zip", [("zeros.bin", b"\0" * (60 * 1024 * 1024))])
    out = archives.unzip_file(S + "bomb.zip")
    check("refuses a zip bomb (60 MB of zeros in a few KB)", "zip bomb" in out and not (ROOT / "bomb").exists())
    craft("many.zip", [(f"f{i}.txt", b"x") for i in range(5)])
    config.MAX_ARCHIVE_FILES = 3
    check("refuses too many files", "more than 3" in archives.unzip_file(S + "many.zip"))
    del config.MAX_ARCHIVE_FILES
    fake = zipfile.ZipInfo("secret.txt")
    fake.flag_bits = 0x1
    check("password-protected archives are refused", archives.plan_extract([fake]).error == "it is password-protected")
    (ROOT / "notreal.zip").write_text("this is not a zip")
    check("a non-zip file named .zip is refused", "isn't a valid zip" in archives.unzip_file(S + "notreal.zip"))

    print("\nPrograms and links inside zips")
    link = zipfile.ZipInfo("link_to_passwd")
    link.external_attr = (0o120777 << 16)
    craft("mixed.zip", [
        ("setup.exe", b"MZ"), ("run.bat", b"x"), ("installer.msi", b"x"), ("inv.pdf.exe", b"MZ"),
        ("tool.py", b"print(1)"), ("docs/readme.txt", b"hi"), (link, b"/etc/passwd"),
        ("A.txt", b"1"), ("a.txt", b"2"),
    ])
    out = archives.unzip_file(S + "mixed.zip")
    mixed = ROOT / "mixed"
    check("extracts the safe files", (mixed / "tool.py").exists() and (mixed / "docs" / "readme.txt").exists())
    check("does NOT extract .exe/.bat/.msi (even double extensions)",
          not any(p.suffix.lower() in (".exe", ".bat", ".msi") for p in mixed.rglob("*")))
    check("does NOT create the link entry", not (mixed / "link_to_passwd").exists())
    check("case-clashing names keep only one copy", len([p for p in mixed.iterdir() if p.name.lower() == "a.txt"]) == 1)
    check("the message says what was skipped", "Skipped" in out and "setup.exe" in out)
    basic_ops.undo_last()

    print("\nExtraction is all-or-nothing")
    real_replace = archives.os.replace
    archives.os.replace = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
    out = archives.unzip_file(S + "proj_data.zip")
    archives.os.replace = real_replace
    check("a failure leaves no half-extracted folder", out.startswith("❌") and not list(ROOT.glob("*.jarvis_part")) and not (ROOT / "proj_data (2)").exists())

    print("\nConfirmation rules")
    out = archives.unzip_file(S + "proj_data.zip", "downloads/jarvis_selftest_out")
    check("extracting into your personal folders asks first", "shall I extract" in out and confirm_manager.has_pending())
    check("'no' cancels and nothing is created", "Cancelled" in confirm_manager.handle("no") and not (config.FOLDER_ALIASES["downloads"] / "jarvis_selftest_out").exists())
    craft("invoices.zip", [("march.txt", b"m"), ("april.txt", b"a")])
    idx = FileIndex(db_path=ROOT.parent / "_archtest_index.db", roots=[ROOT], priority_roots=[])
    idx.scan_once()
    finder._INDEX = idx
    out = archives.unzip_file("invoices")
    check("a zip found by NAME always asks first", "shall I extract" in out and not (ROOT / "invoices").exists())
    done = confirm_manager.handle("yes ma'am")
    check("'yes' extracts it", done.startswith("✅") and (ROOT / "invoices" / "march.txt").exists())
    check("zip of a fuzzy-found folder asks first", "shall I zip" in archives.zip_files("proj data") and confirm_manager.has_pending())
    confirm_manager.handle("no")

    print("\nOrganizing")
    M = ROOT / "messy"
    for name in ["photo1.jpg", "photo2.PNG", "report.pdf", "data.csv", "slides.pptx", "song.mp3",
                 "movie.mkv", "backup.zip", "setup.exe", "main.py", "weird.xyz", ".env",
                 "my_passwords.txt", "download.crdownload"]:
        make(f"messy/{name}", "x")
    make("messy/keep_me/inner.txt")
    make("messy/Images/photo1.jpg", "already here")
    before = sorted(p.name for p in M.iterdir())
    out = organizer.organize_folder(S + "messy")
    check("shows a plan first", out.startswith("Here's my plan") and "Shall I go ahead?" in out)
    check("the plan names categories", "Images" in out and "Documents" in out and "Installers" in out)
    check("the plan says what it leaves alone", "leave alone" in out and "recognise" in out and "private-looking" in out)
    check("nothing moved before yes", sorted(p.name for p in M.iterdir()) == before)
    check("'no' cancels", "Cancelled" in confirm_manager.handle("no") and sorted(p.name for p in M.iterdir()) == before)
    organizer.organize_folder(S + "messy")
    out = confirm_manager.handle("yes")
    check("'yes' moves the files", out.startswith("✅ Moved"))
    check("images/documents/etc. went to category folders",
          (M / "Images" / "photo2.PNG").exists() and (M / "Documents" / "report.pdf").exists()
          and (M / "Spreadsheets" / "data.csv").exists() and (M / "Installers" / "setup.exe").exists()
          and (M / "Code" / "main.py").exists() and (M / "Archives" / "backup.zip").exists())
    check("a name clash gets (2), the existing file is untouched",
          (M / "Images" / "photo1 (2).jpg").exists() and (M / "Images" / "photo1.jpg").read_text() == "already here")
    check("unknown, secret, partial files and folders stay put",
          all((M / n).exists() for n in ["weird.xyz", ".env", "my_passwords.txt", "download.crdownload", "keep_me"]))
    undo = basic_ops.undo_last()
    check("ONE undo puts every file back", "Undone" in undo and sorted(p.name for p in M.iterdir()) == before)
    check("...and removes the folders it created", not (M / "Documents").exists() and (M / "Images" / "photo1.jpg").exists())
    organizer.organize_folder(S + "messy", "date")
    confirm_manager.handle("yes")
    month = time.strftime("%Y-%m")
    check("by date uses YYYY-MM folders", (M / month / "report.pdf").exists())
    basic_ops.undo_last()
    out = organizer.organize_folder(S + "messy", "by type and date")
    check("'both' nests type then month", f"Documents / {month}" in out)
    confirm_manager.handle("yes")
    check("both: files land in Type/Month", (M / "Documents" / month / "report.pdf").exists())
    basic_ops.undo_last()
    config.ORGANIZE_MIN_AGE_SECONDS = 3600
    out = organizer.organize_folder(S + "messy")
    check("files modified a moment ago are left alone", out.startswith("There's nothing to organize") and "modified in the last" in out)
    config.ORGANIZE_MIN_AGE_SECONDS = 0
    config.ORGANIZE_MAX_FILES = 2
    check("a per-run cap is mentioned", "over my per-run limit" in organizer.organize_folder(S + "messy"))
    confirm_manager.clear()
    del config.ORGANIZE_MAX_FILES
    organizer.organize_folder(S + "messy")
    (M / "report.pdf").unlink()
    out = confirm_manager.handle("yes")
    check("a file that vanished before 'yes' is skipped, the rest still move", "couldn't be moved" in out and (M / "Images" / "photo2.PNG").exists())
    basic_ops.undo_last()

    make("proj/requirements.txt", "flask")
    make("proj/app.py", "print(1)")
    check("refuses project folders", "looks like a project folder" in organizer.organize_folder(S + "proj"))
    check("refuses a whole drive", "whole drive" in organizer.organize_folder(Path(config.SANDBOX).anchor))
    check("refuses folders outside the allowed zones", "only organize" in organizer.organize_folder(str(config.HOME)))
    check("refuses a file", "That's a file" in organizer.organize_folder(S + "messy/weird.xyz"))
    make("unk/a.xyz")
    make("unk/b.qqq")
    out = organizer.organize_folder(S + "unk")
    check("a folder of unrecognised types says there's nothing to do",
          out.startswith("There's nothing to organize") and "recognise" in out and not confirm_manager.has_pending())

    print("\nRouter rules")
    calls = []
    archives.unzip_file = lambda a, d="": calls.append(("unzip", a, d)) or "u"
    archives.zip_files = lambda s, n="": calls.append(("zip", s)) or "z"
    archives.list_archive = lambda a: calls.append(("peek", a)) or "p"
    organizer.organize_folder = lambda p, by="type": calls.append(("org", p, by)) or "o"
    route_archive("unzip the invoices zip")
    check("'unzip the invoices zip'", calls[-1] == ("unzip", "invoices zip", ""))
    route_archive("Jarvis, please extract my project.zip to documents/work")
    check("unzip with a destination", calls[-1] == ("unzip", "project.zip", "documents/work"))
    route_archive("zip my demolearn folder")
    check("'zip my demolearn folder'", calls[-1] == ("zip", "demolearn folder"))
    route_archive("organize my downloads by date")
    check("organize with a mode", calls[-1] == ("org", "downloads", "date"))
    route_archive("tidy up the downloads folder")
    check("'tidy up the downloads folder'", calls[-1] == ("org", "downloads", "type"))
    route_archive("what's in the invoices zip?")
    check("'what's in the invoices zip?' peeks", calls[-1] == ("peek", "invoices zip"))
    n = len(calls)
    for t in ["what's in my schedule", "remember to zip the file", "hello jarvis", "what time is it", "find my resume"]:
        check(f"'{t}' is not an archive command", route_archive(t) is None)
    check("no stray calls for non-archive text", len(calls) == n)
finally:
    confirm_manager.clear()
    for attr in ("ORGANIZE_MIN_AGE_SECONDS", "ORGANIZE_MAX_FILES", "MAX_ARCHIVE_FILES"):
        if hasattr(config, attr):
            delattr(config, attr)
    shutil.rmtree(ROOT, ignore_errors=True)
    for ext in ("", "-wal", "-shm"):
        try:
            Path(str(ROOT.parent / "_archtest_index.db") + ext).unlink()
        except OSError:
            pass

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
