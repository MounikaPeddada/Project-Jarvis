"""
notion_tools.py - read, add and tick to-dos, and create pages, on your Notion workspace (official Notion API, free).

Setup (once):
  1. notion.so/my-integrations -> New integration -> copy its secret into .env as NOTION_TOKEN=...
     Capabilities: Read content, Update content and Insert content must be allowed.
  2. Give the integration access to your pages: in Notion open each month page (or the page that holds them) ->
     "..." menu -> Connections -> add your integration.
  3. For creating pages: set NOTION_PARENT_ID=<page id> in .env.
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import logging
import os
import re
import time
from typing import Dict, List, Optional, Tuple

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

log = logging.getLogger(__name__)

API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
TIMEOUT = (5, 20)
MATCH_MIN = 0.55
MATCH_GAP = 0.10
MAX_PAGES = 20
MAX_DEPTH = 3
MAX_NESTED = 40
MAX_TIES = 6

CONTAINERS = {
    "toggle", "column_list", "column", "callout", "quote", "to_do",
    "bulleted_list_item", "numbered_list_item", "heading_1", "heading_2", "heading_3"
}

_http = requests


class NotionError(RuntimeError):
    """Anything that stops a Notion action. The message is written to be said aloud."""


def _headers() -> Dict[str, str]:
    token = os.getenv("NOTION_TOKEN", "").strip()
    if not token:
        raise NotionError("I don't have a Notion key yet, ma'am. Put NOTION_TOKEN=... in the .env file.")
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json"
    }


def _request(method: str, path: str, **kwargs):
    for attempt in (1, 2):
        try:
            r = _http.request(method, f"{API}{path}", headers=_headers(), timeout=TIMEOUT, **kwargs)
        except requests.exceptions.RequestException as e:
            raise NotionError(f"I couldn't reach Notion, ma'am ({type(e).__name__}).") from e
        if r.status_code == 429 and attempt == 1:
            time.sleep(min(float(r.headers.get("Retry-After", 1)), 5))
            continue
        break
    if r.status_code == 401:
        raise NotionError("Notion rejected the key, ma'am. Check NOTION_TOKEN in the .env file.")
    if r.status_code in (403, 404):
        raise NotionError("Notion says I can't see that page. Share it with the Jarvis integration: page menu, then Connections.")
    if r.status_code >= 400:
        raise NotionError(f"Notion returned an error ({r.status_code}).")
    return r.json()


def _plain(rich) -> str:
    return "".join(t.get("plain_text", "") for t in rich or [])


def _title(page: dict) -> str:
    for prop in page.get("properties", {}).values():
        if prop.get("type") == "title":
            return _plain(prop.get("title"))
    return ""


def _letters(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.lower())


def _search_pages(query: str) -> List[dict]:
    data = _request("POST", "/search", json={
        "query": query,
        "filter": {"property": "object", "value": "page"},
        "page_size": 25
    })
    return [p for p in data.get("results", []) if not p.get("archived") and not p.get("in_trash")]


def short_title(title: str) -> str:
    m = re.search(r"[A-Za-z]+", title)
    return m.group(0) if m else title.strip()


def page_ref(page_id: str) -> str:
    flat = page_id.replace("-", "")
    return f"{flat[:8]}…{flat[-6:]}"


def month_candidates(month: Optional[str] = None, today: Optional[datetime.date] = None) -> List[dict]:
    month = month or (today or datetime.date.today()).strftime("%B")
    full, short = month.lower(), month[:3].lower()
    found: List[dict] = []
    seen = set()
    for q in dict.fromkeys([month, month[:3]]):
        for page in _search_pages(q):
            key = _letters(_title(page))
            if page["id"] in seen or not key.startswith(short):
                continue
            seen.add(page["id"])
            rank = 0 if key in (full, short) else 1 if key.startswith(full) else 2
            found.append({
                "rank": rank, "edited": page.get("last_edited_time", ""),
                "id": page["id"], "title": _title(page)
            })
    found.sort(key=lambda f: f["edited"], reverse=True)
    found.sort(key=lambda f: f["rank"])
    return found


def find_month_page(month: Optional[str] = None, today: Optional[datetime.date] = None) -> Tuple[str, str]:
    name = month or (today or datetime.date.today()).strftime("%B")
    found = month_candidates(month, today)
    if not found:
        raise NotionError(f"I couldn't find a Notion page for {name}, ma'am. Is it shared with the integration?")
    top = [f for f in found if f["rank"] == found[0]["rank"]]
    if len(top) > 1:
        for f in top[:MAX_TIES]:
            try:
                todos = get_todos(f["id"])
            except NotionError:
                todos = []
            f["todos"] = len(todos)
            f["pending"] = sum(1 for t in todos if not t["checked"])
        ranked = sorted(top[:MAX_TIES], key=lambda f: (f["pending"], f["todos"], f["edited"]), reverse=True)
        return ranked[0]["id"], ranked[0]["title"]
    return found[0]["id"], found[0]["title"]


def _children(block_id: str) -> List[dict]:
    out, cursor = [], None
    for _ in range(MAX_PAGES):
        params = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        data = _request("GET", f"/blocks/{block_id}/children", params=params)
        out += data.get("results", [])
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return out


_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE_RE = re.compile(
    rf"\b{_MONTHS}\.?\s*\d{{1,2}}(?:st|nd|rd|th)?\b"
    rf"|\b\d{{1,2}}(?:st|nd|rd|th)?\s*{_MONTHS}\b"
    r"|\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b", re.I
)


def is_date_heading(text: str) -> bool:
    return bool(_DATE_RE.search(text or ""))


def _scan(page_id: str) -> Tuple[List[dict], List[str]]:
    todos: List[dict] = []
    headings: List[str] = []
    budget = [MAX_NESTED]
    counter = [0]

    def walk(block_id: str, heading: str, depth: int) -> None:
        in_run, current = False, 0
        for b in _children(block_id):
            kind = b.get("type", "")
            if kind.startswith("heading"):
                heading = _plain(b[kind].get("rich_text")).strip()
                headings.append(heading)
                in_run = False
            elif kind == "to_do":
                if not in_run:
                    counter[0] += 1
                    current, in_run = counter[0], True
                body = b["to_do"]
                todos.append({
                    "id": b["id"], "text": _plain(body.get("rich_text")).strip(),
                    "checked": bool(body.get("checked")), "heading": heading, "group": current
                })
            elif not (
                kind == "paragraph"
                and not _plain(b.get("paragraph", {}).get("rich_text")).strip()
            ):
                in_run = False
            if b.get("has_children") and kind in CONTAINERS and depth < MAX_DEPTH and budget[0] > 0:
                budget[0] -= 1
                walk(b["id"], heading, depth + 1)

    walk(page_id, "", 0)
    return todos, headings


def get_todos(page_id: str) -> List[dict]:
    return _scan(page_id)[0]


def current_todos(page_id: str) -> Tuple[List[dict], List[dict]]:
    pending = [t for t in get_todos(page_id) if not t["checked"]]
    if not pending:
        return [], []
    last = max(t["group"] for t in pending)
    return (
        [t for t in pending if t["group"] == last],
        [t for t in pending if t["group"] != last]
    )


def _norm(s: str) -> List[str]:
    return re.sub(r"[^a-z0-9 ]", " ", s.lower()).split()


def score(query: str, task: str) -> float:
    q, t = _norm(query), _norm(task)
    if not q or not t:
        return 0.0
    ratio = difflib.SequenceMatcher(None, " ".join(q), " ".join(t)).ratio()
    overlap = len(set(q) & set(t)) / len(set(q))
    return max(ratio, 0.9) if overlap == 1 else max(ratio, overlap * 0.8)


def _heading_date_parts(value: str):
    """Extract (month number, day) from headings like '2nd dec' or 'Dec 2'."""
    month_map = {
        "jan": 1, "january": 1, "feb": 2, "february": 2,
        "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
        "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
        "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
        "nov": 11, "november": 11, "dec": 12, "december": 12,
    }
    words = re.sub(r"[^a-z0-9 ]", " ", (value or "").lower()).split()
    for i, word in enumerate(words):
        month = month_map.get(word)
        if month is None:
            continue
        for day_word in words[max(0, i - 1):i] + words[i + 1:i + 2]:
            day_match = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", day_word)
            if day_match:
                day = int(day_match.group(1))
                if 1 <= day <= 31:
                    return month, day
    return None


def _same_heading(actual: str, requested: str) -> bool:
    actual_date = _heading_date_parts(actual)
    requested_date = _heading_date_parts(requested)
    if actual_date and requested_date:
        return actual_date == requested_date
    normalize = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return bool(normalize(actual)) and normalize(actual) == normalize(requested)


def best_match(query: str, todos: List[dict]) -> dict:
    ranked = sorted(((score(query, t["text"]), t) for t in todos), key=lambda x: x[0], reverse=True)
    if not ranked or ranked[0][0] < MATCH_MIN:
        raise NotionError(f"I couldn't find a pending task like '{query}', ma'am.")
    if len(ranked) > 1 and ranked[1][0] >= MATCH_MIN and ranked[0][0] - ranked[1][0] < MATCH_GAP:
        names = ", ".join(f"'{t['text']}'" for s, t in ranked[:3] if s >= MATCH_MIN)
        raise NotionError(f"That could be {names}, ma'am. Which one do you mean?")
    return ranked[0][1]


def plan_tick(query: str, month: Optional[str] = None) -> Tuple[str, str]:
    page_id, _ = find_month_page(month)
    pending = [t for t in get_todos(page_id) if not t["checked"]]
    task = best_match(query, pending)
    return task["id"], task["text"]


def plan_add(month: Optional[str] = None) -> Tuple[str, str]:
    """Prepare to add a to-do to the selected month page."""
    page_id, title = find_month_page(month)
    return page_id, short_title(title)


def plan_tick_by_index(
    index: int,
    month: Optional[str] = None,
    heading: Optional[str] = None
) -> Tuple[str, str]:
    """Find a pending task by number, optionally inside one heading."""
    page_id, _ = find_month_page(month)
    pending = [t for t in get_todos(page_id) if not t["checked"]]

    if heading:
        pending = [t for t in pending if _same_heading(t["heading"], heading)]
        if not pending:
            raise NotionError(
                f"I couldn't find any pending tasks under the '{heading}' heading, ma'am."
            )

    if not pending:
        raise NotionError("You have no pending tasks, ma'am.")
    if index < 1 or index > len(pending):
        raise NotionError(f"There are only {len(pending)} pending tasks in that section, ma'am.")

    task = pending[index - 1]
    return task["id"], task["text"]


def tick(block_id: str, text: str = "") -> str:
    _request("PATCH", f"/blocks/{block_id}", json={"to_do": {"checked": True}})
    return f"Done, ma'am. I've ticked '{text}'." if text else "Done, ma'am."


def list_pending(month: Optional[str] = None) -> str:
    page_id, title = find_month_page(month)
    name = short_title(title)
    pending = [t for t in get_todos(page_id) if not t["checked"]]
    if not pending:
        return f"📝 {name}: nothing pending, ma'am."
    lines, last = [f"📝 {name} — {len(pending)} pending"], None
    for t in pending:
        if t["heading"] != last:
            lines.append(f"  {t['heading'] or 'Other'}")
            last = t["heading"]
        lines.append(f"    ☐ {t['text'] or '(empty)'}")
    return "\n".join(lines)


def list_current(month: Optional[str] = None, show_older: bool = False) -> str:
    page_id, title = find_month_page(month)
    name = short_title(title)
    current, older = current_todos(page_id)
    if not current:
        return f"📝 {name}: nothing pending, ma'am."
    lines = [f"📝 {name} — {len(current)} pending"]
    if current[0]["heading"]:
        lines.append(f"  {current[0]['heading']}")
    lines += [f"    ☐ {t['text'] or '(empty)'}" for t in current]
    if older and show_older:
        lines.append("  Older")
        lines += [f"    ☐ {t['text'] or '(empty)'}" for t in older]
    elif older:
        lines.append(
            f"  ({len(older)} older task{'s' if len(older) != 1 else ''} still pending: "
            f"ask for the full list to see {'them' if len(older) != 1 else 'it'}.)"
        )
    return "\n".join(lines)


def plan_add_heading(heading: str, month: Optional[str] = None) -> Tuple[str, str, str]:
    """Prepare to add a heading to a month page."""
    heading = _clean_title(heading)
    page_id, title = find_month_page(month)
    return page_id, short_title(title), heading


def add_heading(page_id: str, heading: str, page_name: str = "") -> str:
    """Append a Heading 2 block to a month page."""
    heading = _clean_title(heading)
    _request("PATCH", f"/blocks/{page_id}/children", json={
        "children": [{
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": [{
                    "type": "text",
                    "text": {"content": heading}
                }]
            }
        }]
    })
    return f"Added the heading '{heading}' to {page_name}, ma'am."


def add_todo(page_id: str, text: str, page_name: str = "") -> str:
    text = " ".join((text or "").split())[:200]
    if not text:
        raise NotionError("What should the to-do say, ma'am?")
    _request("PATCH", f"/blocks/{page_id}/children", json={
        "children": [{
            "object": "block",
            "type": "to_do",
            "to_do": {
                "rich_text": [{"type": "text", "text": {"content": text}}],
                "checked": False
            }
        }]
    })
    return f"Added '{text}' to your {page_name} page, ma'am." if page_name else f"Added '{text}', ma'am."


def _clean_page_id(value: str) -> str:
    v = re.sub(r"[?#].*$", "", (value or "").strip().strip("\"'")).replace("-", "")
    tail = v[-32:]
    if len(v) >= 32 and re.fullmatch(r"[0-9a-fA-F]{32}", tail):
        return tail.lower()
    raise NotionError(
        "The parent page ID in the .env file doesn't look right, ma'am. "
        "It should be the 32 letters and numbers at the end of the page's link."
    )


def parent_page() -> Tuple[str, str]:
    raw = os.getenv("NOTION_PARENT_ID", "").strip()
    if not raw:
        raise NotionError(
            "I don't know where to put new pages yet, ma'am. Put NOTION_PARENT_ID=<page id> in the .env file."
        )
    pid = _clean_page_id(raw)
    name = " ".join(re.sub(r"[^A-Za-z0-9' ]", " ", _title(_request("GET", f"/pages/{pid}"))).split())
    return pid, name or "that page"


def _clean_title(title: str) -> str:
    t = " ".join((title or "").strip().strip("\"'“”‘’").split())
    t = re.sub(r"[.!?]+$", "", t).strip()
    if not t:
        raise NotionError("What should the page be called, ma'am?")
    return t[:150]


def plan_create_page(title: str) -> Tuple[str, str, str]:
    title = _clean_title(title)
    pid, name = parent_page()
    return pid, name, title


def create_page(parent_id: str, title: str, parent_name: str = "") -> Tuple[str, str]:
    data = _request("POST", "/pages", json={
        "parent": {"page_id": parent_id},
        "properties": {
            "title": {"title": [{"type": "text", "text": {"content": title}}]}
        }
    })
    where = f" inside {parent_name}" if parent_name else ""
    return f"Created the page '{title}'{where}, ma'am.", data.get("url", "")


def check_parent() -> str:
    try:
        pid, name = parent_page()
        return f"OK   new pages will be created inside {name!r} ({pid[:8]}…{pid[-6:]})"
    except NotionError as e:
        return f"BAD  {e}"


def describe_pages(month: Optional[str] = None) -> str:
    found = month_candidates(month)
    if not found:
        return "BAD  no shared page looks like that month. Is it shared with the integration (page menu -> Connections)?"
    chosen = None
    try:
        chosen = find_month_page(month)[0]
    except NotionError:
        pass
    lines = [f"{len(found)} page(s) look like this month:"]
    for f in found[:8]:
        try:
            todos = get_todos(f["id"])
            counts = f"{len(todos)} to-dos, {sum(1 for t in todos if not t['checked'])} pending"
        except NotionError:
            counts = "can't read it"
        mark = "  <== Jarvis uses this one" if f["id"] == chosen else ""
        lines.append(
            f"  {page_ref(f['id'])}  edited {f['edited'][:10] or '?'}  {counts}  {f['title']!r}{mark}"
        )
    lines.append("Compare the ID with the PAGE value at the bottom of your Notion window.")
    return "\n".join(lines)


def describe_structure(month: Optional[str] = None) -> str:
    page_id, title = find_month_page(month)
    todos, headings = _scan(page_id)
    lines = [f"{short_title(title)}  {page_ref(page_id)}: {len(todos)} to-dos, {len(headings)} heading block(s)"]
    before = [t for t in todos if not t["heading"]]
    if before:
        lines.append(
            f"  (before any heading) {len(before)} to-dos, "
            f"{sum(1 for t in before if not t['checked'])} pending"
        )
    for h in headings:
        under = [t for t in todos if t["heading"] == h]
        kind = "date" if is_date_heading(h) else "text"
        lines.append(
            f"  [{kind}] {h!r}: {len(under)} to-dos, "
            f"{sum(1 for t in under if not t['checked'])} pending"
        )
    if not headings:
        lines.append(
            "  No heading blocks found. If you see date lines on the page, they are probably bold text in a normal "
            "paragraph. Change them to Heading 1/2/3 (type /h1 in Notion) and Jarvis will see them."
        )
    return "\n".join(lines)


def check() -> str:
    lines = []
    try:
        page_id, title = find_month_page()
        lines.append(f"OK   found this month's page: {title!r}")
        lines.append(f"     page ID {page_ref(page_id)}  (Notion shows this at the bottom of the page)")
        todos = get_todos(page_id)
        pending = [t for t in todos if not t["checked"]]
        lines.append(f"OK   {len(todos)} to-dos on it, {len(pending)} pending")
        for t in pending[:5]:
            lines.append(f"       ☐ {t['text']}")
        if not todos:
            lines.append("     0 to-dos is suspicious: run  python tools/notion_tools.py --pages  to see every candidate page")
    except NotionError as e:
        lines.append(f"BAD  {e}")
    if os.getenv("NOTION_PARENT_ID", "").strip():
        lines.append(check_parent())
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Notion helper")
    ap.add_argument("--check", action="store_true", help="test the key and read this month's page")
    ap.add_argument("--pending", nargs="?", const="", metavar="MONTH", help="print the pending to-dos")
    ap.add_argument("--pages", nargs="?", const="", metavar="MONTH", help="list every page that looks like the month")
    ap.add_argument("--current", nargs="?", const="", metavar="MONTH", help="print only the newest (bottom-of-page) pending to-dos")
    ap.add_argument("--structure", nargs="?", const="", metavar="MONTH", help="show the headings Jarvis sees on the page")
    ap.add_argument("--older", action="store_true", help="with --current: also list the older pending to-dos")
    ap.add_argument("--parent", action="store_true", help="check where new pages will be created (NOTION_PARENT_ID)")
    args = ap.parse_args()
    try:
        if args.parent:
            print(check_parent())
        elif args.pages is not None:
            print(describe_pages(args.pages or None))
        elif args.structure is not None:
            print(describe_structure(args.structure or None))
        elif args.current is not None:
            print(list_current(args.current or None, show_older=args.older))
        elif args.pending is not None:
            print(list_pending(args.pending or None))
        else:
            print(check())
    except NotionError as e:
        print(f"BAD  {e}")
