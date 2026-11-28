"""
Memory / personality / "it" self-test.  Run from Project-Jarvis with the venv active:
    python tests/test_conversation.py
No real AI model is used: a scripted fake model stands in, so this checks Jarvis's own logic
(what gets sent to the model, what is handled in code). It works in sandbox/_convtest and cleans up.
"""
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jarvis_config as config
from agent import agent as agent_mod
from brain.conversation import NO_FOCUS, ChatMemory, resolve_reference, social_reply
from brain.prompts import CHAT_SHOTS, CHAT_SYSTEM, choose_mode
from tools.fs import finder, focus, opener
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


class FirstChoice:                       # makes random replies predictable
    def choice(self, seq):
        return seq[0]


ROOT = config.SANDBOX / "_convtest"               # scratch folder for the unit tests
DB = config.PROJECT_ROOT / "memory" / "_convtest_index.db"
SB = config.SANDBOX                               # the agent replay works in the sandbox root, like you do
CV = ["_cv_data", "_cv_data.zip", "_cv_data (2)", "_cv_notes.txt", "_cv_todo.txt", "_cv_Resume_Final.pdf",
      "_cv_Resume_Final.zip"]
launched = []
opener._launch = lambda p: launched.append(str(p))

try:
    shutil.rmtree(ROOT, ignore_errors=True)
    ROOT.mkdir(parents=True)

    print("\nChat memory window")
    mem = ChatMemory()
    for i in range(10):
        mem.add(f"question {i}", f"answer {i}")
    w = mem.window()
    check("keeps at most 8 messages (4 exchanges)", len(w) == 8)
    check("drops the OLDEST exchange first, keeps order", w[0]["content"] == "question 6" and w[-1]["content"] == "answer 9")
    check("alternates user/assistant", [m["role"] for m in w] == ["user", "assistant"] * 4)
    mem.clear()
    mem.add("x" * 1000, "y" * 1000)
    check("very long messages are trimmed", all(len(m["content"]) <= 320 for m in mem.window()))
    mem.clear()
    for i in range(4):
        mem.add("q" * 230, "a" * 300)
    check("total size stays under the character budget", sum(len(m["content"]) for m in mem.window()) <= 1400)

    print("\nPersonality: instant in-character replies")
    rng = FirstChoice()
    for t in ["goodboy", "Thanks Jarvis!", "thank you so much", "good job", "nice work ma'am", "well done"]:
        check(f"'{t}' gets a gracious reply", social_reply(t, rng=rng) == "Always a pleasure, ma'am.")
    morning = social_reply("hello", now=datetime(2026, 1, 1, 9), rng=rng)
    check("greeting knows the time of day", morning.startswith("Good morning") and social_reply("hey jarvis", now=datetime(2026, 1, 1, 20), rng=rng).startswith("Good evening"))
    check("'how are you?' gets a witty answer", "operational" in social_reply("how are you?", rng=rng))
    check("'what can you do' lists abilities", "zip" in social_reply("what can you do", rng=rng))
    check("'who are you' answers", "Jarvis" in social_reply("who are you", rng=rng))
    check("'you there?' answers", social_reply("you there?", rng=rng) == "Always, ma'am.")
    check("'good night' answers", "ma'am" in social_reply("good night", rng=rng))
    for t in ["thanks for nothing, now delete it", "hello world program in python", "what time is it", "good",
              "help me write a for loop", "nice try", "zip my sandbox", "how are you feeling about python"]:
        check(f"'{t}' is NOT small talk", social_reply(t, rng=rng) is None)

    print("\nChoosing chat vs tools")
    expect = {
        "how do I write a for loop in python?": "chat", "tell me a joke": "chat", "and a while loop?": "chat",
        "what does that mean": "chat", "i'm bored": "chat", "explain recursion": "chat",
        "remember my exam is friday": "base", "add a task to buy milk": "base", "what do you remember": "base",
        "what time is it": "base", "what's 3 + 4": "base", "list my tasks": "base",
        "add a task to read report.pdf": "base", "remove task 3": "base",
        "read .env": "files", "list my downloads": "files", "create notes.txt with hi": "files",
        "delete todo.txt": "files", "unzip the project zip": "files", "find my resume": "files", "undo": "files",
    }
    for text, mode in expect.items():
        check(f"'{text}' -> {mode}", choose_mode(text) == mode)

    print("\nFocus: what does 'it' mean?")
    check("pronoun-only text is recognised", all(focus.is_pronoun_only(t) for t in ["it", "That", "this file", "the zip", "them", "that one"]))
    check("real names are not", not any(focus.is_pronoun_only(t) for t in ["resume", "invoice zip", "sandbox", "it support", ""]))
    f = focus.Focus()
    a, b = ROOT / "a.txt", ROOT / "b.txt"
    a.write_text("a")
    b.write_text("b")
    f.begin_command(); f.on_action("create", None, str(a)); f.end_command()
    check("one change -> focus is its result", f.path == a)
    f.begin_command(); f.note(b); f.end_command()
    check("no change -> focus is the first path you named", f.path == b)
    f.begin_command(); f.on_action("mkdir", None, str(ROOT / "d")); f.on_action("create", None, str(a)); f.end_command()
    check("new folders don't steal focus from the file made inside", f.path == a)
    f.begin_command(); f.note(ROOT); f.on_action("move", str(a), str(ROOT / "x" / "a.txt")); f.on_action("move", str(b), str(ROOT / "x" / "b.txt")); f.end_command()
    check("a batch (organize) -> focus is the folder you named", f.path == ROOT)
    f.begin_command(); f.on_action("delete", str(a), None); f.end_command()
    check("delete clears the focus", f.path is None)
    f.path, f.set_at = a, time.time() - 31 * 60
    check("focus expires after 30 minutes", f.current() is None)
    f.path, f.set_at = ROOT / "gone.txt", time.time()
    check("a vanished file is not 'it'", f.current() is None)

    print("\nResolving 'it' (with recorded tool calls)")
    calls = []
    tools = {n: (lambda n: lambda **kw: calls.append((n, kw)) or f"<{n}>")(n) for n in
             ["list_archive", "list_files", "read_file", "open_file", "unzip_file", "zip_files", "delete_file",
              "organize_folder", "rename_file", "move_file", "file_info", "undo_last", "open_match"]}
    focus.clear()
    check("with nothing in mind it asks, instead of searching for the word 'it'", resolve_reference("unzip it", tools) == NO_FOCUS and calls == [])
    z = ROOT / "pack.zip"
    z.write_bytes(b"PK")
    focus._FOCUS.path, focus._FOCUS.set_at = z, time.time()
    cases = [
        ("whats in it?", ("list_archive", {"archive": str(z)})),
        ("what's inside that", ("list_archive", {"archive": str(z)})),
        ("Jarvis, can you unzip it please", ("unzip_file", {"archive": str(z), "destination": ""})),
        ("extract that to documents/work", ("unzip_file", {"archive": str(z), "destination": "documents/work"})),
        ("zip it", ("zip_files", {"source": str(z)})),
        ("open it", ("open_file", {"path": str(z)})),
        ("read the file", ("read_file", {"path": str(z)})),
        ("delete that", ("delete_file", {"path": str(z)})),
        ("organize it by date", ("organize_folder", {"path": str(z), "by": "date"})),
        ("how big is it", ("file_info", {"path": str(z)})),
    ]
    for text, expected in cases:
        calls.clear()
        resolve_reference(text, tools)
        check(f"'{text}' -> {expected[0]}", calls == [expected])
    focus._FOCUS.path = ROOT
    calls.clear(); resolve_reference("what's in it", tools)
    check("a folder in focus is listed, not unzipped", calls == [("list_files", {"path": str(ROOT)})])
    focus._FOCUS.path = a
    calls.clear(); resolve_reference("show it", tools)
    check("a text file in focus is read", calls == [("read_file", {"path": str(a)})])
    calls.clear(); resolve_reference("undo", tools)
    check("'undo' works without any focus", calls == [("undo_last", {})])
    finder._LAST_MATCHES[:] = [object()] * 3
    calls.clear(); resolve_reference("open the second one", tools); resolve_reference("open the last one", tools)
    check("'the second / last one' open the numbered matches", calls == [("open_match", {"number": 2}), ("open_match", {"number": 3})])
    finder._LAST_MATCHES[:] = []
    calls.clear()
    for t in ["unzip invoices", "what's in my schedule", "open chrome", "delete task 3", "remove the bug in it",
              "open it later", "tell me about it", "zip my demolearn folder", "find it"]:
        check(f"'{t}' is NOT a reference command", resolve_reference(t, tools) is None)
    check("...and none of them ran a tool", calls == [])

    print("\nThe agent, replaying your conversation (fake model)")
    shutil.rmtree(ROOT, ignore_errors=True)
    (SB / "_cv_data" / "sub").mkdir(parents=True)
    (SB / "_cv_data" / "a.txt").write_text("alpha")
    (SB / "_cv_data" / "sub" / "b.txt").write_text("beta")
    idx = FileIndex(db_path=DB, roots=[SB], priority_roots=[])
    idx.scan_once()
    idx.start_background = lambda force=False: "index ready"
    finder._INDEX = idx

    llm = []

    def fake_llm(prompt, system=None, history=None, temperature=0.2, max_tokens=300):
        llm.append({"prompt": prompt, "system": system, "history": history})
        if system == CHAT_SYSTEM:
            return f"Jarvis: Quite so, ma'am. ({prompt[:12]})"
        if prompt.startswith("remember my exam"):
            return '{"tool": "remember", "args": {"fact": "Exam is on Friday"}}'
        if prompt.startswith("create _cv_notes.txt"):
            return '{"tool": "create_file", "args": {"path": "_cv_notes.txt", "content": "hello"}}'
        if prompt.startswith("read .env"):
            return '{"tool": "read_file", "args": {"path": ".env"}}'
        return "Very good, ma'am."

    saved_remember = agent_mod.TOOL_FUNCTIONS["remember"]
    agent_mod.TOOL_FUNCTIONS["remember"] = lambda fact, category="general": f"✅ I'll remember that: '{fact}'"
    agent_mod.check_server = lambda: None
    agent_mod.warm_up = lambda: None
    agent_mod.call_llm = fake_llm
    agent_mod.log_interaction = lambda **kw: None
    focus.clear()
    confirm_manager.clear()
    jarvis = agent_mod.JarvisAgent()
    say = jarvis.process_command

    r = say("goodboy")
    check("'goodboy' is answered in character, with no model call", r == "Always a pleasure, ma'am." or "ma'am" in r)
    check("...no model was used", llm == [])
    r = say("zip my _cv_data")
    zipped = SB / "_cv_data.zip"
    check("'zip my _cv_data' zips it (router)", r.startswith("✅ Zipped") and zipped.exists())
    check("the new zip is now 'it'", focus.current() == zipped)
    check("the zip is searchable immediately (live index)", any(m.name == "_cv_data.zip" for m in idx.search("_cv_data zip")))
    r = say("whats in it?")
    check("'whats in it?' lists the ZIP (the exact failure from your log)", "a.txt" in r and "_cv_data.zip" in r)
    check("...still no model call", llm == [])
    r = say("unzip it")
    out = SB / "_cv_data (2)"
    check("'unzip it' extracts the zip (the other failure)", r.startswith("✅ Extracted") and (out / "_cv_data" / "a.txt").exists())
    check("the extracted folder becomes 'it'", focus.current() == out)
    r = say("what's in it")
    check("'what's in it' now lists the folder", "_cv_data/" in r)
    r = say("undo")
    check("'undo' removes the extraction", "Undone" in r and not out.exists())
    check("the folder disappears from the index", not any(m.path == str(out) for m in idx.search("_cv_data 2", kind="folder")))
    r = say("unzip it")
    check("after undo, 'it' is gone, so Jarvis asks instead of guessing", r == NO_FOCUS)
    r = say("unzip _cv_data")
    check("'unzip <folder name>' finds _cv_data.zip and asks first (your 'unzip sandbox' log)", "shall I extract" in r and "_cv_data.zip" in r)
    r = say("yes")
    check("'yes' extracts it", r.startswith("✅ Extracted"))
    say("undo")
    r = say("unzip _cv_dta")
    check("a typo ('convdta') still finds the zip (fresh index + fuzzy)", "shall I extract" in r and "_cv_data.zip" in r)
    check("'no' cancels", "Cancelled" in say("no"))

    print("\nChat: personality and sliding memory")
    llm.clear()
    r = say("how do I write a for loop in python?")
    check("general questions go to chat mode", len(llm) == 1 and llm[0]["system"] == CHAT_SYSTEM)
    check("the 'Jarvis:' prefix is cleaned off", r.startswith("Quite so, ma'am"))
    h = llm[0]["history"]
    check("chat gets the personality examples first", h[:len(CHAT_SHOTS)] == CHAT_SHOTS)
    check("...then the recent conversation", any("unzip _cv_dta" in m["content"] for m in h[len(CHAT_SHOTS):]))
    say("and a while loop?")
    h2 = llm[1]["history"]
    check("a follow-up question sees the previous answer", any("for loop" in m["content"] for m in h2))
    check("...so 'and a while loop?' is understood in context", h2[-2]["role"] == "user" and "for loop" in h2[-2]["content"])
    check("the chat model is never shown tools or JSON rules", "TOOLS" not in llm[1]["system"] and "JSON" not in llm[1]["system"])

    print("\nTools: stateless on purpose")
    llm.clear()
    r = say("remember my exam is on friday")
    check("task-like messages use the tool prompt", "TOOLS:" in llm[0]["system"])
    check("tool calls get NO chat history (it would make the model stop emitting JSON)", llm[0]["history"] is None)
    check("the tool ran", "I'll remember that" in r)
    r = say("read .env")
    check("'read .env' uses the file tools and is refused by the safety layer", "protected" in r)

    print("\n'it' with real file tools")
    r = say("create _cv_notes.txt with hello")
    notes = SB / "_cv_notes.txt"
    check("the model's create_file call works", notes.exists() and notes.read_text() == "hello")
    check("notes.txt is now 'it'", focus.current() == notes)
    r = say("rename it to _cv_todo.txt")
    check("renaming 'it' asks first, naming the file it assumes", "By \"it\" I take it you mean" in r and "_cv_notes.txt" in r and notes.exists())
    check("'yes' renames it", "Renamed" in say("yes") and (SB / "_cv_todo.txt").exists())
    check("'it' follows the new name", focus.current() == SB / "_cv_todo.txt")
    check("'delete that' asks first", "shall I move" in say("delete that") and (SB / "_cv_todo.txt").exists())
    check("'no' cancels", "Cancelled" in say("no") and (SB / "_cv_todo.txt").exists())
    say("delete that")
    say("thanks")
    check("changing the subject drops a pending delete (and still gets a polite reply)", (SB / "_cv_todo.txt").exists() and not confirm_manager.has_pending())
    say("delete that")
    check("'yes' deletes", "trash" in say("yes") and not (SB / "_cv_todo.txt").exists())
    check("the deleted file is not 'it' any more", focus.current() is None)
    say("undo")
    check("undo brings it back and it is 'it' again", (SB / "_cv_todo.txt").exists() and focus.current() == SB / "_cv_todo.txt")
    check("'read it' reads it", "hello" in say("read it"))

    print("\nFinding then talking about it")
    (SB / "_cv_Resume_Final.pdf").write_text("pdf")
    idx.scan_once()
    r = say("find my cv resume final")
    check("find asks 'is this the one'", r.startswith("Is this the one"))
    launched.clear()
    say("yes")
    check("'yes' opens it", len(launched) == 1 and launched[0].endswith("_cv_Resume_Final.pdf"))
    check("the resume is now 'it'", focus.current() == SB / "_cv_Resume_Final.pdf")
    r = say("zip it")
    check("'zip it' zips the resume", r.startswith("✅ Zipped") and (SB / "_cv_Resume_Final.zip").exists())

    print("\nMisclassified general questions still get a proper answer")
    llm.clear()
    r = say("find the derivative of x squared")
    check("'find the derivative...' is not treated as a file search", "couldn't find anything" not in r)
    check("...it falls through to the model, and ends in the chat persona", llm and llm[-1]["system"] == CHAT_SYSTEM and r.startswith("Quite so"))
    llm.clear()
    r = say("open source licenses confuse me")
    check("'open source licenses...' ends in chat, not a tool error", llm[-1]["system"] == CHAT_SYSTEM)

    print("\nFailure handling")
    def boom(*a, **k):
        raise RuntimeError("model offline")
    agent_mod.call_llm = boom
    check("a model failure gives a clean message, not a crash", say("tell me a joke").startswith("Error processing command"))
    check("small talk and 'it' commands still work with the model down", "ma'am" in say("thanks") and say("undo") != "")
    check("'exit dear' still quits", agent_mod.is_exit("exit dear") and not agent_mod.is_exit("remind me to say bye to mom"))
finally:
    try:
        agent_mod.TOOL_FUNCTIONS["remember"] = saved_remember
    except NameError:
        pass
    confirm_manager.clear()
    focus.clear()
    shutil.rmtree(ROOT, ignore_errors=True)
    for name in CV:
        target = SB / name
        shutil.rmtree(target, ignore_errors=True) if target.is_dir() else (target.unlink() if target.exists() else None)
    for ext in ("", "-wal", "-shm"):
        try:
            Path(str(DB) + ext).unlink()
        except OSError:
            pass

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
