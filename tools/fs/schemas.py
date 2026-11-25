"""schemas.py - tool descriptions the AI model sees, plus the name -> function map."""
from tools.fs import archives, basic_ops, finder, opener, organizer

_PATH_HELP = ("A name like notes.txt means the sandbox folder. Use downloads/x.pdf, desktop/x, "
              "documents/x for those folders, or a full path like D:/folder/x.txt.")


def _schema(props: dict, required: list | None = None) -> dict:
    out = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


FILE_TOOLS_LIST = [
    {
        "name": "list_files",
        "description": "Lists the files and folders inside a folder. " + _PATH_HELP,
        "input_schema": _schema({"path": {"type": "string", "description": "Folder to list (default: sandbox)"}}),
    },
    {
        "name": "read_file",
        "description": "Shows the start of a plain-text file. " + _PATH_HELP,
        "input_schema": _schema({"path": {"type": "string", "description": "File to read"}}, ["path"]),
    },
    {
        "name": "file_info",
        "description": "Shows size, location and modified date of a file or folder.",
        "input_schema": _schema({"path": {"type": "string", "description": "File or folder"}}, ["path"]),
    },
    {
        "name": "create_file",
        "description": "Creates a new file, optionally with text. Won't replace an existing file.",
        "input_schema": _schema({
            "path": {"type": "string", "description": "Where to create it"},
            "content": {"type": "string", "description": "Text to put inside (optional)"},
        }, ["path"]),
    },
    {
        "name": "write_file",
        "description": "Replaces the whole content of a file with new text (asks the user first).",
        "input_schema": _schema({
            "path": {"type": "string", "description": "File to overwrite"},
            "content": {"type": "string", "description": "The new full text"},
        }, ["path", "content"]),
    },
    {
        "name": "append_file",
        "description": "Adds text to the end of a file.",
        "input_schema": _schema({
            "path": {"type": "string", "description": "File to add to"},
            "content": {"type": "string", "description": "Text to add"},
        }, ["path", "content"]),
    },
    {
        "name": "make_folder",
        "description": "Creates a new folder.",
        "input_schema": _schema({"path": {"type": "string", "description": "Folder to create"}}, ["path"]),
    },
    {
        "name": "move_file",
        "description": "Moves a file or folder to another location (never overwrites).",
        "input_schema": _schema({
            "source": {"type": "string", "description": "What to move"},
            "destination": {"type": "string", "description": "Target folder or new path"},
        }, ["source", "destination"]),
    },
    {
        "name": "rename_file",
        "description": "Renames a file or folder in place.",
        "input_schema": _schema({
            "path": {"type": "string", "description": "What to rename"},
            "new_name": {"type": "string", "description": "New name only, no folders"},
        }, ["path", "new_name"]),
    },
    {
        "name": "delete_file",
        "description": "Moves a file or folder to the trash (asks the user first; can be undone).",
        "input_schema": _schema({"path": {"type": "string", "description": "What to delete"}}, ["path"]),
    },
    {
        "name": "find_file",
        "description": ("Finds a file or folder by an approximate name anywhere on the user's drives, "
                        "then asks the user to confirm before opening it. Use for 'find my resume', 'open the invoice pdf'."),
        "input_schema": _schema({
            "query": {"type": "string", "description": "Part of the name, e.g. 'resume' or 'invoice march pdf'"},
            "kind": {"type": "string", "description": "'file', 'folder' or 'any' (default)"},
        }, ["query"]),
    },
    {
        "name": "search_files",
        "description": "Lists the closest matches for an approximate name (no opening). Use for 'show files like invoice'.",
        "input_schema": _schema({
            "query": {"type": "string", "description": "Part of the name"},
            "kind": {"type": "string", "description": "'file', 'folder' or 'any' (default)"},
        }, ["query"]),
    },
    {
        "name": "open_match",
        "description": "Opens one of the numbered matches from the last search or find.",
        "input_schema": _schema({"number": {"type": "integer", "description": "Which match, e.g. 2"}}, ["number"]),
    },
    {
        "name": "open_file",
        "description": "Opens a file or folder whose exact path the user gave (documents, images, media only).",
        "input_schema": _schema({"path": {"type": "string", "description": "Exact path, e.g. downloads/notes.txt"}}, ["path"]),
    },
    {
        "name": "index_status",
        "description": "Says how many files are in the search index and whether it is still scanning.",
        "input_schema": _schema({}),
    },
    {
        "name": "rebuild_index",
        "description": "Rescans the drives in the background to refresh the file search index.",
        "input_schema": _schema({}),
    },
    {
        "name": "zip_files",
        "description": "Zips a file or folder into a new .zip next to it. Never overwrites.",
        "input_schema": _schema({
            "source": {"type": "string", "description": "File or folder to zip (a path or part of its name)"},
            "name": {"type": "string", "description": "Name for the zip (optional)"},
        }, ["source"]),
    },
    {
        "name": "unzip_file",
        "description": "Extracts a .zip into a NEW folder (next to it unless a destination is given).",
        "input_schema": _schema({
            "archive": {"type": "string", "description": "The zip (a path or part of its name)"},
            "destination": {"type": "string", "description": "Where to extract (optional)"},
        }, ["archive"]),
    },
    {
        "name": "list_archive",
        "description": "Shows what is inside a .zip without extracting it.",
        "input_schema": _schema({"archive": {"type": "string", "description": "The zip (a path or part of its name)"}}, ["archive"]),
    },
    {
        "name": "organize_folder",
        "description": ("Tidies a folder's files into sub-folders by type or date. Shows a plan and asks "
                        "before moving anything; one undo reverses it."),
        "input_schema": _schema({
            "path": {"type": "string", "description": "Folder to organize, e.g. downloads"},
            "by": {"type": "string", "description": "'type' (default), 'date' or 'both'"},
        }, ["path"]),
    },
    {
        "name": "undo_last",
        "description": "Undoes the most recent file change (create, move, rename, edit or delete).",
        "input_schema": _schema({}),
    },
]

FILE_TOOL_FUNCTIONS = {
    "list_files": basic_ops.list_files,
    "read_file": basic_ops.read_file,
    "file_info": basic_ops.file_info,
    "create_file": basic_ops.create_file,
    "write_file": basic_ops.write_file,
    "append_file": basic_ops.append_file,
    "make_folder": basic_ops.make_folder,
    "move_file": basic_ops.move_file,
    "rename_file": basic_ops.rename_file,
    "delete_file": basic_ops.delete_file,
    "undo_last": basic_ops.undo_last,
    "find_file": finder.find_file,
    "search_files": finder.search_files,
    "open_match": finder.open_match,
    "open_file": opener.open_file,
    "index_status": finder.index_status,
    "rebuild_index": finder.rebuild_index,
    "zip_files": archives.zip_files,
    "unzip_file": archives.unzip_file,
    "list_archive": archives.list_archive,
    "organize_folder": organizer.organize_folder,
}

FILE_TOOL_NAMES = set(FILE_TOOL_FUNCTIONS)
