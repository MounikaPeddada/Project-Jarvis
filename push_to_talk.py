"""
Jarvis push-to-talk for Windows.

Hold Right Shift while speaking. Release it to stop recording,
transcribe the audio, and send the command to Jarvis.
"""
import logging
import threading
import time

import keyboard

from agent.agent import JarvisAgent
from voice.listen import listen
from voice.speak import speak
from voice.speech_text import to_speech

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

agent = JarvisAgent()

print("🦾 Jarvis is online.")
print("👉 HOLD Right Shift to speak. RELEASE it to send your command.")
print("👉 Press Ctrl+C in this terminal to stop Jarvis.")

while True:
    try:
        print("\n⌨️ Waiting for Right Shift...", flush=True)
        keyboard.wait("right shift")

        print("🔴 Right Shift detected! Starting microphone...", flush=True)

        stop_event = threading.Event()
        result = {"text": "", "error": None}

        def capture():
            try:
                result["text"] = listen(stop_event=stop_event)
            except Exception as exc:
                result["error"] = exc

        worker = threading.Thread(target=capture, daemon=True)
        worker.start()

# Give the microphone a moment to start recording.
        time.sleep(0.3)

        # Keep recording for as long as Right Shift remains physically held.
        while keyboard.is_pressed("right shift"):
          time.sleep(0.01)

        print("⏹️ Right Shift released. Processing audio...", flush=True)

        # Key released: ask listen.py to close the audio stream.
        stop_event.set()
        worker.join()

        if result["error"] is not None:
            logger.error("Microphone error: %s", result["error"])
            continue

        user_input = result["text"].strip()
        if not user_input:
            print("❌ Didn't catch that. Hold Right Shift and try again.")
            continue

        print(f"\n👤 You: {user_input}")
        reply = agent.process_command(user_input)
        print(f"🤖 Jarvis: {reply}\n")

        if agent.voice_on:
            try:
                speak(to_speech(reply))
            except Exception:
                logger.exception("Speech output failed")

    except KeyboardInterrupt:
        print("\nJarvis push-to-talk stopped.")
        break
    except Exception:
        logger.exception("Push-to-talk error")
