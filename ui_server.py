import os
import sys
import shutil
import tempfile
import subprocess
import logging
from collections import deque
from datetime import datetime
from pathlib import Path

import psutil
import uvicorn
from fastapi import FastAPI, File, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent.agent import JarvisAgent
from voice.speak import speak
from voice.speech_text import to_speech

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("jarvis-ui")

ROOT = Path(__file__).resolve().parent
INDEX_FILE = ROOT / "ui" / "index.html"
agent = JarvisAgent()
app = FastAPI(title="Jarvis HUD")
activity_log = deque(maxlen=100)
chat_log = deque(maxlen=200)

class ChatRequest(BaseModel):
    message: str

def add_activity(task: str, status: str = "completed"):
    activity_log.append({
        "time": datetime.now().strftime("%H:%M:%S"),
        "task": task[:180],
        "status": status
    })

def gpu_stats():
    """Read NVIDIA telemetry through nvidia-smi; return None when unavailable."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=True
        )
        parts = [p.strip() for p in result.stdout.strip().split(",")]
        if len(parts) < 5:
            raise ValueError("Unexpected nvidia-smi output")
        used, total = float(parts[3]), float(parts[4])
        return {
            "gpu_name": parts[0],
            "gpu_temp_c": float(parts[1]),
            "gpu_util_percent": float(parts[2]),
            "vram_used_mb": used,
            "vram_total_mb": total,
            "vram_percent": round((used / total) * 100, 1) if total else 0
        }, None
    except Exception as exc:
        return {
            "gpu_name": None, "gpu_temp_c": None, "gpu_util_percent": None,
            "vram_used_mb": None, "vram_total_mb": None, "vram_percent": None
        }, str(exc)

def cpu_temperature():
    # Windows commonly does not expose CPU temperature through psutil.
    try:
        temps = psutil.sensors_temperatures()
        for entries in temps.values():
            for entry in entries:
                if entry.current is not None:
                    return round(float(entry.current), 1)
    except Exception:
        pass
    return None

@app.get("/", response_class=HTMLResponse)
def read_root():
    return INDEX_FILE.read_text(encoding="utf-8")

@app.get("/stats")
def get_stats():
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\\\")
    net = psutil.net_io_counters()
    gpu, gpu_error = gpu_stats()
    return {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_used_gb": round(vm.used / (1024 ** 3), 2),
        "ram_total_gb": round(vm.total / (1024 ** 3), 2),
        "ram_percent": vm.percent,
        "cpu_temp_c": cpu_temperature(),
        "disk_percent": disk.percent,
        "net_sent_bytes": net.bytes_sent,
        "net_recv_bytes": net.bytes_recv,
        **gpu,
        "gpu_error": gpu_error
    }

@app.get("/activity")
def get_activity():
    return {"items": list(activity_log)}

@app.post("/chat")
def chat_endpoint(req: ChatRequest):
    message = req.message.strip()
    if not message:
        return {"reply": "Please enter a command."}
    if message.lower() in {"exit", "quit", "bye", "goodbye"}:
        reply = "Goodbye, ma'am. I'll be here when you need me."
    else:
        try:
            reply = agent.process_command(message)
            add_activity(message, "completed")
        except Exception:
            log.exception("Command processing failed")
            reply = "I encountered an error while processing that command, ma'am."
            add_activity(message, "failed")
    chat_log.append({"user": message, "reply": reply, "time": datetime.now().strftime("%H:%M:%S")})
    if getattr(agent, "voice_on", False):
        try:
            speak(to_speech(reply))
        except Exception:
            log.exception("Speech output failed")
    return {"reply": reply, "activity": activity_log[-1] if activity_log else None}

@app.post("/voice")
async def voice_endpoint(file: UploadFile = File(...)):
    suffix = Path(file.filename or "audio.webm").suffix or ".webm"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            shutil.copyfileobj(file.file, tmp)
            temp_path = tmp.name
        from voice.listen import _load
        segments, _ = _load().transcribe(temp_path, language="en", beam_size=5, vad_filter=True)
        text = " ".join(s.text.strip() for s in segments).strip()
        if not text:
            return {"user_text": "", "reply": "I didn't catch that, ma'am."}
        reply = agent.process_command(text)
        add_activity(text, "completed")
        chat_log.append({"user": text, "reply": reply, "time": datetime.now().strftime("%H:%M:%S")})
        if getattr(agent, "voice_on", False):
            try:
                speak(to_speech(reply))
            except Exception:
                log.exception("Speech output failed")
        return {"user_text": text, "reply": reply}
    except Exception as exc:
        log.exception("Voice endpoint failed")
        add_activity("Voice command", "failed")
        return {"user_text": "", "reply": f"Audio error: {exc}"}
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

if __name__ == "__main__":
    print("Starting Jarvis HUD at http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000)
