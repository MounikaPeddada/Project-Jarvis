# JARVIS: a voice assistant that runs on your own PC

Jarvis is a personal assistant you can talk to or type to. It runs on your own laptop: it listens (offline speech recognition), thinks (a small local language model through Ollama) and answers out loud (offline text-to-speech). For hard questions it can borrow the big web AIs (Gemini, DeepSeek, ChatGPT, Claude) that you are already logged in to.

It is built for a normal laptop. It was developed on a machine with a 4 GB graphics card, so it works with small models.

> **Status:** works on Windows 10/11. macOS and Linux are not supported yet (audio playback, push-to-talk and some file opening use Windows features).

---

## 1. What Jarvis can do

### Everyday things
- Tell you the time and date.
- Remember facts ("remember my exam is on Friday") and keep a to-do list of its own.
- Chat. It answers general questions in the style of a polite British butler.
- Switch between **voice** and **text** mode.

### Files and folders (safely)
- **Find** a file by a rough name ("find my resume"). It searches an index of your drives, ranks results by how well they match and how recent they are, then asks "Is this the one, ma'am?"
- **Open** documents, images, audio, video and archives. It refuses programs and scripts (`.exe`, `.bat`, `.ps1` and similar).
- **List, read, create, append to, rename, move and delete** files and folders.
- **Zip, unzip and look inside** archives.
- **Tidy up** a folder by file type or date, with a preview first.
- **Undo** the last file action. Deleted files go to a trash folder first.

### Websites and videos
- Open any website ("open github.com", "go to youtube"). Open it in a specific browser ("open github on firefox").
- Play the first YouTube result for a song or video, or just show the search results.
- Search the web and answer from the pages it reads, with sources listed.

### Other AIs (Gemini, DeepSeek, ChatGPT, Claude)
- Ask a specific one, ask two at once, or let Jarvis pick the first one that works. If one is down, it tries the next.
- Ask a follow-up in the same chat.
- Have one summarise, review or explain a file.
- **Screen help:** with your permission, Jarvis takes a screenshot and asks a vision-capable AI what is wrong on screen (for example a bug in your code).

### Notion (optional)
- Read your pending to-dos, tick one off, add a new one, or create a page.

### Doing several things in one sentence
- "Open YouTube, play lofi and tell me the time" runs as three steps, in order. If one step needs your yes or no, Jarvis asks, then carries on with the rest.

### Getting better with use
- It learns shortcuts from your corrections. After you say "open leetcode" and then "no, I meant leetcode.com", it remembers that "open leetcode" means leetcode.com. You can see and undo what it learned.
- It keeps a log of what happened and syncs memories, tasks and history to an Obsidian vault (optional).
- It records how fast it is, so you can ask "what's your latency".

### What it does not do
- It never runs programs or scripts you find on your PC.
- It does not read or send your private messages (WhatsApp, Instagram and so on).
- It does not train or fine-tune any model.

---

## 2. Install it on your PC

### What you need
| Thing | Why |
|---|---|
| Windows 10 or 11 | Jarvis uses Windows audio and file features |
| Python 3.11 | to run Jarvis |
| Git | to download the project |
| [Ollama](https://ollama.com) | runs the local language model |
| Google Chrome (or Edge) | only needed for the web AIs |
| A microphone and speakers | for voice |
| About 5 GB free disk | models and caches |

A graphics card helps but is not required. With 4 GB of video memory, use a small model such as `qwen2.5:3b`.

### Step by step

**1. Download the project and make a private Python environment**
```powershell
git clone https://github.com/MounikaPeddada/Project-Jarvis.git
cd Project-Jarvis
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

**2. Get the language model**
```powershell
ollama pull qwen2.5:3b
```
Leave Ollama running (it sits in the system tray).

**3. Create your settings file.** Copy `.env.example` to `.env` and edit it. Each setting goes on its own line, like `NAME=value`, with no spaces around `=` and no quotes.

| Setting | What it does | Default |
|---|---|---|
| `OLLAMA_MODEL` | which local model to use | set it to `qwen2.5:3b` |
| `OLLAMA_URL` | where Ollama runs | `http://localhost:11434` |
| `OLLAMA_NUM_CTX` | how much text the model sees at once (less = less video memory) | `3072` |
| `OLLAMA_KEEP_ALIVE` | how long the model stays loaded when idle | `30m` |
| `NOTION_TOKEN` | your Notion integration key (optional) | none |
| `NOTION_PARENT_ID` | the Notion page new pages go inside (optional) | none |
| `JARVIS_WEB_BROWSER` | `chrome`, `msedge` or `firefox` for the web AIs | `chrome` |
| `JARVIS_CLAUDE_DAILY_LIMIT` | how many Claude questions per day | `5` |
| `JARVIS_MIC` | microphone number or name, if the default is wrong | Windows default |

Never share or commit your `.env` file.

**4. First start.** Jarvis downloads the speech-recognition model (about 500 MB) and a text-to-speech voice the first time you use voice. This happens once, and needs internet.

**5. (Optional) A Jarvis-sounding voice.** Download `jarvis-medium.onnx` and `jarvis-medium.onnx.json` from [huggingface.co/jgkawell/jarvis](https://huggingface.co/jgkawell/jarvis) and put both in `voice/models/`. The `.onnx` file should be about 60 MB. If a file is tiny, the download is not the real model.

**6. (Optional) Log in to the web AIs once.** Jarvis uses its own browser profile.
```powershell
python brain/web_ai_tools.py --login gemini
```
A normal Chrome window opens. Log in, then **close the window**. Repeat for `deepseek`, `chatgpt` and `claude`. Check them:
```powershell
python brain/web_ai_tools.py --check
```
Your logins are saved in `browser_profile/`. Keep that folder out of Git and out of cloud-synced folders.

**7. (Optional) Notion.**
1. Create an integration at notion.so/my-integrations and give it Read, Update and Insert content.
2. Share your pages with it (page menu, then Connections).
3. Put `NOTION_TOKEN=...` in `.env`. For creating pages, also put `NOTION_PARENT_ID=` followed by the 32 characters at the end of the parent page's link.
4. Test: `python tools/notion_tools.py --check`

### Run it
| How | Command | Notes |
|---|---|---|
| Terminal | `python agent/agent.py` | type, or press Enter to speak |
| Push-to-talk | `python push_to_talk.py` | hold **Right Shift** while speaking, release to send |
| Web page | `python ui_server.py` | open http://127.0.0.1:8000 |

### Check that it works
```powershell
python tests/test_fs.py
python tests/test_finder.py
python tests/test_learning.py
```
Each test file prints how many checks passed.

---

## 3. How to tell Jarvis what to do

Say it naturally. Polite extras ("Jarvis, please", "can you", "thank you") are ignored. In the terminal, press Enter on an empty line to speak, press Enter again to stop early, or just type.

### Time, memory and tasks
| You say | What happens |
|---|---|
| "what time is it" / "what's today's date" | tells you |
| "remember my exam is on Friday" | saves it |
| "what do you remember about me" | lists saved facts |
| "add a task to buy a charger by tomorrow" | adds a task |
| "show my tasks" / "mark task 3 as done" | lists or completes tasks |

### Voice and text
| You say | What happens |
|---|---|
| "switch to text" / "switch to voice" | turns speaking on or off. In text mode the microphone stays off. |

### Files and folders
| You say | What happens |
|---|---|
| "find my resume" | finds a file and asks before opening it |
| "find the paystub file in downloads" | same, looking in your Downloads |
| "show me files like invoice" | lists matches, then say "open 2" |
| "open downloads/notes.txt" | opens that file |
| "list my downloads" | lists a folder |
| "read notes.txt" | shows a text file |
| "create notes.txt with the text buy milk" | makes a file |
| "rename notes.txt to todo.txt" / "move todo.txt to projects" | renames or moves |
| "delete todo.txt" | asks first, then moves it to the trash |
| "undo that" | undoes the last file action |
| "zip my demolearn folder" / "unzip the project zip" | makes or extracts an archive |
| "what's in the project zip" | looks inside without extracting |
| "organize my downloads by date" | shows a preview, then tidies after your yes |

After Jarvis finds something you can say **"open it"**, **"delete that"**, **"what's in it"**, or **"open the second one"**.

When Jarvis asks "Is this the one?", answer **yes** or **no**. "No" shows the next match. "No, open the leetcode website" cancels the question and does the new thing.

### Websites and YouTube
| You say | What happens |
|---|---|
| "open github.com" / "go to youtube" | opens the site in your normal browser |
| "open the zorblax website" | not recognised, so it searches for it and tells you |
| "open leetcode on firefox" | opens in that browser |
| "play wine pon you" / "play lofi on youtube" | plays the first YouTube result |
| "search youtube for lofi beats" | shows the results |
| "play it" | plays the last YouTube query again |

Tip: say "open the file X" for files and "go to X" for websites, so Jarvis never has to guess.

### Web search
| You say | What happens |
|---|---|
| "search the web for python decorators" / "google pixel 9 price" | searches, reads a few pages, answers with sources |
| "latest news about space" | news search |

### Other AIs
| You say | What happens |
|---|---|
| "ask gemini what a mutex is" | asks Gemini |
| "gemini, explain recursion" | same |
| "what does claude think about recursion" | asks Claude |
| "explain recursion using deepseek" | asks DeepSeek |
| "ask gemini and deepseek what a mutex is" | asks both |
| "ask another ai about locks" / "think harder about X" | uses the whole chain (Claude last) |
| "follow up: and what about semaphores" | continues the same chat |
| "summarise report.pdf using gemini" | file questions |
| "is there a bug on my screen" | countdown, screenshot, then asks a vision AI. **It asks your permission first.** |

Short answers are read aloud. Long answers are shown on screen and Jarvis says so.

### Notion
| You say | What happens |
|---|---|
| "what's pending on notion" | your unchecked to-dos |
| "tick rag system in notion" | asks, then ticks it |
| "add buy charger to my notion to-do list" | asks, then adds |
| "create a notion page named weekly plan" | asks, then creates it |

### Several things at once
Join commands with commas, "and", "then", or by making them separate sentences:

> "Open YouTube, play lofi and what time is it."

Jarvis does them in order. If one needs a yes or no, it pauses there and carries on afterwards. The limit is 6 steps per sentence.

### Teaching and checking Jarvis
| You say | What happens |
|---|---|
| "open leetcode", then "no, I meant leetcode.com" | learns "open leetcode" = leetcode.com |
| "when I say open lc, open leetcode.com" | teaches a shortcut directly |
| "what have you learned" | lists the shortcuts |
| "forget that" / "forget the rule for lc" | removes one |
| "what's your latency" / "what's your retrieval accuracy" | shows its measured speed and accuracy |

Shortcuts can only point to http(s) websites, never to files or commands.

---

## 4. How it works

### The pipeline
```
 you speak ──► speech to text (faster-whisper, offline)
 you type  ──┐                        │
             ▼                        ▼
                    ┌───────────────────────────┐
                    │          the agent        │
                    └───────────────────────────┘
   1. mode switch / metrics        ("switch to text", "what's your latency")
   2. several commands in one sentence?  split into steps (multi-step planner)
   3. a yes/no question waiting?          answer it, then continue the rest
   4. learned shortcuts                   ("open leetcode" -> leetcode.com)
   5. "it / that / the second one"        resolved from what was just shown
   6. rule-based router (no AI):          screen help, files, web AIs, web search,
                                          Notion, websites/YouTube, zip, time
   7. small talk                          (instant, in character)
   8. local language model                (only if nothing above matched)
             │
             ▼
   reply text ──► screen        ──► speech cleanup ──► text to speech (Piper) ──► speakers
```

### Why rules first, model last
A small model (3 billion parameters) is good at chat but unreliable at deciding what to do. So Jarvis uses plain rules for everything it can recognise. Those are instant, free and predictable. The model only handles open conversation, and a guard stops it from claiming to have done something it didn't.

### Safety by design
- **Confirmation:** anything that changes something (delete, overwrite, tick a Notion task, create a page, upload a screenshot) is asked first.
- **Sandbox and protected zones:** files are created in a sandbox folder. Your own folders (Desktop, Documents, Downloads and so on) can be changed only after confirmation. System folders, the project's own code, secrets and keys are off limits.
- **No programs:** Jarvis will not open or create `.exe`, `.bat`, `.ps1`, macro documents and similar.
- **Undo and trash:** deletions are reversible.
- **Untrusted web text:** text from web pages and AI answers is treated as data, never as instructions. It cannot teach Jarvis a shortcut or trigger an action.
- **Privacy:** speech recognition and speech synthesis run on your PC. The latency log stores only numbers, never what you said.

### What happens to an answer
1. A step returns text.
2. The text is printed in full.
3. A cleanup step turns it into something pleasant to hear: no file paths, links, code, emoji or long lists. Folder lists become "Downloads has 13 items...", and long AI answers become "I'm displaying Gemini's answer on your screen, ma'am."
4. Piper speaks it one sentence at a time, so the voice starts quickly.

### Project layout
```
agent/agent.py      the main loop and the order of steps above
brain/              language model client, routers (files, web, AIs, Notion, zip),
                    multi-step planner, web AI automation
tools/              file tools and safety rules, finder, Notion, metrics, tasks
voice/              listen.py (speech to text), speak.py (text to speech),
                    speech_text.py (makes replies speakable)
memory/             SQLite database and Obsidian sync
ui/, ui_server.py   the browser interface
push_to_talk.py     hold-a-key voice control
tests/              self-tests and the accuracy evaluation
```

### Things to know
- **Web AIs depend on their websites.** If ChatGPT, Gemini and the others change their pages, a selector may stop working. `python brain/web_ai_tools.py --check` shows which one broke, and the debug folder under `browser_profile/` has screenshots.
- **Speech accuracy** improves with a headset microphone. You can add words it mishears to the `VOCAB` list in `voice/listen.py`.
- **Speed:** a bigger Whisper model is more accurate but slower. Check `voice/listen.py` (`MODEL_SIZE`, `SILENCE_S`).
- **Troubleshooting:** "Ollama is not responding" means Ollama is not running. Start it from the Start menu, then check with `ollama list`.

### Keep your data out of Git
Do not commit `.env`, `browser_profile/` (your logins), `memory/*.db` (your memories and file index), `obsidian_vault/`, or `logs/`. Add them to `.gitignore`.

---

*License: add one before sharing (for example MIT).*
