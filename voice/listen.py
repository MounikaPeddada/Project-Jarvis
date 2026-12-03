"""
listen.py - offline speech-to-text using faster-whisper.

Normal use:
    listen()                         # records until silence, as before
Push-to-talk use:
    listen(stop_event=event)          # records while the caller holds the key;
                                     # setting the event stops recording.
Install: python -m pip install faster-whisper sounddevice numpy
"""
import logging
import os
import queue
import threading

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

log = logging.getLogger(__name__)

try:
    import msvcrt
except ImportError:
    msvcrt = None


def _enter_pressed() -> bool:
    """True if Enter was pressed since the last check."""
    if msvcrt is None:
        return False
    pressed = False
    while msvcrt.kbhit():
        if msvcrt.getwch() in ("\r", "\n"):
            pressed = True
    return pressed


MODEL_SIZE = "small.en"
DEVICE, COMPUTE = "cpu", "int8"
SAMPLE_RATE = 16_000
THRESHOLD = 0.003
THRESHOLD_MAX = 0.015
NOISE_FACTOR = 2.0
CALIB_S = 1.0
SILENCE_S = 1.0
START_TIMEOUT_S = 6.0
MAX_S = 15.0
MIC = os.getenv("JARVIS_MIC", "")

MIC_HELP = (
    "I couldn't open the microphone. Check: (1) Windows Settings > Privacy & "
    "security > Microphone: turn on 'Microphone access' and 'Let desktop apps "
    "access your microphone'; (2) close other apps that use the mic "
    "(Zoom, Teams, Discord, a browser tab); (3) run `python -m sounddevice`, "
    "then set JARVIS_MIC to your mic's number or name."
)

VOCAB = (
    "Jarvis, ma'am, YouTube, LeetCode, HackerRank, GitHub, DeepSeek, ChatGPT, "
    "Gemini, Claude, Firefox, Chrome, Downloads, Desktop, Documents, sandbox, "
    "zip, unzip, paystub, resume."
)

_model = None


def _load() -> WhisperModel:
    global _model
    if _model is None:
        _model = WhisperModel(MODEL_SIZE, device=DEVICE, compute_type=COMPUTE)
    return _model


def _device():
    return (int(MIC) if MIC.isdigit() else MIC) if MIC else None


def _record_at(rate: int, stop_event: threading.Event | None = None) -> np.ndarray:
    """
    Record float32 mono audio.

    Without stop_event, recording ends on silence / timeout as before.
    With stop_event, a caller can stop recording by setting the event
    (for example, when Right Shift is released).
    """
    blocks: "queue.Queue" = queue.Queue()

    def callback(indata, frames, t, status):
        blocks.put(indata[:, 0].copy())

    chunks, started, quiet, elapsed = [], False, 0.0, 0.0
    calib, threshold, calib_blocks = [], THRESHOLD, int(CALIB_S / 0.05)

    with sd.InputStream(
        samplerate=rate,
        channels=1,
        dtype="float32",
        blocksize=int(rate * 0.05),
        device=_device(),
        callback=callback,
    ):
        while True:
            if stop_event is not None and stop_event.is_set():
                break

            try:
                block = blocks.get(timeout=0.1 if stop_event is not None else 1.0)
            except queue.Empty:
                if stop_event is not None and stop_event.is_set():
                    break
                raise RuntimeError("No audio from the microphone. " + MIC_HELP)

            chunks.append(block)
            elapsed += len(block) / rate
            level = float(np.sqrt(np.mean(block ** 2)))

            if len(calib) < calib_blocks:
                calib.append(level)
                if len(calib) == calib_blocks:
                    noise = float(np.percentile(calib, 25))
                    threshold = min(max(THRESHOLD, noise * NOISE_FACTOR), THRESHOLD_MAX)
                    log.info("Mic background level %.4f, speech trigger %.4f", noise, threshold)

            # In push-to-talk mode the key release is the stop signal.
            if stop_event is not None:
                if stop_event.is_set():
                    break
            else:
                if _enter_pressed():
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

    if not chunks:
        return np.zeros(0, dtype="float32")
    return np.concatenate(chunks)


def _to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    """Convert microphone-native audio to 16 kHz for Whisper."""
    if rate == SAMPLE_RATE or audio.size == 0:
        return audio
    k = max(1, rate // SAMPLE_RATE)
    if k > 1:
        audio = np.convolve(audio, np.ones(k) / k, mode="same")
    n = int(len(audio) * SAMPLE_RATE / rate)
    return np.interp(
        np.linspace(0, len(audio) - 1, n),
        np.arange(len(audio)),
        audio,
    ).astype("float32")


def record(stop_event: threading.Event | None = None) -> np.ndarray:
    """Record audio; optionally stop when stop_event is set."""
    try:
        return _record_at(SAMPLE_RATE, stop_event)
    except sd.PortAudioError as first:
        log.warning("Opening the mic at 16 kHz failed (%s); trying its native rate", first)
        try:
            native = int(sd.query_devices(_device(), "input")["default_samplerate"])
            if native != SAMPLE_RATE:
                return _to_16k(_record_at(native, stop_event), native)
        except sd.PortAudioError as second:
            log.warning("Native rate failed too (%s)", second)
        raise RuntimeError(MIC_HELP) from first


def transcribe(audio: np.ndarray) -> str:
    if audio.size < SAMPLE_RATE * 0.3:
        return ""
    segments, _ = _load().transcribe(
        audio,
        language="en",
        beam_size=5,
        vad_filter=True,
        initial_prompt=VOCAB,
        condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments).strip()


def listen(stop_event: threading.Event | None = None) -> str:
    """
    Return one spoken command.

    Default: stop after silence, preserving existing behavior.
    With stop_event: stop recording when the caller sets the event.
    """
    if stop_event is None:
        print("🎤 Listening... (it stops when you pause, or press Enter again)", flush=True)
    else:
        print("🎤 Recording... (release Right Shift to send)", flush=True)
    return transcribe(record(stop_event))
