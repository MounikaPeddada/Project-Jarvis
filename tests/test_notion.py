"""
Notion self-test (no internet, no real key): a fake Notion that looks like your November page.
    python tests/test_notion.py
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["NOTION_TOKEN"] = "secret_test_token"

try:
    from tools.fs.confirm import confirm_manager          # your real one, when run inside Project-Jarvis
except ImportError:                                       # stand-in so the file also runs on its own
    class _Confirm:
        def __init__(self): self.pending = []
        def add(self, what, fn, question=""): self.pending.append((what, fn)); return question
        def yes(self): what, fn = self.pending.pop(); return fn()
    stub = types.ModuleType("tools.fs.confirm"); stub.confirm_manager = _Confirm()
    sys.modules["tools.fs"] = types.ModuleType("tools.fs"); sys.modules["tools.fs.confirm"] = stub
    confirm_manager = stub.confirm_manager

from tools import notion_tools as nt
from brain.notion_route import route_notion
from voice.speech_text import to_speech

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1; print(f"  ok    {name}")
    else:
        failed += 1; print(f"  FAIL  {name}")


def rt(text): return [{"plain_text": text}]
def todo(i, text, checked): return {"id": f"todo-{i}", "type": "to_do", "to_do": {"rich_text": rt(text), "checked": checked}}
def head(text): return {"id": "h-" + text, "type": "heading_1", "heading_1": {"rich_text": rt(text)}}
def para(text): return {"id": "p-" + text, "type": "paragraph", "paragraph": {"rich_text": rt(text)}}
def page(pid, title, edited="2026-11-29T10:00:00Z", archived=False):
    return {"object": "page", "id": pid, "archived": archived, "last_edited_time": edited,
            "properties": {"title": {"type": "title", "title": rt(title)}}}

NOVEMBER = [head("Nov 24th"), todo(1, "1275", True), todo(2, "794", True), todo(3, "3b,3d testing done", True),
            todo(4, "sliding memory,personality fix", False), todo(5, "finish arm workout", True),
            todo(6, "→fantastic four-rise of silver surfer", True), para("→ shangchi"), para("→xmen series 2 down"),
            todo(7, "rag system", False), todo(8, "better memory", False), todo(9, "planning", False),
            todo(10, "speech to text", False)]
PAGES = [page("p-aug", "Aug"), page("p-tracker", "tracker for me"), page("p-sep", "🌘September"), page("p-oct", "October"),
         page("p-nov", "𓆩November ︵·.·*"), page("p-nov-old", "November notes (old)", edited="2025-01-01T00:00:00Z"),
         page("p-gone", "November", archived=True)]
CHILDREN = {"p-nov": NOVEMBER, "p-oct": [head("Oct 3rd"), todo(20, "dsa arrays", False)], "p-aug": [todo(30, "done thing", True)]}
calls = []


class Resp:
    def __init__(self, status=200, data=None, headers=None): self.status_code, self._d, self.headers = status, data or {}, headers or {}
    def json(self): return self._d


class FakeHTTP:
    mode = "ok"
    def request(self, method, url, headers=None, timeout=None, json=None, params=None):
        calls.append((method, url.replace(nt.API, ""), json))
        assert headers["Authorization"] == "Bearer secret_test_token" and headers["Notion-Version"]
        if self.mode == "401": return Resp(401)
        if self.mode == "404": return Resp(404)
        path = url.replace(nt.API, "")
        if path == "/search":
            q = json["query"].lower()
            return Resp(200, {"results": [p for p in PAGES if q in nt._letters(nt._title(p)) or q in nt._title(p).lower()]})
        if path.startswith("/blocks/") and path.endswith("/children") and method == "GET":
            bid = path.split("/")[2]
            items = CHILDREN.get(bid, [])
            start = int((params or {}).get("start_cursor", 0))
            chunk = items[start:start + 5]                                  # tiny pages, to exercise paging
            more = start + 5 < len(items)
            return Resp(200, {"results": chunk, "has_more": more, "next_cursor": str(start + 5) if more else None})
        return Resp(200, {"ok": True})


nt._http = FakeHTTP()
import datetime


class _FixedDate(datetime.date):                      # the fake workspace is November 2026, whatever today's date is
    @classmethod
    def today(cls):
        return cls(2026, 11, 30)


nt.datetime = types.SimpleNamespace(date=_FixedDate)
http = nt._http
print("\nFinding the month page")
check("November is found, decorations and all", nt.find_month_page("November")[0] == "p-nov")
check("an archived page with the same name is ignored", nt.find_month_page("November")[0] != "p-gone")
check("a short title works: 'August' finds 'Aug'", nt.find_month_page("August")[0] == "p-aug")
check("September (with an emoji) is found", nt.find_month_page("September")[0] == "p-sep")
check("'this month' follows the date", nt.find_month_page(today=_FixedDate(2026, 11, 30))[0] == "p-nov")
try:
    nt.find_month_page("March"); check("an unknown month says so", False)
except nt.NotionError as e:
    check("an unknown month says so", "couldn't find a Notion page for March" in str(e))
check("short title for speech", nt.short_title("𓆩November ︵·.·*") == "November")

print("\nReading to-dos")
todos = nt.get_todos("p-nov")
check("all 10 to-dos are read, across several API pages", len(todos) == 10)
check("pending are the unchecked ones", [t["text"] for t in todos if not t["checked"]] ==
      ["sliding memory,personality fix", "rag system", "better memory", "planning", "speech to text"])
check("the date heading is remembered", todos[0]["heading"] == "Nov 24th")
out = nt.list_pending("November")
check("the pending list shows count and tasks", "5 pending" in out and "☐ rag system" in out and "☐ speech to text" in out)
check("ticked tasks are not listed", "1275" not in out and "arm workout" not in out)
check("October's list works too", "☐ dsa arrays" in nt.list_pending("October"))
check("a month with nothing pending says so", "nothing pending" in nt.list_pending("August"))

print("\nMatching what you said to a task")
unchecked = [t for t in todos if not t["checked"]]
check("exact words", nt.best_match("rag system", unchecked)["id"] == "todo-7")
check("a mishearing: 'rack system'", nt.best_match("rack system", unchecked)["id"] == "todo-7")
check("part of the name: 'speech'", nt.best_match("speech", unchecked)["id"] == "todo-10")
check("words in a different order: 'text to speech'", nt.best_match("text to speech", unchecked)["id"] == "todo-10")
for q, label in [("memory", "two tasks share the word"), ("zebra", "nothing alike")]:
    try:
        nt.best_match(q, unchecked); check(f"'{q}' refuses to guess ({label})", False)
    except nt.NotionError as e:
        check(f"'{q}' refuses to guess ({label})", "Which one" in str(e) or "couldn't find" in str(e))
try:
    nt.best_match("memory", unchecked); amb = ""
except nt.NotionError as e:
    amb = str(e)
check("the ambiguity message names the choices", "'better memory'" in amb and "'sliding memory,personality fix'" in amb)

print("\nChanging Notion")
calls.clear()
bid, text = nt.plan_tick("rag system", "November")
check("planning a tick changes nothing", bid == "todo-7" and not any(c[0] == "PATCH" for c in calls))
msg = nt.tick(bid, text)
check("ticking sends one PATCH that sets checked", [c for c in calls if c[0] == "PATCH"] == [("PATCH", "/blocks/todo-7", {"to_do": {"checked": True}})])
check("the tick is announced", "ticked 'rag system'" in msg)
calls.clear()
pid, name = nt.plan_add("November")
msg = nt.add_todo(pid, "buy  laptop   charger", name)
sent = [c for c in calls if c[0] == "PATCH"][0]
check("adding appends an unchecked to-do to the page", sent[1] == "/blocks/p-nov/children"
      and sent[2]["children"][0]["to_do"]["checked"] is False
      and sent[2]["children"][0]["to_do"]["rich_text"][0]["text"]["content"] == "buy laptop charger")
check("the add is announced", "Added 'buy laptop charger' to your November page" in msg)
try:
    nt.add_todo(pid, "   "); check("an empty to-do is refused", False)
except nt.NotionError:
    check("an empty to-do is refused", True)

print("\nErrors are friendly")
http.mode = "401"
try: nt.list_pending("November"); check("a bad key says so", False)
except nt.NotionError as e: check("a bad key says so", "rejected the key" in str(e))
http.mode = "404"
try: nt.list_pending("November"); check("an unshared page says how to fix it", False)
except nt.NotionError as e: check("an unshared page says how to fix it", "Connections" in str(e))
http.mode = "ok"
os.environ["NOTION_TOKEN"] = ""
try: nt.list_pending("November"); check("a missing key says so", False)
except nt.NotionError as e: check("a missing key says so", "NOTION_TOKEN" in str(e))
os.environ["NOTION_TOKEN"] = "secret_test_token"
check("the key never appears in error text", "secret_test_token" not in route_notion("what's pending on notion for march"))

print("\nWhat you say")
nt_calls = lambda: [c for c in calls if c[0] == "PATCH"]
for phrase in ["what's pending on notion", "open notion and tell me what tasks are pending", "can u show my notion to do list please",
               "jarvis, what tasks are left in notion"]:
    calls.clear(); r = route_notion(phrase)
    check(f"'{phrase}' lists pending", r and "pending" in r and "rag system" in r)
check("'...in notion for october' uses October", "dsa arrays" in route_notion("what's pending in notion for october"))
for phrase in ["tick rag system in notion", "open notion and mark speech to text as done", "jarvis can u check off planning in notion please",
               "mark the rack system one as done on notion"]:
    calls.clear(); confirm_manager.pending = [] if hasattr(confirm_manager, "pending") and isinstance(confirm_manager.pending, list) else None
    q = route_notion(phrase)
    check(f"'{phrase}' asks first", q and q.startswith("Tick '") and q.endswith("in Notion, ma'am?") and not nt_calls())
calls.clear(); route_notion("tick planning in notion")
out = confirm_manager.yes() if hasattr(confirm_manager, "yes") else None
if out is not None:
    check("saying yes then ticks it", "ticked 'planning'" in out and nt_calls()[0][1] == "/blocks/todo-9")
q = route_notion("add buy laptop charger to my notion to-do list")
check("'add X to my notion to-do list' asks first", q == "Add 'buy laptop charger' to your November page in Notion, ma'am?" and not [c for c in calls if c[0] == "PATCH" and "children" in c[1] and c[2]])
q = route_notion("add water the plants to my notion to do list")
check("'to do list' with a space works for adding", q and q.startswith("Add 'water the plants' to your November page"))
q = route_notion("open notion and add call mom to notion for october")
check("'add ... to notion for october' picks October", q and "October page" in q)
check("an unclear tick asks which one", "Which one" in route_notion("tick memory in notion"))
check("an unknown task is reported", "couldn't find a pending task" in route_notion("tick zebra in notion"))
for phrase in ["mark task 3 as done", "add a task to buy a laptop charger by tomorrow", "show my tasks", "open notion", "what time is it", "tick rag system"]:
    check(f"'{phrase}' is NOT a Notion command", route_notion(phrase) is None)

print("\nWhat Jarvis says out loud")
spoken = to_speech(nt.list_pending("November"))
check("the list is summarised", spoken.startswith("You have 5 pending tasks on your November page, ma'am. The latest are: ") and spoken.endswith("The full list is on your screen."))
check("the newest tasks are the ones named", "speech to text" in spoken and "planning" in spoken and "sliding memory" not in spoken)
check("few tasks: all are named", "They are: dsa arrays" in to_speech(nt.list_pending("October")) or "It is: dsa arrays" in to_speech(nt.list_pending("October")))
check("no checkbox symbols are spoken", "☐" not in spoken and "📝" not in spoken)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)