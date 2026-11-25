import re

SYSTEM_TEMPLATE = """You are Jarvis, a concise desktop assistant. Address the user as 'ma'am'.

TOOLS:
{tools}

RULES:
- If a tool is needed, reply with ONLY JSON and nothing else: {"tool": "<name>", "args": {...}}
- For several tools, reply with a JSON list: [{"tool": "...", "args": {...}}, ...]
- If no tool is needed, reply in one or two plain sentences with no JSON.
- Use only the tools listed. Never invent tool names or arguments.
{extra_rules}
EXAMPLES:
{examples}
"""

BASE_EXAMPLES = """User: what time is it
{"tool": "get_time", "args": {}}
User: remember my exam is on Friday
{"tool": "remember", "args": {"fact": "Exam is on Friday"}}
User: add a task to buy a laptop charger by tomorrow
{"tool": "add_task", "args": {"task": "Buy laptop charger", "due_date": "tomorrow"}}
User: mark task 3 as done
{"tool": "complete_task", "args": {"task_id": 3}}
User: how are you?
I'm doing well, ma'am. How can I help?"""

FILE_RULES = """- Write file paths with forward slashes, e.g. D:/notes/a.txt. A bare name like notes.txt means the sandbox folder; words like downloads, desktop, documents mean those folders (downloads/report.pdf).
- Never ask for confirmation yourself: the delete and overwrite tools ask the user automatically."""

FILE_EXAMPLES = """User: list my downloads
{"tool": "list_files", "args": {"path": "downloads"}}
User: make a folder called projects in the sandbox
{"tool": "make_folder", "args": {"path": "sandbox/projects"}}
User: create notes.txt with the text buy milk
{"tool": "create_file", "args": {"path": "notes.txt", "content": "buy milk"}}
User: add call mom to notes.txt
{"tool": "append_file", "args": {"path": "notes.txt", "content": "call mom"}}
User: rename notes.txt to todo.txt
{"tool": "rename_file", "args": {"path": "notes.txt", "new_name": "todo.txt"}}
User: move todo.txt to projects
{"tool": "move_file", "args": {"source": "todo.txt", "destination": "projects"}}
User: delete todo.txt
{"tool": "delete_file", "args": {"path": "todo.txt"}}
User: undo that
{"tool": "undo_last", "args": {}}
User: find my resume
{"tool": "find_file", "args": {"query": "resume"}}
User: show me files like invoice
{"tool": "search_files", "args": {"query": "invoice"}}
User: open number 2
{"tool": "open_match", "args": {"number": 2}}
User: open downloads/notes.txt
{"tool": "open_file", "args": {"path": "downloads/notes.txt"}}
User: unzip the project zip
{"tool": "unzip_file", "args": {"archive": "project"}}
User: zip my demolearn folder
{"tool": "zip_files", "args": {"source": "demolearn"}}
User: organize my downloads by date
{"tool": "organize_folder", "args": {"path": "downloads", "by": "date"}}"""

# Messages that look like file requests get the file tools; everything else gets the base tools.
FILE_HINT = re.compile(
    r"\b(files?|folders?|directory|directories|sandbox|desktop|downloads?|documents|pictures|trash|rename|undo|find|locate|open|index|zip|unzip|extract|organi[sz]e|tidy)\b"
    r"|\b[\w\-]+\.(txt|md|py|json|csv|log|pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|html?)\b",
    re.IGNORECASE,
)


def looks_like_file_request(text: str) -> bool:
    return bool(FILE_HINT.search(text))


def describe_tools(tools_list) -> str:
    """Compact one-line-per-tool description: name(arg: type, optional?: type): purpose."""
    lines = []
    for t in tools_list:
        schema = t["input_schema"]
        required = set(schema.get("required", []))
        args = ", ".join(
            f"{n}{'' if n in required else '?'}: {p.get('type', 'string')}"
            for n, p in schema.get("properties", {}).items()
        )
        lines.append(f"- {t['name']}({args}): {t['description']}")
    return "\n".join(lines)


def build_system_prompt(tool_descriptions: str, examples: str = BASE_EXAMPLES, extra_rules: str = "") -> str:
    prompt = SYSTEM_TEMPLATE.replace("{tools}", tool_descriptions)
    prompt = prompt.replace("{extra_rules}", extra_rules)
    return prompt.replace("{examples}", examples)
