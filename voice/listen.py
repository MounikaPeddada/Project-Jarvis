"""
listen.py - speech to text, free and offline (faster-whisper). Press Enter, speak, it stops when you go quiet.
Install:  python -m pip install faster-whisper sounddevice numpy
"""
import logging
import os
import queue

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

log = logging.getLogger(__name__)

try:
    import msvcrt                    # Windows: lets us notice a second Enter press while recording
except ImportError:
    msvcrt = None


def _enter_pressed() -> bool:
    """True if Enter was pressed since the last check (so you can stop the recording by hand)."""
    if msvcrt is None:
        return False
    pressed = False
    while msvcrt.kbhit():
        if msvcrt.getwch() in ("\r", "\n"):
            pressed = True
    return pressed

MODEL_SIZE = "small.en"          # more accurate but slower: "medium.en". Faster but less accurate: "base.en"
DEVICE, COMPUTE = "cpu", "int8"  # CPU keeps the GPU's 4 GB free for the Ollama model
SAMPLE_RATE = 16_000
THRESHOLD = 0.003                # ✅ Lowered from 0.01 (much more sensitive)
THRESHOLD_MAX = 0.015            # ✅ Lowered from 0.04
NOISE_FACTOR = 2.0               # ✅ Lowered from 3.0               # speech must be this many times louder than the background noise
CALIB_S = 1.0                    # the first second of each recording measures the background noise
SILENCE_S = 1.0                  # this much quiet after you speak ends the recording
START_TIMEOUT_S = 6.0            # give up if you say nothing
MAX_S = 15.0
MIC = os.getenv("JARVIS_MIC", "")  # which microphone: a number or part of its name from `python -m sounddevice` (blank = Windows default)

MIC_HELP = ("I couldn't open the microphone. Check: (1) Windows Settings > Privacy & security > Microphone: turn on "
            "'Microphone access' and 'Let desktop apps access your microphone'; (2) close other apps that use the mic "
            "(Zoom, Teams, Discord, a browser tab); (3) run `python -m sounddevice`, then set JARVIS_MIC to your mic's "
            "number or name.")

# Words Whisper often gets wrong. Listing them here makes it much more likely to hear them correctly.
VOCAB = ("Jarvis, ma'am, YouTube, LeetCode, HackerRank, GitHub, DeepSeek, ChatGPT, Gemini, Claude, Firefox, Chrome, "
         "Downloads, Desktop, Documents, sandbox, zip, unzip, paystub, resume.")

_model = None


def _load() -> WhisperModel:
    global _model
    if _model is None:                      # first run downloads the model once (a few hundred MB)
        _model = WhisperModel(MODEL_SIZE, device=DEVICE, compute_type=COMPUTE)
    return _model


def _device():
    return (int(MIC) if MIC.isdigit() else MIC) if MIC else None


def _record_at(rate: int) -> np.ndarray:
    """Record at `rate` until you stop talking. Float32 mono audio, or an empty array if nothing was said."""
    blocks: "queue.Queue" = queue.Queue()

    def callback(indata, frames, t, status):
        blocks.put(indata[:, 0].copy())

    chunks, started, quiet, elapsed = [], False, 0.0, 0.0     # time is counted in audio seconds
    calib, threshold, calib_blocks = [], THRESHOLD, int(CALIB_S / 0.05)
    with sd.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=int(rate * 0.05),
                        device=_device(), callback=callback):
        while True:
            try:
                block = blocks.get(timeout=1.0)
            except queue.Empty:
                raise RuntimeError("No audio from the microphone. " + MIC_HELP)
            chunks.append(block)
            elapsed += len(block) / rate
            level = float(np.sqrt(np.mean(block ** 2)))
            if len(calib) < calib_blocks:                  # learn the room's background noise from the first second
                calib.append(level)
                if len(calib) == calib_blocks:
                    noise = float(np.percentile(calib, 25))
                    threshold = min(max(THRESHOLD, noise * NOISE_FACTOR), THRESHOLD_MAX)
                    log.info("Mic background level %.4f, speech trigger %.4f", noise, threshold)
            if _enter_pressed():                           # a second Enter always ends the recording
                break
            if level > threshold:
                started, quiet = True, 0.0
            elif started:
                quiet += len(block) / rate
            if started and quiet >= SILENCE_S:
                break
            if not started and elapsed > START_TIMEOUT_S:
                return np.zeros(0, dtype="float32")
            if elapsed > MAX_S:
                break
    return np.concatenate(chunks)


def _to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    """Whisper needs 16 kHz. shortcut: smooth, then linear interpolation (plenty for speech recognition)."""
    if rate == SAMPLE_RATE or audio.size == 0:
        return audio
    k = max(1, rate // SAMPLE_RATE)
    if k > 1:
        audio = np.convolve(audio, np.ones(k) / k, mode="same")
    n = int(len(audio) * SAMPLE_RATE / rate)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype("float32")


def record() -> np.ndarray:
    """Some Windows microphones refuse 16 kHz (error 'MME error 1'), so retry at the mic's own rate and convert."""
    try:
        return _record_at(SAMPLE_RATE)
    except sd.PortAudioError as first:
        log.warning("Opening the mic at 16 kHz failed (%s); trying its native rate", first)
        try:
            native = int(sd.query_devices(_device(), "input")["default_samplerate"])
            if native != SAMPLE_RATE:
                return _to_16k(_record_at(native), native)
        except sd.PortAudioError as second:
            log.warning("Native rate failed too (%s)", second)
        raise RuntimeError(MIC_HELP) from first


def transcribe(audio: np.ndarray) -> str:
    if audio.size < SAMPLE_RATE * 0.3:          # under 0.3 s: just a click
        return ""
    segments, _ = _load().transcribe(
        audio, language="en", beam_size=5, vad_filter=True,        # vad_filter removes silence, so no "Thank you." ghosts
        initial_prompt=VOCAB, condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments).strip()


def listen() -> str:
    """One spoken command as text ('' if nothing was heard)."""
    print("🎤 Listening... (it stops when you pause, or press Enter again)", flush=True)
    return transcribe(record())