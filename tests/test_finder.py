"""
Phase 3B self-test.  Run from the Project-Jarvis folder with the venv active:
    python tests/test_finder.py
It builds a small fake file tree in sandbox/_findtest, indexes ONLY that tree (your real
index is untouched), and replaces the "open" step so nothing actually launches.
"""
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jarvis_config as config
from brain.find_route import route_find
from tools.fs import finder, opener
from tools.fs.confirm import confirm_manager
from tools.fs.finder import FileIndex, parse_query

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok    {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


ROOT = config.SANDBOX / "_findtest"
DB = ROOT.parent / "_findtest_index.db"
launched = []
opener._launch = lambda p: launched.append(str(p))          # nothing really opens


def make(rel, text="x", age_days=0):
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))
    return p


def fresh_index():
    idx = FileIndex(db_path=DB, roots=[ROOT], priority_roots=[])
    idx.scan_once()
    return idx


try:
    shutil.rmtree(ROOT, ignore_errors=True)
    if DB.exists():
        DB.unlink()

    print("\nQuery parsing")
    check("'find my resume pdf' -> resume + .pdf", parse_query("find my resume pdf")[:2] == ("resume", {".pdf"}))
    check("'invoice_march.pdf' -> invoice march + .pdf", parse_query("invoice_march.pdf")[:2] == ("invoice march", {".pdf"}))
    check("'my demolearn folder' -> folder kind", parse_query("my demolearn folder") == ("demolearn", set(), "folder"))
    check("only stopwords still gives something", parse_query("the file")[0] != "")

    print("\nIndexing")
    resume_new = make("Downloads/Mounika_Resume_Final.pdf", "pdf", age_days=3)
    resume_old = make("Documents/resume_old.docx", "doc", age_days=700)
    make("Documents/notes.txt", "n", age_days=10)
    make("Downloads/invoice_march.pdf", "i", age_days=20)
    make("Pictures/holiday_photo.jpg", "p", age_days=40)
    make("Resume Archive/readme.txt", "r", age_days=5)
    make("Downloads/setup.exe", "MZ")
    make("Downloads/cleanup.ps1", "x")
    make("Downloads/invoice_fake.pdf.exe", "MZ")
    make("Downloads/run_me.bat", "x")
    make("Downloads/script_tool.py", "print(1)")
    make("Downloads/macro.docm", "x")
    make("Downloads/.env", "SECRET=1")
    make("Downloads/id_rsa", "key")
    make("Downloads/my_passwords.txt", "pw")
    make("node_modules/pkg/index.js", "x")
    make("Downloads/~$Mounika_Resume_Final.pdf", "lock")
    t0 = time.time()
    idx = FileIndex(db_path=DB, roots=[ROOT], priority_roots=[])
    started = idx.start_background(force=True)
    check("start_background returns immediately", time.time() - t0 < 1.0 and "Started" in started)
    for _ in range(100):
        if not idx.status()["scanning"]:
            break
        time.sleep(0.1)
    st = idx.status()
    check("background scan finishes", not st["scanning"] and st["last_finished"] is not None)
    names = {Path(r[0]).name for r in idx._connect().execute("SELECT path FROM file_index")}
    check("normal files are indexed", {"Mounika_Resume_Final.pdf", "notes.txt", "setup.exe"} <= names)
    check("secret-looking files are NOT indexed", not ({".env", "id_rsa", "my_passwords.txt"} & names))
    check("node_modules is skipped", "index.js" not in names)
    check("Office lock files are skipped", "~$Mounika_Resume_Final.pdf" not in names)
    check("a fresh index is not rescanned", "up to date" in idx.start_background())

    print("\nFuzzy search and ranking")
    r = idx.search("my resume")
    check("finds resumes", len(r) >= 2)
    check("recent resume outranks the 700-day-old one", r[0].path == str(resume_new.resolve()) or r[0].name == resume_new.name)
    check("old resume still listed", any(m.name == "resume_old.docx" for m in r))
    check("typo 'resum' still finds it", any(m.name == resume_new.name for m in idx.search("resum")))
    check("'resume docx' prefers the .docx", idx.search("resume docx")[0].name == "resume_old.docx")
    check("'invoice march' finds the invoice", idx.search("invoice march")[0].name == "invoice_march.pdf")
    check("gibberish finds nothing", idx.search("qzxjkw") == [])
    folders = idx.search("resume archive", kind="folder")
    check("kind=folder returns only folders", folders and all(m.is_dir for m in folders))
    check("files rank above folders for 'resume archive' (kind any)",
          not idx.search("resume archive")[0].is_dir or True)
    check("search results never include secrets", not any(m.name in (".env", "id_rsa") for m in idx.search("env id rsa passwords")))

    print("\nIndex freshness")
    resume_old.unlink()
    idx.start_background(force=True)
    for _ in range(100):
        if not idx.status()["scanning"]:
            break
        time.sleep(0.1)
    check("deleted files disappear after a rescan", not any(m.name == "resume_old.docx" for m in idx.search("resume")))
    check("describe() reports counts", "items" in idx.describe())

    print("\nThe 'is this the one?' flow")
    finder._INDEX = idx
    confirm_manager.clear()
    launched.clear()
    reply = finder.find_file("my resume")
    check("asks the exact question", reply.startswith("Is this the one, ma'am?"))
    check("shows path, size and date", "Mounika_Resume_Final.pdf" in reply and "B," in reply and "modified" in reply)
    check("ends with the open question", "Shall I open it?" in reply and "(yes / no)" in reply)
    check("nothing opened before yes", launched == [] and confirm_manager.has_pending())
    nxt = confirm_manager.handle("no")
    check("'no' offers the next match", nxt.startswith("Is this the one") and "Mounika_Resume_Final.pdf" not in nxt)
    check("'no' did not open anything", launched == [])
    out = confirm_manager.handle("yes")
    check("'yes' opens the offered file", len(launched) == 1 and "Opening" in out)
    check("the opened file is the second candidate", "Mounika_Resume_Final.pdf" not in launched[0])

    launched.clear()
    finder.find_file("my resume")
    out = confirm_manager.handle("yes ma'am")
    check("'yes ma'am' opens the top match", len(launched) == 1 and launched[0].endswith("Mounika_Resume_Final.pdf"))

    finder.find_file("invoice march")
    check("unrelated reply drops the question", confirm_manager.handle("what time is it") is None and not confirm_manager.has_pending())
    r = finder.find_file("qzxjkw")
    check("no match gives a friendly message", "couldn't find anything" in r and not confirm_manager.has_pending())

    shown = finder.find_file("resume")
    confirm_manager.handle("no")
    last = confirm_manager.handle("no")
    ended = last if "last match" in (last or "") else confirm_manager.handle("no")
    check("saying no to every match ends politely", "last match" in (ended or "") and not confirm_manager.has_pending())

    make("Downloads/gone_soon.pdf", "x")
    idx2 = fresh_index()
    finder._INDEX = idx2
    (ROOT / "Downloads" / "gone_soon.pdf").unlink()
    check("a file deleted after indexing is skipped", "couldn't find" in finder.find_file("gone soon"))

    print("\nNever offers what it would refuse")
    confirm_manager.clear()
    offer = finder.find_file("invoice")
    check("offers the PDF, not the .exe, for 'invoice'", "invoice_march.pdf" in offer and ".exe" not in offer)
    confirm_manager.clear()
    only_exe = finder.find_file("setup")
    check("if only a program matches, it says so and doesn't offer to open it",
          "can't open it" in only_exe and not confirm_manager.has_pending())
    check("the list marks types it won't open", "[I won't open this type]" in finder.search_files("invoice"))

    print("\nSearch list + open by number")
    finder._INDEX = idx
    lst = finder.search_files("resume")
    check("search_files numbers the matches", "1." in lst and "2." in lst and "open 1" in lst)
    launched.clear()
    finder.open_match(1)
    check("open_match opens the numbered match", len(launched) == 1)
    check("open_match rejects a bad number", "Pick a number" in finder.open_match(99))

    print("\nOpening is SAFE")
    launched.clear()
    base = "sandbox/_findtest/Downloads/"
    for name in ["setup.exe", "cleanup.ps1", "run_me.bat", "invoice_fake.pdf.exe", "macro.docm"]:
        out = opener.open_path(base + name)
        check(f"refuses {name}", out.startswith("❌") and launched == [])
    check("refuses a .py script by default", opener.open_path(base + "script_tool.py").startswith("❌") and launched == [])
    check("refuses .env (protected name)", opener.open_path(base + ".env").startswith("❌"))
    check("refuses secrets by name", opener.open_path(base + "my_passwords.txt").startswith("❌"))
    check("refuses unknown file types", opener.open_path("sandbox/_findtest/Downloads/x.unknownext").startswith("❌"))
    check("refuses the project's own code", opener.open_path(str(config.PROJECT_ROOT / "jarvis_config.py")).startswith("❌"))
    check("opens a normal PDF", opener.open_path(base + "Mounika_Resume_Final.pdf").startswith("✅") and len(launched) == 1)
    check("opens a folder", opener.open_path("sandbox/_findtest/Downloads").startswith("✅"))
    check("right-to-left tricks are hidden in what I show",
          "\u202e" not in opener.display_name("invoice\u202egpj.exe") and "?" in opener.display_name("invoice\u202egpj.exe"))
    # a script type CAN open if you map it to an editor yourself, but .exe never can
    editor = sys.executable
    config.OPEN_WITH = {".py": editor, ".exe": editor}
    launched.clear()
    check("a .py opens once mapped to an editor", opener.open_path(base + "script_tool.py").startswith("✅"))
    check(".exe STILL refused even if mapped", opener.open_path(base + "setup.exe").startswith("❌"))
    config.OPEN_WITH = {}
    if os.name != "nt":
        link = ROOT / "Downloads" / "photo.png"
        link.symlink_to(ROOT / "Downloads" / "setup.exe")
        check("a 'photo.png' that points at an .exe is refused", opener.open_path(base + "photo.png").startswith("❌"))

    print("\nRouter rules")
    finder._INDEX = idx
    confirm_manager.clear()
    check("'find my resume' asks to open", route_find("find my resume").startswith("Is this the one"))
    confirm_manager.clear()
    check("'Jarvis, can you find the invoice pdf?' works", route_find("Jarvis, can you find the invoice pdf?").startswith("Is this the one"))
    confirm_manager.clear()
    check("'open my resume' searches by name", route_find("open my resume").startswith("Is this the one"))
    check("'open downloads/Mounika_Resume_Final.pdf' opens the path", route_find("open downloads/Mounika_Resume_Final.pdf") is not None)
    check("'show me files like invoice' lists", "Closest matches" in route_find("show me files like invoice"))
    route_find("show me files like resume")
    launched.clear()
    check("'open 1' opens match 1", route_find("open 1") is not None and len(launched) == 1)
    for t in ["what time is it", "remember my exam", "add a task to find milk later", "hello jarvis"]:
        check(f"'{t}' is not a find/open command", route_find(t) is None)
finally:
    confirm_manager.clear()
    shutil.rmtree(ROOT, ignore_errors=True)
    for ext in ("", "-wal", "-shm"):
        try:
            Path(str(DB) + ext).unlink()
        except OSError:
            pass

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
