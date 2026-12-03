"""
notion_route.py - voice/text commands for your Notion to-dos and pages.
Now with Context Memory: if you just asked for a Notion list, you can say
"tick the 1st one" without needing to say "notion" again!
"""
import os
import re
import webbrowser

from tools import notion_tools as nt
from tools.fs.confirm import confirm_manager

REQUIRE_NOTION_FOR_PAGES = False

PRE = r"(?:(?:hey|hi|ok|okay|jarvis|please|pls|plz|can\s+(?:you|u)|could\s+(?:you|u)|would\s+(?:you|u))\b[,\s]*)*"
TAIL = r"(?:[,\s]+(?:jarvis|please|ma'am))*\s*[.!?]?\s*$"
OPEN = r"(?:open\s+notion\s*(?:and\s+|then\s+|,\s*)?)?"

NOTION = re.compile(r"\bnotion\b", re.I)
OPEN_NOTION_RE = re.compile(rf"^{PRE}open\s+(?:my\s+)?notion{TAIL}", re.I)

ADD_RE = re.compile(
    rf"^{PRE}{OPEN}add\s+(?:a\s+|an\s+)?(?:task\s+|to[\s-]?do\s+)?(?P<task>.+?)\s+(?:to|in|on)\s+(?:my\s+|the\s+)?notion"
    rf"(?:\s+(?:to[\s-]?do(?:\s+list)?|page|tasks?|list))?(?:\s+(?:for|in)\s+(?P<month>[a-z]+))?{TAIL}", re.I)

ADD_HEADING_RE = re.compile(
    rf"^{PRE}{OPEN}(?:add|create|insert)\s+"
    rf"(?:a\s+)?(?:new\s+)?(?:header|heading)\s+"
    rf"(?:called\s+|named\s+)?(?P<heading>.+?)\s+"
    rf"(?:to|in|on)\s+(?:my\s+)?notion"
    rf"(?:\s+page)?{TAIL}",
    re.I
)

TICK_RE = re.compile(
    rf"^{PRE}{OPEN}(?:mark|tick|check\s+off|check|complete|finish|cross\s+off)\s+(?:off\s+)?(?:the\s+)?(?P<task>.+?)"
    rf"(?:\s+(?:task|one|item|to[\s-]?do))?(?:\s+(?:as\s+)?(?:done|complete|completed|finished|off))?"
    rf"(?:\s+(?:in|on|from)\s+(?:my\s+)?notion)?{TAIL}", re.I)

NAME_LEAD = (r"(?:(?:and|then|,)\s*)?(?:(?:name|call|title)\s+(?:it|the\s+page|this\s+page)\s+|named\s+|called\s+|titled\s+|"
             r"with\s+(?:the\s+)?(?:name|title)\s+)")

CREATE_RE = re.compile(
    rf"^{PRE}{OPEN}(?:create|make|start|new)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:notion\s+)?page"
    rf"(?:\s+(?:in|on|to|inside)\s+(?:my\s+)?notion)?"
    rf"\s*{NAME_LEAD}[:\"“'‘]?\s*(?P<title>.+?)[\"”'’]?"
    rf"(?:\s+(?:in|on)\s+(?:my\s+)?notion)?{TAIL}", re.I)

CREATE_BARE_RE = re.compile(
    rf"^{PRE}{OPEN}(?:create|make|start|new)\s+(?:a\s+|an\s+)?(?:new\s+)?"
    rf"(?:notion\s+page|page\s+(?:in|on|to)\s+(?:my\s+)?notion){TAIL}", re.I)

PENDING_WORDS = re.compile(r"\b(?:pending|to[\s-]?dos?|to\s+the\s+list|totalist|todoist|to\s+do\s+list|tasks?|left|remaining|unchecked|incomplete|not\s+done)\b", re.I)

MONTHS = ("january february march april may june july august september october november december").split()
SHORT = {"jan": "january", "feb": "february", "apr": "april", "jun": "june", "jul": "july", "aug": "august",
         "sep": "september", "sept": "september", "oct": "october", "nov": "november", "dec": "december"}

ORDINAL_MAP = {
    "1": 1, "1st": 1, "first": 1, "one": 1,
    "2": 2, "2nd": 2, "second": 2, "two": 2,
    "3": 3, "3rd": 3, "third": 3, "three": 3,
    "4": 4, "4th": 4, "fourth": 4, "four": 4,
    "5": 5, "5th": 5, "fifth": 5, "five": 5,
    "6": 6, "6th": 6, "sixth": 6, "six": 6,
    "7": 7, "7th": 7, "seventh": 7, "seven": 7,
    "8": 8, "8th": 8, "eighth": 8, "eight": 8,
    "9": 9, "9th": 9, "ninth": 9, "nine": 9,
    "10": 10, "10th": 10, "tenth": 10, "ten": 10
}

SECTION_TICK_RE = re.compile(
    rf"^{PRE}{OPEN}(?:mark|tick|check\s+off|check|complete|finish|cross\s+off)\s+"
    rf"(?:the\s+)?(?P<ord>\d+(?:st|nd|rd|th)?|first|second|third|fourth|fifth|"
    rf"sixth|seventh|eighth|ninth|tenth|one|two|three|four|five|six|seven|eight|nine|ten)\s+"
    rf"(?:task|one|item)\s+(?:in|under)\s+(?:the\s+)?"
    rf"(?P<section>.+?)(?:\s+header)?"
    rf"(?:\s+(?:in|on)\s+(?:my\s+)?notion)?{TAIL}",
    re.I
)

_NOTION_CONTEXT = False


def _month_in(text: str):
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in MONTHS:
            return w.capitalize()
        if w in SHORT:
            return SHORT[w].capitalize()
    return None


def _open_notion() -> None:
    try:
        os.startfile("notion://")
    except (AttributeError, OSError):
        webbrowser.open("https://www.notion.so")


def _open_url(url: str) -> None:
    if not url:
        return
    try:
        os.startfile(url.replace("https://", "notion://", 1))
    except (AttributeError, OSError):
        webbrowser.open(url)


def route_notion(text: str):
    global _NOTION_CONTEXT
    raw = (text or "").strip()

    if NOTION.search(raw):
        _NOTION_CONTEXT = True

    creating = CREATE_RE.match(raw) or CREATE_BARE_RE.match(raw)

    if not _NOTION_CONTEXT and not (creating and not REQUIRE_NOTION_FOR_PAGES):
        return None

    if not NOTION.search(raw) and re.match(
        r"^(?:what time|what date|find|open chrome|search web|zip|unzip)\b", raw, re.I
    ):
        _NOTION_CONTEXT = False
        return None

    try:
        # --- open notion ---
        if OPEN_NOTION_RE.match(raw):
            _open_notion()
            _NOTION_CONTEXT = True
            return "Opening Notion, ma'am."

        # --- create a page ---
        if m := CREATE_RE.match(raw):
            if REQUIRE_NOTION_FOR_PAGES and not NOTION.search(raw):
                return None
            want_open = bool(re.search(r"\bopen\s+notion\b", raw, re.I))
            parent_id, parent_name, title = nt.plan_create_page(m["title"])

            def make_page():
                message, url = nt.create_page(parent_id, title, parent_name)
                if want_open:
                    _open_url(url)
                return message

            _NOTION_CONTEXT = True
            return confirm_manager.add(
                f"create the page '{title}' in Notion",
                make_page,
                question=f"Create a page named '{title}' inside '{parent_name}' in Notion, ma'am?"
            )

        if CREATE_BARE_RE.match(raw):
            return "What should the page be called, ma'am? Say: create a notion page named, and then the name."

        # --- add a heading inside a month page ---
        # This must be checked BEFORE ADD_RE so "add heading..." isn't treated as a task.
        if m := ADD_HEADING_RE.match(raw):
            heading = m["heading"].strip()
            month = _month_in(heading) or _month_in(raw)
            page_id, page_name, heading = nt.plan_add_heading(heading, month)
            _NOTION_CONTEXT = True

            return confirm_manager.add(
                f"add heading '{heading}' to Notion",
                lambda: nt.add_heading(page_id, heading, page_name),
                question=f"Add the heading '{heading}' to your {page_name} page, ma'am?"
            )

        # --- to-dos ---
        month = _month_in(raw)

        if m := ADD_RE.match(raw):
            task = m["task"].strip()
            month = _month_in(m["month"] or "") or month
            page_id, name = nt.plan_add(month)
            _NOTION_CONTEXT = True
            return confirm_manager.add(
                f"add '{task}' to Notion",
                lambda: nt.add_todo(page_id, task, name),
                question=f"Add '{task}' to your {name} page, ma'am?"
            )

        # --- tick a numbered task inside a specific heading ---
        if m := SECTION_TICK_RE.match(raw):
            ordinal_str = m["ord"].lower()
            index = ORDINAL_MAP.get(ordinal_str)

            if index:
                heading = m["section"].strip()
                month = _month_in(heading) or _month_in(raw)
                block_id, task = nt.plan_tick_by_index(index, month, heading=heading)
                _NOTION_CONTEXT = True

                return confirm_manager.add(
                    f"tick '{task}' under '{heading}' in Notion",
                    lambda: nt.tick(block_id, task),
                    question=f"Tick task number {index} ('{task}') under '{heading}'' in Notion, ma'am?"
                )

        if m := TICK_RE.match(raw):
            query = m["task"].strip()
            query = re.sub(
                r"\b(?:in|on|from)\s+(?:my\s+)?notion(?:\s+to\s+do\s+list)?\b",
                "", query, flags=re.I
            ).strip()

            match = re.match(
                r"^(?:the\s+|number\s+)?(?P<ord>\d+(?:st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|one|two|three|four|five|six|seven|eight|nine|ten)(?:\s+(?:task|one|item))?$",
                query, re.I
            )

            if match:
                ordinal_str = match.group("ord").lower()
                index = ORDINAL_MAP.get(ordinal_str)
                if index:
                    try:
                        block_id, task = nt.plan_tick_by_index(index, month)
                        _NOTION_CONTEXT = True
                        return confirm_manager.add(
                            f"tick '{task}' in Notion",
                            lambda: nt.tick(block_id, task),
                            question=f"Tick number {index} ('{task}') in Notion, ma'am?"
                        )
                    except nt.NotionError as e:
                        return f"❌ {e}"

            block_id, task = nt.plan_tick(query, month)
            if re.search(r"\bopen\s+notion\b", raw, re.I):
                _open_notion()
            _NOTION_CONTEXT = True
            return confirm_manager.add(
                f"tick '{task}' in Notion",
                lambda: nt.tick(block_id, task),
                question=f"Tick '{task}' in Notion, ma'am?"
            )

        if PENDING_WORDS.search(raw):
            if re.search(r"\bopen\s+notion\b", raw, re.I):
                _open_notion()
            _NOTION_CONTEXT = True
            return nt.list_pending(month)

    except nt.NotionError as e:
        return f"❌ {e}"
    except Exception as e:
        return f"❌ Notion action failed: {e}"

    return None
