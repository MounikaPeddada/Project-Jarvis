"""
Extra Notion self-test: two pages with the same month name, and to-dos nested in toggles/columns.
No internet, no real key: a fake Notion.   Run from Project-Jarvis:
    python tests/test_notion_pages.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["NOTION_TOKEN"] = "secret_test_token"
from tools import notion_tools as nt

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1; print(f"  ok    {name}")
    else: failed += 1; print(f"  FAIL  {name}")

def rt(text): return [{"plain_text": text}]
def todo(i, text, checked, kids=False): return {"id": f"todo-{i}", "type": "to_do", "has_children": kids, "to_do": {"rich_text": rt(text), "checked": checked}}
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
            chunk = items[start:start + 5]
            more = start + 5 < len(items)
            return Resp(200, {"results": chunk, "has_more": more, "next_cursor": str(start + 5) if more else None})
        return Resp(200, {"ok": True})

nt._http = FakeHTTP(); http = nt._http

print("\n-- NEW: two pages called November --")
PAGES.append(page("p-nov-empty", "𓄂𓆃November 𓂃˖˳·˖ ִֶָ ⋆𓃮⋆ ִֶָ˖·˳˖𓂃 ִֶָ", edited="2026-11-30T12:00:00Z"))   # newer, but empty
cands = nt.month_candidates("November")
check("both pages are candidates", {c["id"] for c in cands} >= {"p-nov", "p-nov-empty"})
check("the empty page is the NEWEST one (the old rule would have picked it)", cands[0]["id"] == "p-nov-empty")
check("the page with the to-dos is chosen anyway", nt.find_month_page("November")[0] == "p-nov")
check("the pending list comes from the right page", "5 pending" in nt.list_pending("November"))
PAGES.append(page("p-nov-2", "November", edited="2026-11-28T00:00:00Z"))
CHILDREN["p-nov-2"] = [todo(90, "one pending thing", False)]
check("with several candidates, the one with the most pending to-dos wins", nt.find_month_page("November")[0] == "p-nov")
report = nt.describe_pages("November")
check("--pages lists every candidate with its counts (4 pages here, one of them empty)", "4 page(s)" in report and "5 pending" in report and "0 to-dos, 0 pending" in report)
check("--pages marks the one Jarvis uses", report.count("<== Jarvis uses this one") == 1)
check("page IDs are shown the way Notion shows them", nt.page_ref("40b5b4e7-aaaa-bbbb-cccc-111111b75f3e") == "40b5b4e7…b75f3e")
PAGES[:] = [p for p in PAGES if p["id"] not in ("p-nov-empty", "p-nov-2")]
only_empty = [page("p-e1", "November", edited="2026-11-30T00:00:00Z"), page("p-e2", "November", edited="2026-11-01T00:00:00Z")]
PAGES.extend(only_empty)
PAGES[:] = [p for p in PAGES if p["id"] != "p-nov"]
check("if every candidate is empty, the newest edit wins", nt.find_month_page("November")[0] == "p-e1")
PAGES[:] = [p for p in PAGES if not p["id"].startswith("p-e")] + [page("p-nov", "𓆩November ︵·.·*")]

print("\n-- NEW: to-dos inside toggles and columns --")
def toggle(i, text): return {"id": f"tog-{i}", "type": "toggle", "has_children": True, "toggle": {"rich_text": rt(text)}}
def colist(i): return {"id": f"cl-{i}", "type": "column_list", "has_children": True, "column_list": {}}
def column(i): return {"id": f"col-{i}", "type": "column", "has_children": True, "column": {}}
def toggle_head(text): return {"id": "th-" + text, "type": "heading_1", "has_children": True, "heading_1": {"rich_text": rt(text), "is_toggleable": True}}
PAGES.append(page("p-mar", "March"))
CHILDREN["p-mar"] = [toggle_head("Week 1"), toggle(2, "Extras"), colist(3), todo(60, "top level one", False)]
CHILDREN["th-Week 1"] = [todo(40, "inside a toggle heading", False), todo(41, "already done", True)]
CHILDREN["tog-2"] = [todo(42, "inside a toggle", False)]
CHILDREN["cl-3"] = [column(4)]
CHILDREN["col-4"] = [todo(43, "inside a column", False)]
got = {t["text"]: t for t in nt.get_todos("p-mar")}
check("to-dos under a toggle heading are found", "inside a toggle heading" in got and got["inside a toggle heading"]["heading"] == "Week 1")
check("to-dos inside a toggle are found", "inside a toggle" in got)
check("to-dos inside columns (two levels down) are found", "inside a column" in got)
check("top-level to-dos are still found", "top level one" in got and len(got) == 5)
CHILDREN["deep"] = [toggle(7, "a")]
CHILDREN["tog-7"] = [dict(toggle(8, "b"))]
CHILDREN["tog-8"] = [dict(toggle(9, "c"))]
CHILDREN["tog-9"] = [dict(toggle(10, "d"))]
CHILDREN["tog-10"] = [todo(77, "too deep", False)]
check("nesting is limited to 3 levels", all(t["text"] != "too deep" for t in nt.get_todos("deep")))

print("\n-- NEW: the current to-dos are at the bottom, under date headings --")
cur, older = nt.current_todos("p-nov")                       # shaped like the real November page
check("current = the group at the bottom of the page", [t["text"] for t in cur] ==
      ["rag system", "better memory", "planning", "speech to text"])
check("older pending to-dos are kept separate", [t["text"] for t in older] == ["sliding memory,personality fix"])
check("the notes in between split the groups", len({t["group"] for t in nt.get_todos("p-nov")}) == 2)
out = nt.list_current("November")
check("the current list shows only the newest group", "4 pending" in out and "☐ speech to text" in out and "sliding memory" not in out)
check("...with the date heading above it", "Nov 24th" in out)
check("...and says an older task is still pending", "1 older task still pending" in out)
check("the older ones can be shown too", "sliding memory,personality fix" in nt.list_current("November", show_older=True))

PAGES.append(page("p-days", "December"))
CHILDREN["p-days"] = [head("Dec 1st"), todo(70, "old one", False), todo(71, "old two", True),
                      head("Dec 2nd"), todo(72, "new one", False),
                      {"id": "blank", "type": "paragraph", "paragraph": {"rich_text": []}},   # a blank line must NOT split the group
                      todo(73, "new two", False)]
cur, older = nt.current_todos("p-days")
check("a newer date heading starts a new group: current is under the latest date",
      [t["text"] for t in cur] == ["new one", "new two"] and cur[0]["heading"] == "Dec 2nd")
check("a blank line doesn't split a group", len({t["group"] for t in cur}) == 1)
check("the previous day's pending task is 'older'", [t["text"] for t in older] == ["old one"])
CHILDREN["p-days"] = [head("Dec 1st"), todo(70, "old one", False), head("Dec 2nd"), todo(72, "done today", True)]
cur, older = nt.current_todos("p-days")
check("if the newest day is all ticked, the latest day that still has pending is current",
      [t["text"] for t in cur] == ["old one"] and older == [])
CHILDREN["p-days"] = [head("Dec 1st"), todo(70, "x", True)]
check("nothing pending says so", "nothing pending" in nt.list_current("December"))

check("date headings are recognised", all(nt.is_date_heading(h) for h in
      ["Nov 24th", "24 Nov", "Monday 3/11", "24/11", "Nov. 5", "November 24", "24th November"]))
check("ordinary headings are not dates", not any(nt.is_date_heading(h) for h in ["Week 1", "Ideas", "Shopping list", ""]))

print("\n-- NEW: --structure shows what Jarvis recognises --")
s = nt.describe_structure("November")
check("the date heading is listed as a date, with its counts", "[date] 'Nov 24th': 10 to-dos, 5 pending" in s)
CHILDREN["p-days"] = [todo(80, "before any heading", False), head("Dec 1st"), todo(81, "a", False), head("Ideas"), todo(82, "b", True)]
s = nt.describe_structure("December")
check("a plain heading is listed as text", "[text] 'Ideas': 1 to-dos, 0 pending" in s and "[date] 'Dec 1st'" in s)
check("to-dos before the first heading are counted", "(before any heading) 1 to-dos, 1 pending" in s)
CHILDREN["p-days"] = [para("Dec 1st"), todo(83, "c", False)]
check("date text that is NOT a heading block is explained", "No heading blocks found" in nt.describe_structure("December"))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)