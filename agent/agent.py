import os
import sys
import json
import re
import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

from dotenv import load_dotenv

# Add the project root to the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.tool_registry import TOOLS_LIST, TOOL_FUNCTIONS
from tools.fs import FILE_TOOL_NAMES, focus
from tools.fs.confirm import confirm_manager
from tools.fs.finder import get_index
from memory.database import log_interaction, init_database
from memory.obsidian_sync import ObsidianSync
from brain.brain import call_llm, check_server, warm_up
from brain.prompts import (CHAT_SHOTS, CHAT_SYSTEM, FILE_EXAMPLES, FILE_RULES, build_system_prompt,
                           choose_mode, describe_tools, EXPLICIT_FILE_WORDS)
from brain.conversation import ChatMemory, resolve_reference, social_reply
from brain.router import route

load_dotenv()

MAX_INPUT_LENGTH = 1000
API_TIMEOUT = 30.0

# Tools whose result is already a friendly sentence: skip the 2nd LLM call
DIRECT_TOOLS = {
    "get_time", "get_date", "echo", "remember", "recall",
    "add_task", "list_tasks", "complete_task", "get_history",
}
DIRECT_TOOLS |= FILE_TOOL_NAMES

EXIT_WORDS = {"exit", "quit", "bye", "goodbye"}


def is_exit(text: str) -> bool:
    """True for short messages like 'exit', 'exit dear', 'ok bye jarvis'."""
    words = re.findall(r"[a-z']+", text.lower())
    return 0 < len(words) <= 4 and any(w in EXIT_WORDS for w in words)


@dataclass
class ToolCall:
    tool: str
    args: Dict[str, Any]


class ToolValidator:
    @staticmethod
    def validate(tool_name: str, tool_args: Dict[str, Any]) -> Tuple[bool, str]:
        tool_schema = next((t for t in TOOLS_LIST if t["name"] == tool_name), None)
        if not tool_schema:
            return False, f"Tool '{tool_name}' not found in registry"
        required = tool_schema.get("input_schema", {}).get("required", [])
        for prop_name in required:
            if prop_name not in tool_args:
                return False, f"Missing required argument '{prop_name}' for tool '{tool_name}'"
        return True, ""


class ToolCallParser:
    """Finds tool calls anywhere in the model's reply, tolerating missing 'args' and 'arguments'."""

    @staticmethod
    def _as_calls(data) -> List[ToolCall]:
        items = data if isinstance(data, list) else [data]
        calls = []
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("tool"), str):
                args = item.get("args", item.get("arguments"))
                calls.append(ToolCall(tool=item["tool"], args=args if isinstance(args, dict) else {}))
        return calls

    @staticmethod
    def parse(response_text: str) -> List[ToolCall]:
        decoder = json.JSONDecoder()
        calls, i = [], 0
        while i < len(response_text):
            if response_text[i] in "[{":
                try:
                    data, end = decoder.raw_decode(response_text, i)
                    found = ToolCallParser._as_calls(data)
                    if found:
                        calls.extend(found)
                        i = end
                        continue
                except json.JSONDecodeError:
                    pass
            i += 1
        return calls


TYPE_CASTS = {"integer": int, "number": float, "string": str}


def clean_args(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Drop hallucinated args and cast values to the schema's types."""
    schema = next((t for t in TOOLS_LIST if t["name"] == tool_name), None)
    if not schema:
        return args
    props = schema["input_schema"].get("properties", {})
    cleaned = {}
    for name, value in args.items():
        if name not in props:
            continue
        cast = TYPE_CASTS.get(props[name].get("type"))
        try:
            cleaned[name] = cast(value) if cast and value is not None else value
        except (TypeError, ValueError):
            cleaned[name] = value
    return cleaned


class ToolBatcher:
    @staticmethod
    async def execute_tool_async(tool_name: str, tool_args: Dict[str, Any]) -> Tuple[str, Any]:
        try:
            tool_args = clean_args(tool_name, tool_args)
            is_valid, error_msg = ToolValidator.validate(tool_name, tool_args)
            if not is_valid:
                return (tool_name, f"Error: {error_msg}")
            if tool_name in TOOL_FUNCTIONS:
                return (tool_name, TOOL_FUNCTIONS[tool_name](**tool_args))
            return (tool_name, f"Unknown tool '{tool_name}'")
        except Exception as e:
            return (tool_name, f"Error executing tool: {str(e)}")

    @staticmethod
    async def execute_tools_in_parallel(tool_calls: List[ToolCall]) -> List[Tuple[str, Any]]:
        if not tool_calls:
            return []
        return list(await asyncio.gather(
            *[ToolBatcher.execute_tool_async(tc.tool, tc.args) for tc in tool_calls]
        ))


_JSONISH = re.compile(r'^\s*[\[{].*"tool"', re.DOTALL)


def clean_chat_reply(text: str) -> str:
    """Tidy what the chat model says: no 'Jarvis:' prefix, no stray JSON, a sane length."""
    text = text.strip().strip('"').strip()
    text = re.sub(r"^(?:jarvis|assistant)\s*:\s*", "", text, flags=re.IGNORECASE)
    if _JSONISH.match(text):
        return "Forgive me, ma'am, I got my wires crossed. Could you put that another way?"
    if len(text) > 700:
        cut = text[:700]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[: end + 1] if end > 200 else cut.rstrip() + "…"
    return text


class JarvisAgent:
    def __init__(self):
        check_server()
        init_database()
        logger.info(get_index().start_background())      # file index builds in the background
        warm_up()
        self.parser = ToolCallParser()
        self.batcher = ToolBatcher()
        base_tools = [t for t in TOOLS_LIST if t["name"] not in FILE_TOOL_NAMES]
        file_tools = [t for t in TOOLS_LIST if t["name"] in FILE_TOOL_NAMES]
        self.base_prompt = build_system_prompt(describe_tools(base_tools))
        self.file_prompt = build_system_prompt(describe_tools(file_tools), FILE_EXAMPLES, FILE_RULES)
        self.memory = ChatMemory()
        logger.info("🦾 Jarvis Agent initialized")

    def _sanitize_input(self, user_input: str) -> Tuple[bool, str]:
        if not user_input:
            return False, "Input is empty"
        if len(user_input) > MAX_INPUT_LENGTH:
            return False, "Input too long"
        return True, user_input.strip()

    # ------------------------------------------------------------------ main entry
    def process_command(self, user_input: str) -> str:
        is_valid, sanitized = self._sanitize_input(user_input)
        if not is_valid:
            return f"Invalid input: {sanitized}"
        logger.info(f"Processing command: {sanitized[:100]}...")
        focus.begin_command()
        try:
            reply = self._handle(sanitized)
        finally:
            focus.end_command()
        self.memory.add(sanitized, reply)
        return reply

    
    def _handle(self, text: str) -> str:

        # 1. Pending confirmation
        if confirm_manager.has_pending():
            outcome = confirm_manager.handle(text)
            if outcome is not None:
                log_interaction(
                    command=text,
                    tool_called="confirm",
                    result=outcome
                )
                return outcome

        # 2. Reference resolution
        try:
            referenced = resolve_reference(text, TOOL_FUNCTIONS)
        except Exception as e:
            logger.error("Reference handling failed", exc_info=True)
            referenced = f"❌ {e}"

        if referenced is not None:
            log_interaction(
                command=text,
                tool_called="reference",
                result=referenced
            )
            return referenced

        # 3. Local router (file, archive, time, web actions)
        local_result = route(text)

        if (
            local_result
            and local_result.startswith("I couldn't find anything close")
            and not EXPLICIT_FILE_WORDS.search(text)
        ):
            local_result = None

        if local_result:
            logger.info("⚡ Handled by local router")
            log_interaction(
                command=text,
                tool_called="router",
                result=local_result
            )
            return local_result

        # 4. Small talk
        chat = social_reply(text)
        if chat:
            log_interaction(
                command=text,
                tool_called="social",
                result=chat
            )
            return chat

        # 5. Normal model handling
        try:
            mode = choose_mode(text)

            if mode == "chat":
                return self._chat(text)

            return self._use_tools(text, mode)

        except Exception as e:
            log_interaction(command=text, error=str(e))
            return f"Error processing command: {str(e)}"


    # ------------------------------------------------------------------ chat mode
    def _chat(self, text: str) -> str:
        reply = clean_chat_reply(call_llm(
            text, system=CHAT_SYSTEM, history=CHAT_SHOTS + self.memory.window(),
            temperature=0.6, max_tokens=200,
        ))
        log_interaction(command=text, tool_called="chat", result=reply)
        return reply

    # ------------------------------------------------------------------ tool mode
    def _use_tools(self, text: str, mode: str) -> str:
        system_prompt = self.file_prompt if mode == "files" else self.base_prompt
        # No history here on purpose: it makes a small model stop producing JSON.
        response_text = call_llm(text, system=system_prompt, temperature=0.1)
        tool_calls = self.parser.parse(response_text)
        if not tool_calls:
            # No tool fits after all: let the chat persona answer instead of the terse tool reply.
            return self._chat(text)
        try:
            results = asyncio.run(asyncio.wait_for(self._execute_tool_batch(tool_calls), timeout=API_TIMEOUT))
            tools_used = ', '.join(tc.tool for tc in tool_calls)
            results_str = "\n".join(f"{tool}: {result}" for tool, result in results)

            if confirm_manager.has_pending():
                question = confirm_manager.prompt()
                log_interaction(command=text, tool_called=tools_used, result=question)
                return question

            failed = [r for _, r in results
                      if isinstance(r, str) and r.startswith(("Error", "Unknown tool", "❌"))]
            if failed:
                log_interaction(command=text, tool_called=tools_used, result=results_str, error=failed[0])
                return f"Sorry ma'am, that failed: {failed[0]}"

            if len(tool_calls) == 1 and tool_calls[0].tool in DIRECT_TOOLS:
                final_response = str(results[0][1])
            else:
                final_response = call_llm(
                    f"""You executed tools and got results. Provide a natural response.
User asked: "{text}"
Tools executed: {tools_used}
Tool results:
{results_str}
Give a concise, helpful response.""",
                    system="You are Jarvis, a polite British butler. Address the user as 'ma'am'. Be brief.",
                    temperature=0.5,
                )
            log_interaction(command=text, tool_called=tools_used, result=results_str, error=None)
            return final_response
        except asyncio.TimeoutError:
            log_interaction(command=text, error="Tool timeout")
            return "Tool execution timeout."
        except Exception as e:
            log_interaction(command=text, error=str(e))
            return f"Error executing tools: {str(e)}"

    async def _execute_tool_batch(self, tool_calls: List[ToolCall]) -> List[Tuple[str, Any]]:
        if not tool_calls:
            return []
        return await self.batcher.execute_tools_in_parallel(tool_calls)

    # ------------------------------------------------------------------ terminal loop
    def _sync_obsidian(self) -> None:
        try:
            ObsidianSync().sync_all()
        except Exception as e:
            logger.error(f"Obsidian sync failed: {e}")

    def run_interactive(self):
        print("🦾 Jarvis is online. Type 'exit' to quit.\n")
        while True:
            try:
                user_input = input("You: ").strip()
                if not user_input:
                    continue
                if is_exit(user_input):
                    self._sync_obsidian()
                    print("Jarvis: Goodbye, ma'am!")
                    time.sleep(2)
                    break
                print(f"Jarvis: {self.process_command(user_input)}\n")
            except KeyboardInterrupt:
                print("\nJarvis: Interrupted. Goodbye!")
                self._sync_obsidian()
                time.sleep(2)
                break
            except Exception as e:
                print(f"❌ Error: {str(e)}\n")


if __name__ == "__main__":
    try:
        agent = JarvisAgent()
    except Exception as e:
        print(f"❌ {e}")
        sys.exit(1)
    agent.run_interactive()
