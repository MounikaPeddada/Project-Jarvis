"""AI-command self-test (nothing is sent anywhere):   python tests/test_ai_commands.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from brain import ai_commands as ac

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond: passed += 1; print(f"  ok    {name}")
    else: failed += 1; print(f"  FAIL  {name}")


def want(text, provs, question):
    r = ac.parse(text)
    check(f"{text!r}", r is not None and r.providers == provs and r.question == question)
    if r is None or r.providers != provs or r.question != question:
        print(f"          got: {r}")


print("\nThings people say")
want("ask gemini what a mutex is", ["gemini"], "What a mutex is")
want("Jarvis, can you ask Gemini how to reverse a linked list?", ["gemini"], "How to reverse a linked list")
want("ask gemini to explain recursion", ["gemini"], "Explain recursion")
want("ask gemini about recursion", ["gemini"], "Tell me about recursion")
want("ask claude if recursion is slow", ["claude"], "Tell me whether recursion is slow")
want("use deepseek for two sum", ["deepseek"], "Help me with two sum")
want("so I said go to Gemini and say hi to it", ["gemini"], "Hi")
want("tell deepseek hello", ["deepseek"], "Hello")
want("tell gemini to explain locks", ["gemini"], "Explain locks")
want("gemini, what is a mutex", ["gemini"], "What is a mutex")
want("Gemini what is a mutex?", ["gemini"], "What is a mutex")
want("hey gemini: explain recursion", ["gemini"], "Explain recursion")
want("what does claude think about recursion", ["claude"], "What do you think about recursion?")
want("what would gemini say about rust", ["gemini"], "What would you say about rust?")
want("how would deepseek solve two sum", ["deepseek"], "How would you solve two sum?")
want("what does chatgpt recommend for studying dsa", ["chatgpt"], "What do you recommend for studying dsa?")
want("see what gemini says about rust", ["gemini"], "What do you think about rust?")
want("get chatgpt to review my plan", ["chatgpt"], "Review my plan")
want("check with claude about my study plan", ["claude"], "Tell me about my study plan")
want("explain recursion using gemini", ["gemini"], "Explain recursion")
want("what is a mutex, ask gemini", ["gemini"], "What is a mutex")
want("ask gemini and deepseek what a mutex is", ["gemini", "deepseek"], "What a mutex is")
want("ask another ai about locks", [], "Tell me about locks")
want("get a second opinion on locks", [], "What do you think about locks?")
want("think harder about the halting problem", [], "Tell me about the halting problem")
want("use your big brain to plan my week", [], "Plan my week")
print("\nSpeech recognition mishearings")
want("ask deep sea what is a mutex", ["deepseek"], "What is a mutex")
want("ask chat gpt to explain recursion", ["chatgpt"], "Explain recursion")
want("ask chat g p t what is a mutex", ["chatgpt"], "What is a mutex")
want("ask cloud what is a mutex", ["claude"], "What is a mutex")
want("Thank you, Jarvis. Ask Gemini what a mutex is.", ["gemini"], "What a mutex is")
print("\nNot questions for an AI")
for s in ["open gemini", "go to gemini", "open gemini website", "open gemini on chrome", "use gemini", "tell me about gemini", "what is gemini",
          "gemini is great", "I asked gemini yesterday", "open github with chatgpt", "play lofi", "what time is it", "ask me a question",
          "open claude", "launch deepseek", ""]:
    check(f"left alone: {s!r}", ac.parse(s) is None)
print("\nRunning")
calls = []
class FakeWeb:
    def ask_ai(self, q, p=None): calls.append((q, p)); return f"[{p or 'chain'}] answer to {q}"
check("one AI -> one call", ac.run(ac.parse("ask gemini what a mutex is"), FakeWeb()) == "[gemini] answer to What a mutex is" and calls == [("What a mutex is", "gemini")])
calls.clear(); out = ac.run(ac.parse("ask gemini and deepseek what a mutex is"), FakeWeb())
check("two AIs -> two calls, both answers kept", calls == [("What a mutex is", "gemini"), ("What a mutex is", "deepseek")] and out.count("[") == 2)
calls.clear(); ac.run(ac.parse("ask another ai about locks"), FakeWeb())
check("'another ai' -> the whole chain", calls == [("Tell me about locks", None)])
r = ac.parse("ask gemini and deepseek and chatgpt what a mutex is")
calls.clear(); ac.run(r, FakeWeb())
check("never more than two AIs at once", len(calls) == 2)
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
