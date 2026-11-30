import io
import logging
import queue
import re
import threading
import wave
from pathlib import Path

import winsound                          # shortcut: Windows-only playback; swap for sounddevice on the Raspberry Pi
from huggingface_hub import hf_hub_download
from piper import PiperVoice

log = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).parent / "models"      # put the custom Jarvis .onnx and .onnx.json files here
FALLBACK_VOICE = "en_GB-alan-medium"               # official Piper voice, used if the custom one is missing or broken
_SENT = re.compile(r"(?<=[.!?])\s+")
_voice = None


def _custom_files():
    """(model, config) for a Jarvis voice in voice/models, or None. Accepts jarvis-medium.onnx or en_GB-jarvis-medium.onnx."""
    for pattern in ("*jarvis*medium*.onnx", "*jarvis*.onnx"):
        for model in sorted(MODELS_DIR.glob(pattern)):
            config = Path(str(model) + ".json")
            if config.is_file():
                return model, config
    return None


def _load_custom():
    files = _custom_files()
    if files is None:
        return None
    model, config = files
    if model.stat().st_size < 1_000_000:             # a real voice is ~60 MB; a tiny file is a Git LFS pointer or a web page
        log.warning("%s is only %d bytes, so it isn't the real model. Download it again from the Hugging Face "
                    "'Files' tab (the download arrow, not 'Copy'). Using the fallback voice.", model.name, model.stat().st_size)
        return None
    try:
        return PiperVoice.load(str(model), str(config))
    except Exception as e:
        log.warning("Couldn't load %s (%s). Using the fallback voice.", model.name, e)
        return None


def _load_fallback():
    region, name, quality = FALLBACK_VOICE.split("-")
    base = f"en/{region}/{name}/{quality}/{FALLBACK_VOICE}"
    model = hf_hub_download("rhasspy/piper-voices", base + ".onnx")
    config = hf_hub_download("rhasspy/piper-voices", base + ".onnx.json")
    return PiperVoice.load(model, config)


def _load():
    global _voice
    if _voice is None:
        _voice = _load_custom() or _load_fallback()
    return _voice


def _synth(voice, text: str) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(voice.config.sample_rate)
        (getattr(voice, "synthesize_wav", None) or voice.synthesize)(text, wf)
    return buf.getvalue()


def _split(text: str) -> list:
    """Sentences, with very short ones merged so playback isn't choppy."""
    parts, buf = [], ""
    for s in _SENT.split(text.strip()):
        buf = f"{buf} {s}".strip()
        if len(buf) >= 25:
            parts.append(buf)
            buf = ""
    if buf:
        parts.append(buf)
    return parts


def speak(text: str) -> None:
    parts = _split(text or "")
    if not parts:
        return
    voice = _load()
    audio: "queue.Queue" = queue.Queue()     # shortcut: unbounded, fine because replies are short

    def producer() -> None:                  # synthesizes sentence N+1 while sentence N is playing
        try:
            for p in parts:
                audio.put(_synth(voice, p))
        except Exception as e:
            audio.put(e)
        finally:
            audio.put(None)

    threading.Thread(target=producer, daemon=True).start()
    while (item := audio.get()) is not None:
        if isinstance(item, Exception):
            raise item
        winsound.PlaySound(item, winsound.SND_MEMORY)    # blocks until this sentence is spoken