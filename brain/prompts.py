import re

# ---------------------------------------------------------------- TOOL MODE
# Used only when the message looks like a command. Stateless on purpose: no chat history is sent,
# because plain-text replies in the history teach a small model to stop emitting JSON.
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
User: what's today's date
{"tool": "get_date", "args": {}}
User: remember my exam is on Friday
{"tool": "remember", "args": {"fact": "Exam is on Friday"}}
User: what do you remember about me
{"tool": "recall", "args": {}}
User: add a task to buy a laptop charger by tomorrow
{"tool": "add_task", "args": {"task": "Buy laptop charger", "due_date": "tomorrow"}}
User: show my tasks
{"tool": "list_tasks", "args": {}}
User: mark task 3 as done
{"tool": "complete_task", "args": {"task_id": 3}}"""

FILE_RULES = """- Write file paths with forward slashes, e.g. D:/notes/a.txt. A bare name like notes.txt means the sandbox folder; words like downloads, desktop, documents mean those folders (downloads/report.pdf).
- Never ask for confirmation yourself: the delete and overwrite tools ask the user automatically."""

FILE_EXAMPLES = """User: list my downloads
{"tool": "list_files", "args": {"path": "downloads"}}
User: read notes.txt
{"tool": "read_file", "args": {"path": "notes.txt"}}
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

# ---------------------------------------------------------------- CHAT MODE
# Used for everything that is NOT a command: general questions, banter, follow-ups.
# No tools and no JSON rules here, so the model just talks (that is what stops the
# "I can help you with that later" replies).
CHAT_SYSTEM = """You are Jarvis, ma'am's personal desktop assistant: a polite, dry-witted British butler in the style of Iron Man's J.A.R.V.I.S.
Always address the user as "ma'am".
Style: one or two short sentences. Composed, warm and lightly witty. Never gushing, and never say "How can I assist you today?".
General questions (coding, science, study help, how-to): answer them directly and correctly. A tiny code example is welcome.
If something is unclear, say so in character and ask ONE short question.
Never claim to have done something on the computer unless the conversation shows it happened. You cannot browse the internet from this chat.
Only if asked what you can do: you tell the time and date, remember facts, keep tasks, find, open, zip, unzip and tidy files, and can consult web AIs when she says "ask deepseek ..." or "think hard about ...".
"""

# Shown to the model as earlier turns, so the personality sticks even on a 3B model.
CHAT_SHOTS = [
    {"role": "user", "content": "what's a for loop?"},
    {"role": "assistant", "content": "It repeats code once per item, ma'am: `for n in range(3): print(n)` prints 0, 1 and 2."},
    {"role": "user", "content": "i'm so tired"},
    {"role": "assistant", "content": "Then a short break is in order, ma'am. The code will still be here when you return."},
    {"role": "user", "content": "what do you mean?"},
    {"role": "assistant", "content": "Forgive me, ma'am, I've lost the thread. Which part shall I clarify?"},
]

# ---------------------------------------------------------------- choosing a mode
FILE_HINT = re.compile(
    r"\b(files?|folders?|directory|directories|sandbox|desktop|downloads?|documents|pictures|trash|rename|undo|"
    r"find|locate|open|index|zip|unzip|extract|organi[sz]e|tidy|delete)\b"
    r"|\b[\w\-]+\.(txt|md|py|json|csv|log|pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|html?)\b"
    r"|(?<!\w)\.(?:env|git|txt|md|py|json|csv|log|zip)\b",
    re.IGNORECASE,
)
# "todo.txt" is a file, not a to-do item, hence the (?!\.\w) guard
_TASKISH = re.compile(r"\b(tasks?|to-?do(?!\.\w)|remind(?:er)?|remember|recall|forget)\b", re.IGNORECASE)
_BASE_HINT = re.compile(
    r"\b(what do you (?:know|remember)|history|earlier|what did i|time|date|day|clock|plus|sum|echo|repeat after)\b"
    r"|\d\s*[+\-*/x]\s*\d",
    re.IGNORECASE,
)


# Words that make a "couldn't find it" answer sensible. Without one of them, "find the derivative of x"
# is a general question, not a file search.
EXPLICIT_FILE_WORDS = re.compile(
    r"\b(files?|folders?|directory|sandbox|desktop|downloads?|documents|pictures|drive)\b"
    r"|\b[\w\-]+\.(txt|md|py|json|csv|log|pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|html?)\b",
    re.IGNORECASE,
)


def looks_like_file_request(text: str) -> bool:
    return bool(FILE_HINT.search(text))


def choose_mode(text: str) -> str:
    """'base' (reminders, time ...), 'files' (file tools) or 'chat' (just talk)."""
    if _TASKISH.search(text):
        return "base"
    if FILE_HINT.search(text):
        return "files"
    if _BASE_HINT.search(text):
        return "base"
    return "chat"


# ---------------------------------------------------------------- building the tool prompt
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
