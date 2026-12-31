import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice.speech_text import to_speech
ok = True
def check(name, got, want):
    global ok; good = got == want; ok &= good
    print(("  ok    " if good else f"  FAIL  (got {got!r})  ") + name)
check("a short plain answer is read out", to_speech("[gemini] Hi there! How can I help you today?"), "Hi there! How can I help you today?")
long = "[gemini] " + "Recursion is when a function calls itself to solve smaller versions of a problem. " * 4
check("a long answer is NOT read blankly: it is on the screen", to_speech(long), "I'm displaying Gemini's answer on your screen, ma'am.")
check("an answer with code is on the screen", to_speech("[deepseek] Use this:\n```python\nprint(1)\n```"), "I'm displaying DeepSeek's answer on your screen, ma'am.")
check("a list is on the screen", to_speech("[claude] Steps:\n1. one\n2. two\n3. three\n4. four"), "I'm displaying Claude's answer on your screen, ma'am.")
check("two AIs", to_speech("[gemini] A long answer " * 20 + "\n\n[deepseek] Another long answer " * 20), "I'm displaying the answers from Gemini and DeepSeek on your screen, ma'am.")
check("the saved-file note is never read", to_speech("[chatgpt] Short answer.\n(Also saved to answers/x.txt.)"), "Short answer.")
check("errors are untouched", to_speech("❌ The web AI didn't answer."), "The web AI didn't answer.")
check("a normal reply is untouched", to_speech("Opening YouTube, ma'am."), "Opening YouTube, ma'am.")
print("ALL OK" if ok else "SOME FAILED")
