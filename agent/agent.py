import os
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
import sys
import json
import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Dict, Any, List, Tuple

# ✅ THIS MUST BE HERE BEFORE ANY LOCAL IMPORTS
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

from dotenv import load_dotenv


from tools.tool_registry import TOOLS_LIST, TOOL_FUNCTIONS
from tools.fs import FILE_TOOL_NAMES, focus
from tools.fs.confirm import confirm_manager
from tools.fs.finder import get_index
# Load optional helpers independently so one missing module doesn't disable the other.
memory_tools = None
web_open = None
metrics = None

try:
    from tools import memory_tools  # learned shortcuts and corrections
except ImportError as e:
    logger.warning("Correction-learning memory unavailable: %s", e)

try:
    from brain import web_open  # opens websites in the normal browser
except ImportError as e:
    logger.warning("Website-opening helper unavailable: %s", e)
from memory.database import log_interaction, init_database
from memory.obsidian_sync import ObsidianSync
from brain.brain import call_llm, check_server, warm_up
from brain.prompts import (CHAT_SHOTS, CHAT_SYSTEM, FILE_EXAMPLES, FILE_RULES, build_system_prompt,
                           choose_mode, describe_tools, EXPLICIT_FILE_WORDS)
from brain.conversation import ChatMemory, resolve_reference, social_reply
from brain.router import route
from brain import multistep

try:
    from tools import metrics  # latency numbers: logs/latency.jsonl ("what's your latency")
except ImportError as e:
    logger.warning("Latency metrics unavailable: %s", e)
from voice.speak import speak, _load as load_voice
from voice.speech_text import to_speech
from voice.listen import listen

load_dotenv()

_PRE = r"(?:(?:hey|hi|ok|okay|jarvis|please|can you|could you|would you)\b[,\s]*)*"
MODE_RE = re.compile(
    rf"^{_PRE}(?:(?:switch|go|change)\s+(?:over\s+)?to\s+(?P<a>text|voice)(?:\s+mode)?|(?P<b>text|voice)\s+mode)"
    r"(?:[,\s]+(?:jarvis|please|ma'am))*\s*[.!?]*\s*$", re.I)

_OPEN_RE = re.compile(rf"^{_PRE}(?:open|go to|visit|browse to)\s+(?P<t>.+)$", re.I)
# "no, open the leetcode website" while a question is pending: cancel the question and run the new command
_NO_THEN = re.compile(
    r"^(?:no|nope|nah)\b[\s,.]+(?P<rest>(?:please\s+)?(?:jarvis[\s,]+)?(?:(?:can|could|would)\s+(?:you|u)\s+)?"
    r"(?:open|find|locate|play|search|go\s+to|launch|visit|show|list|look\s+up|google|ask|think|take|what|where|who|how|tell|switch)\b.*)$",
    re.I)
_SITE_WORD = re.compile(r"\b(?:website|web site|site|webpage|web page|url|link)\b", re.I)

MAX_INPUT_LENGTH = 1000
API_TIMEOUT = 30.0

# Tools whose result is already a friendly sentence: skip the 2nd LLM call
DIRECT_TOOLS = {
    "get_time", "get_date", "echo", "remember", "recall",
    "add_task", "list_tasks", "complete_task", "get_history",
    "open_file", "open_match","open_path",  # ✅ ADD THESE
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
        try:
            from voice.listen import _load as load_stt
            load_stt()
            load_voice()
        except Exception as e:
            logger.warning("Speech model not ready: %s", e)
        self.voice_on = True
        self.parser = ToolCallParser()
        self.batcher = ToolBatcher()
        base_tools = [t for t in TOOLS_LIST if t["name"] not in FILE_TOOL_NAMES]
        file_tools = [t for t in TOOLS_LIST if t["name"] in FILE_TOOL_NAMES]
        self.base_prompt = build_system_prompt(describe_tools(base_tools))
        self.file_prompt = build_system_prompt(describe_tools(file_tools), FILE_EXAMPLES, FILE_RULES)
        self.memory = ChatMemory()
        self._queue: List[str] = []                       # steps waiting for the answer to a question
        self._ms_ctx = multistep.Context()                # what the earlier steps of one sentence were about
        self.last_parts = None                            # the reply of each step of the last command (for speaking)
        self._path = "other"                              # which part handled the last command (for the latency report)
        logger.info("🦾 Jarvis Agent initialized")

    def _sanitize_input(self, user_input: str) -> Tuple[bool, str]:
        if not user_input:
            return False, "Input is empty"
        if len(user_input) > MAX_INPUT_LENGTH:
            return False, "Input too long"
        return True, user_input.strip()

    # ------------------------------------------------------------------ main entry
    def process_command(self, user_input: str) -> str:
        """Run one typed or spoken message, and time it (tools/metrics.py keeps only the number, never the words)."""
        start = time.perf_counter()
        self._path, self.last_parts = "other", None
        try:
            return self._process_command(user_input)
        finally:
            if metrics:
                metrics.record("command", (time.perf_counter() - start) * 1000, path=self._path)

    def _process_command(self, user_input: str) -> str:
        is_valid, sanitized = self._sanitize_input(user_input)
        if not is_valid:
            return f"Invalid input: {sanitized}"
        if m := MODE_RE.match(sanitized):
            self.voice_on = (m["a"] or m["b"]).lower() == "voice"
            return ("Voice mode on, ma'am." if self.voice_on
                    else "Switching to text mode, ma'am. Say or type 'switch to voice' when you want me back.")
            
        logger.info(f"Processing command: {sanitized[:100]}...")

        if metrics and (stats := metrics.handle(sanitized)):          # "what's your latency" / "what's your retrieval accuracy"
            self._path = "metrics"
            return stats

        # A pending "Is this the one?" question would swallow these two "no" sentences, so handle them first:
        #   "no, I meant leetcode.com"    -> cancel the question; the correction below teaches the shortcut and opens the site
        #   "no, open the leetcode site"  -> cancel the question and run the new command instead
        if confirm_manager.has_pending():
            if memory_tools and memory_tools.is_correction(sanitized):
                confirm_manager.clear()
            elif m := _NO_THEN.match(sanitized):
                confirm_manager.clear()
                sanitized = m["rest"]

        # Several commands in one sentence: "open youtube, whats pending in my notion, play candy, tick 1st one".
        if not confirm_manager.has_pending():
            self._queue = []                                          # steps left over from a question nobody answered
            steps = multistep.split_commands(sanitized)
            if len(steps) > 1:
                return self._run_steps(sanitized, steps)

        # Learned shortcuts and corrections. Only ever fed what the USER typed; skipped while a
        # confirmation is still pending so a plain "yes"/"no" is never reinterpreted.
        turn = None
        if memory_tools and not confirm_manager.has_pending():
            turn = memory_tools.preprocess(sanitized)
            if turn.reply is not None:                      # "what have you learned", teaching, forgetting
                log_interaction(command=sanitized, tool_called="memory", result=turn.reply)
                return turn.reply

        focus.begin_command()
        try:
            reply = self._handle(turn.text if turn else sanitized)   # possibly rewritten by a shortcut
        finally:
            focus.end_command()
        self.memory.add(sanitized, reply)
        return turn.finish(reply) if turn else reply            # adds "Noted, ma'am..." when something was learned

    
    def _one_step(self, text: str) -> str:
        """One command out of a multi-step sentence: the same path a single command takes."""
        turn = memory_tools.preprocess(text) if memory_tools and not confirm_manager.has_pending() else None
        if turn is not None and turn.reply is not None:
            self._path = "memory"
            return turn.reply
        focus.begin_command()
        try:
            reply = self._handle(turn.text if turn else text)
        finally:
            focus.end_command()
        return turn.finish(reply) if turn else reply

    def spoken(self, response: str) -> str:
        """What to SAY for the last command: each step of a multi-step sentence is turned into speech on its own."""
        return " ".join(to_speech(p) for p in (self.last_parts or [response]))

    def _run_steps(self, original: str, steps: List[str]) -> str:
        if len(steps) > multistep.STEP_CAP:
            return f"That's more than {multistep.STEP_CAP} things at once, ma'am. Shall we take them in smaller groups?"
        self._ms_ctx = multistep.Context()
        replies, self._queue = multistep.run_steps(steps, self._one_step, confirm_manager.has_pending, self._ms_ctx)
        self._path = "multi"
        self.last_parts = replies
        text = multistep.join_replies(replies)
        self.memory.add(original, text)
        return text

    def _open_website(self, text: str):
        """'open github.com' -> opens it in the normal browser. None if this isn't about a website."""
        if not web_open or not (m := _OPEN_RE.match(text)):
            return None
        target = m["t"].strip().rstrip("?!. ")
        wants_site = bool(_SITE_WORD.search(target))
        if web_open.looks_like_site(target) or wants_site:
            return web_open.open_target(target, allow_search=wants_site)
        return None                                          # "open notepad", "open report.pdf": not for us

    def _handle(self, text: str) -> str:

        # 1. Pending confirmation
        if confirm_manager.has_pending():
            outcome = confirm_manager.handle(text)
            if outcome is None:
                self._queue = []                                          # the question was dropped, so the steps waiting on it are too
            if outcome is not None:
                log_interaction(
                    command=text,
                    tool_called="confirm",
                    result=outcome
                )
                self._path = "confirm"
                if self._queue and not confirm_manager.has_pending():     # the rest of a multi-step sentence
                    steps, self._queue = self._queue, []
                    more, self._queue = multistep.run_steps(steps, self._one_step, confirm_manager.has_pending, self._ms_ctx)
                    self.last_parts = [outcome] + more
                    self._path = "multi"
                    outcome = multistep.join_replies([outcome] + more)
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
            self._path = "reference"
            return referenced

        # 2b. Open a website ("open github.com", "go to https://..."): handled BEFORE the file router,
        #     which would otherwise go hunting for a file called "github.com".
        opened = self._open_website(text)
        if opened is not None:
            log_interaction(command=text, tool_called="open_website", result=opened)
            self._path = "open_website"
            return opened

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
            self._path = "router"
            return local_result

        # 4. Small talk
        chat = social_reply(text)
        if chat:
            log_interaction(
                command=text,
                tool_called="social",
                result=chat
            )
            self._path = "social"
            return chat

        # 5. Normal model handling
        try:
            mode = choose_mode(text)
            self._path = "chat" if mode == "chat" else "tools"

            if mode == "chat":
                return self._chat(text)

            return self._use_tools(text, mode)

        except Exception as e:
            log_interaction(command=text, error=str(e))
            return f"Error processing command: {str(e)}"


    # ------------------------------------------------------------------ chat mode
    def _chat(self, text: str) -> str:
        if multistep.looks_like_action(text):            # a command no rule understood: a small model would pretend it did it
            self._path = "unclear"
            return ("I didn't catch how to do that, ma'am. Try 'open ...', 'play ... on youtube', "
                    "'ask gemini ...' or 'find ...'.")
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
                if self.voice_on:
                    typed = input("You (press Enter to speak): ").strip()
                    user_input = typed or listen()
                    if user_input and not typed:
                        print(f"You said: {user_input}")
                else:
                    user_input = input("You: ").strip()

                if not user_input:
                    continue
                    
                if is_exit(user_input):
                    self._sync_obsidian()
                    print("Jarvis: Goodbye, ma'am!")
                    
                    # ✅ Speak the goodbye if voice is on
                    if self.voice_on:
                        try:
                            speak(to_speech("Goodbye, ma'am!"))
                        except Exception as e:
                            logger.warning(f"Speech failed: {e}")
                            
                    time.sleep(2)
                    break
                
                # ✅ Track if voice is on before the command (so it speaks "Switching to text mode")
                was_voice = self.voice_on 
                
                response = self.process_command(user_input)
                print(f"Jarvis: {response}\n")
                
                # ✅ Speak the response
                if was_voice or self.voice_on:
                    try:
                        speak(self.spoken(response))
                    except Exception as e:
                        logger.warning(f"Speech failed: {e}")
                        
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