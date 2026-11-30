"""
Learned-shortcuts self-test.   Run from Project-Jarvis with the venv active:
    python tests/test_learning.py
Uses an IN-MEMORY SQLite database with the same `corrections` table as memory/database.py, so your real
jarvis_memory.db is never touched.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import memory_tools as mt

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok    {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


def new_db():
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE corrections (
        id INTEGER PRIMARY KEY AUTOINCREMENT, bad_input TEXT NOT NULL, good_output TEXT NOT NULL,
        confidence REAL DEFAULT 1.0 CHECK(confidence >= 0 AND confidence <= 1),
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)""")
    mt.reset_state()
    return conn


print("\nNormalising what you say")
check("polite words, 'the' and 'website' are ignored", mt.normalize("Jarvis, can you open the LeetCode website?") == "open leetcode")
check("'go to' and 'launch' mean open", mt.normalize("go to leetcode") == "open leetcode" and mt.normalize("launch leetcode") == "open leetcode")

print("\nTeaching it directly")
db = new_db()
t = mt.preprocess("when I say open leetcode, open leetcode.com", conn=db, now=1000)
check("'when I say X, open Y' is learned and announced", t.reply and t.reply.startswith("Noted, ma'am") and "leetcode.com" in t.reply)
check("the shortcut is stored in the corrections table", db.execute("SELECT COUNT(*) FROM corrections").fetchone()[0] == 1)
check("the shortcut rewrites the command to the full address", mt.apply_rules("open leetcode", db) == "open https://leetcode.com")
check("...also when phrased politely, with 'website'", mt.apply_rules("Jarvis, can you open the leetcode website?", db) == "open https://leetcode.com")
check("...and with 'go to'", mt.apply_rules("go to leetcode", db) == "open https://leetcode.com")
check("a real address is never rewritten", mt.apply_rules("open leetcode.com", db) is None)
check("other commands are untouched", mt.apply_rules("open notepad", db) is None and mt.apply_rules("what time is it", db) is None)
turn = mt.preprocess("Please open leetcode", conn=db, now=1010)
check("preprocess hands the router the rewritten command", turn.text == "open https://leetcode.com" and turn.reply is None)
t = mt.preprocess("leetcode means leetcode.org", conn=db, now=1020)
check("'X means address' updates the same shortcut (no duplicate rows)",
      "leetcode.org" in t.reply and db.execute("SELECT COUNT(*) FROM corrections").fetchone()[0] == 1)

print("\nUndo and inspect")
t = mt.preprocess("forget that", conn=db, now=1030)
check("'forget that' removes the lesson just learned", t.reply == "Forgotten, ma'am." and mt.apply_rules("open leetcode", db) is None)
t = mt.preprocess("forget that", conn=db, now=1040)
check("'forget that' with nothing recent is left for other handlers", t.reply is None)
mt.preprocess("when I say open gfg, open geeksforgeeks.org", conn=db, now=2000)
mt.preprocess("when I say open lc, open leetcode.com", conn=db, now=2001)
t = mt.preprocess("what have you learned?", conn=db, now=2002)
check("'what have you learned' lists the shortcuts", "open gfg" in t.reply and "geeksforgeeks.org" in t.reply and "open lc" in t.reply)
t = mt.preprocess("forget the rule for gfg", conn=db, now=2003)
check("a named shortcut can be forgotten", "Forgotten" in t.reply and mt.apply_rules("open gfg", db) is None and mt.apply_rules("open lc", db))
t = mt.preprocess("forget the rule for nothing", conn=db, now=2004)
check("forgetting something unknown says so", "hadn't learned" in t.reply)
t = mt.preprocess("what have you learned", conn=new_db(), now=1)
check("an empty list is explained", "haven't learned any shortcuts" in t.reply)

print("\nLearning from a correction")
db = new_db()
a = mt.preprocess("open leetcode", conn=db, now=100)
check("the first 'open leetcode' is just routed", a.text == "open leetcode" and a.note == "")
b = mt.preprocess("open leetcode.com", conn=db, now=130)
check("retrying with the matching address teaches it", "Noted, ma'am" in b.note and "leetcode.com" in b.note and b.text == "open leetcode.com")
check("...so the next 'open leetcode' is rewritten", mt.preprocess("open leetcode", conn=db, now=500).text == "open https://leetcode.com")
check("the lesson is announced after the action", b.finish("Opening https://leetcode.com.").endswith(b.note))
check("'forget that' undoes the learned-by-example rule", mt.preprocess("forget that", conn=db, now=140).reply == "Forgotten, ma'am.")

db = new_db()
mt.preprocess("open lc", conn=db, now=100)
c = mt.preprocess("no, I meant leetcode.com", conn=db, now=110)
check("'no, I meant <address>' teaches it, even when the name differs", "Noted" in c.note and mt.apply_rules("open lc", db) == "open https://leetcode.com")
check("the corrected command runs NOW (the site opens this time)", c.text == "open https://leetcode.com")

db = new_db()
mt.preprocess("open leetcode", conn=db, now=100)
d = mt.preprocess("open leetcode.com", conn=db, now=100 + mt.LEARN_WINDOW_S + 5)
check("a retry after the time window teaches nothing", d.note == "" and mt.apply_rules("open leetcode", db) is None)

db = new_db()
mt.preprocess("open python", conn=db, now=100)
check("a different address doesn't count as a retry", mt.preprocess("open github.com", conn=db, now=110).note == "")
mt.preprocess("open notes", conn=db, now=200)
check("a file name never teaches a shortcut", mt.preprocess("open notes.txt", conn=db, now=210).note == "")
mt.preprocess("open leetcode", conn=db, now=300)
check("'no, thanks' teaches nothing", mt.preprocess("no, thanks", conn=db, now=305).note == "")
check("'actually, never mind' teaches nothing", mt.preprocess("actually, never mind", conn=db, now=306).note == "")
mt.preprocess("hello there", conn=db, now=400)
check("a correction after a non-open command teaches nothing", mt.preprocess("no, I meant leetcode.com", conn=db, now=405).note == "")

print("\nA pending 'Is this the one?' question must not swallow the correction")
db = new_db()
mt.preprocess("open leetcode", conn=db, now=100)          # (the file finder now asks "Is this the one?")
check("'no i meant leetcode.com' is recognised as a correction", mt.is_correction("no i meant leetcode.com", now=105))
check("...also with odd spacing", mt.is_correction("no , i meant leetcode.com", now=105))
check("...and 'actually, go to leetcode.com'", mt.is_correction("actually, go to leetcode.com", now=105))
check("a plain 'no' is not a correction", not mt.is_correction("no", now=105))
check("'no thanks' is not a correction", not mt.is_correction("no thanks", now=105))
check("a file name is not a correction", not mt.is_correction("no i meant notes.txt", now=105))
check("'no, open leetcode website' is not (no address)", not mt.is_correction("no open leetcode website", now=105))
check("too late is not a correction", not mt.is_correction("no i meant leetcode.com", now=100 + mt.LEARN_WINDOW_S + 5))
e = mt.preprocess("no i meant leetcode.com", conn=db, now=106)
check("it learns the shortcut and runs the open command", "Noted, ma'am" in e.note and e.text == "open https://leetcode.com")
check("next time 'open leetcode' is rewritten", mt.preprocess("open leetcode", conn=db, now=900).text == "open https://leetcode.com")
mt.reset_state(); mt.preprocess("hello there", conn=db, now=1000)
check("not a correction when the previous message wasn't an open command", not mt.is_correction("no i meant leetcode.com", now=1001))
db = new_db(); mt.preprocess("open leetcode", conn=db, now=100)
mt.preprocess("no i meant leetcode.com", conn=db, now=101)
mt.preprocess("open leetcode", conn=db, now=102); r2 = mt.preprocess("no, I meant leetcode.com", conn=db, now=103)
check("repeating the same correction runs the command without re-announcing", r2.note == "" and r2.text == "open https://leetcode.com")

print("\nSafety")
db = new_db()
check("an address can't be turned into a shortcut",
      mt.preprocess("when I say open bank.com, open evil.com", conn=db, now=1).reply.startswith("❌") and mt.apply_rules("open bank.com", db) is None)
check("a shortcut can't point at javascript:", mt.preprocess("when I say open x, open javascript:alert(1)", conn=db, now=2).reply.startswith("❌"))
check("...or at a file", mt.preprocess("when I say open y, open file:///C:/Windows/win.ini", conn=db, now=3).reply.startswith("❌"))
check("...or at an address with a hidden password", mt.preprocess("when I say open z, open http://u:p@evil.com", conn=db, now=4).reply.startswith("❌"))
check("nothing bad was stored", db.execute("SELECT COUNT(*) FROM corrections").fetchone()[0] == 0)
check("an unknown name as the target is refused", mt.preprocess("when I say open q, open the zorblax", conn=db, now=5).reply.startswith("❌"))
check("ordinary chat is not hijacked: 'this means nothing'", mt.preprocess("this means nothing", conn=db, now=6).reply is None)
check("ordinary chat is not hijacked: 'forget it'", mt.preprocess("forget it", conn=db, now=7).reply is None)
check("empty input is harmless", mt.preprocess("   ", conn=db, now=8).text == "")
db.execute("INSERT INTO corrections (bad_input, good_output) VALUES ('opne chrome', 'open chrome')")
db.commit()
check("other rows in the corrections table are never listed or deleted by us",
      "opne chrome" not in mt.preprocess("what have you learned", conn=db, now=9).reply)
broken = sqlite3.connect(":memory:")
check("a missing table never crashes the agent", mt.preprocess("open leetcode", conn=broken, now=10).text == "open leetcode")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)