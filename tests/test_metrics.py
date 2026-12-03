"""
Self-test for the measuring code (tools/metrics.py and tests/eval_retrieval.py).   Run from Project-Jarvis:
    python tests/test_metrics.py
Uses a temporary log folder: your real logs are never touched.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools import metrics
import eval_retrieval as ev

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1; print(f"  ok    {name}")
    else:
        failed += 1; print(f"  FAIL  {name}")


tmp = Path(tempfile.mkdtemp())
metrics.LOG_DIR, metrics.LATENCY_LOG, metrics.EVAL_FILE = tmp, tmp / "latency.jsonl", tmp / "retrieval_eval.json"

print("\nPercentiles")
data = list(range(1, 101))
check("p50 of 1..100 is 50", metrics.percentile(data, 50) == 50)
check("p95 of 1..100 is 95", metrics.percentile(data, 95) == 95)
check("p95 of 10 samples is the largest (too few to say more)", metrics.percentile(list(range(10)), 95) == 9)
check("one sample is every percentile", metrics.percentile([7.0], 50) == metrics.percentile([7.0], 95) == 7.0)
check("no samples gives 0, not a crash", metrics.percentile([], 95) == 0.0)
check("order doesn't matter", metrics.percentile([5, 1, 3, 2, 4], 50) == 3)

print("\nRecording")
metrics.record("command", 42.123, path="router")
metrics.record("command", 1800, path="chat")
with metrics.timed("command", path="social"):
    pass
rows = metrics.load("command")
check("records are saved and read back", len(rows) == 3 and rows[0]["path"] == "router" and rows[0]["ms"] == 42.12)
check("the log holds only kind, time and numbers: never what you typed", all(set(r) <= {"ts", "kind", "ms", "path"} for r in rows))
check("timed() measures a real duration", rows[2]["ms"] >= 0)
metrics.LATENCY_LOG.write_text(metrics.LATENCY_LOG.read_text() + "this line is garbage\n")
check("a damaged line is skipped, not fatal", len(metrics.load("command")) == 3)
bad = metrics.LATENCY_LOG
metrics.LATENCY_LOG = Path("/proc/definitely/not/writable/latency.jsonl")
metrics.record("command", 1, path="x")                          # must not raise
check("a write failure never breaks Jarvis", True)
metrics.LATENCY_LOG = bad
check("last=N returns only the newest N", [r["path"] for r in metrics.load("command", last=2)] == ["chat", "social"])
metrics.MAX_LOG_BYTES = 200
for i in range(20):
    metrics.record("command", i, path="filler")
check("the log trims itself instead of growing forever", metrics.LATENCY_LOG.stat().st_size < 1500)
metrics.MAX_LOG_BYTES = 5_000_000

print("\nReports")
metrics.LATENCY_LOG.write_text("")
for ms in [40, 50, 45, 60, 52]:
    metrics.record("command", ms, path="router")
for ms in [1500, 2000, 1800]:
    metrics.record("command", ms, path="chat")
metrics.record("llm", 1900, load_ms=5200, prompt_tokens=300, prompt_ms=900, gen_tokens=40, gen_ms=1500)    # cold start
for _ in range(3):
    metrics.record("llm", 1800, load_ms=30, prompt_tokens=200, prompt_ms=300, gen_tokens=50, gen_ms=1250)   # warm
report = metrics.latency_report()
check("the report lists each path with median and p95", "router" in report and "50 ms" in report and "chat" in report)
check("the report says how many samples", "n=5" in report and "n=3" in report and "last 8 commands" in report)
check("small samples are flagged", "few samples" in report)
check("model speed is reported (tokens per second)", "40 tokens/s" in report)
check("the cold start is reported separately from warm calls", "cold start" in report and "5.2 s" in report and "3 warm model calls" in report)
check("durations are readable", metrics.fmt_ms(42) == "42 ms" and metrics.fmt_ms(1800) == "1.8 s")
metrics.LATENCY_LOG.write_text("")
check("with nothing measured it says so", "haven't timed any commands" in metrics.latency_report())
check("accuracy with nothing measured points at the command", "tests/eval_retrieval.py" in metrics.accuracy_report())
metrics.EVAL_FILE.write_text(json.dumps({"date": "2026-12-01 10:00", "suites": {"notion": {
    "n": 49, "k": 3, "top1": 0.738, "recall_at_k": 0.929, "mrr": 0.92, "wrong_pick_rate": 0.024, "abstain_accuracy": 1.0}}}))
acc = metrics.accuracy_report()
check("accuracy is reported with the sample size and date", "49 labeled queries" in acc and "74%" in acc and "93%" in acc and "2026-12-01" in acc)

print("\nAsking Jarvis")
for phrase in ["what's your latency", "what is your response time", "how fast are you", "jarvis, show me your latency stats",
               "your average speed please"]:
    check(f"'{phrase}' gets the latency report", (metrics.handle(phrase) or "").startswith("I haven't timed") or "Latency" in (metrics.handle(phrase) or ""))
for phrase in ["what's your retrieval accuracy", "how accurate are you", "show retrieval accuracy", "your accuracy stats"]:
    check(f"'{phrase}' gets the accuracy report", "Retrieval accuracy" in (metrics.handle(phrase) or ""))
for phrase in ["how fast is a cheetah", "what is the latency of a satellite link", "what time is it", "accuracy of the test was 95 percent",
               "tell me about the speed of light", "hello", ""]:
    check(f"'{phrase}' is left alone", metrics.handle(phrase) is None)
check("a long sentence is never mistaken for a stats question",
      metrics.handle("can you explain to me in detail what your latency means for a user who talks a lot to a speaker") is None)

print("\nThe evaluation maths")
cases = [{"query": "a", "expected": "A", "kind": "x"}, {"query": "b", "expected": "B", "kind": "x"},
         {"query": "c", "expected": "C", "kind": "y"}, {"query": "d", "expected": "D", "kind": "y"},
         {"query": "e", "expected": None, "kind": "missing"}, {"query": "f", "expected": None, "kind": "missing"}]
table = {"a": (["A", "B"], "A"),            # right and confident
         "b": (["C", "B", "A"], "C"),       # wrong pick, answer ranked 2nd
         "c": (["X", "Y", "Z", "C"], None), # declined; answer ranked 4th (outside top 3)
         "d": (["D"], "D"),                 # right
         "e": (["A"], None),                # correctly refused
         "f": (["A"], "A")}                 # guessed when it should have asked
r = ev.evaluate(cases, lambda q: table[q], k=3)
check("top-1 counts only right, confident answers: 2 of 4", r["top1"] == 0.5)
check("wrong pick rate: 1 of 4", r["wrong_pick_rate"] == 0.25)
check("declined rate: 1 of 4", r["declined_rate"] == 0.25)
check("recall@3: 'A','B','D' found in the top 3, 'C' is 4th: 3 of 4", r["recall_at_k"] == 0.75)
check("MRR: (1 + 1/2 + 1/4 + 1) / 4", abs(r["mrr"] - 0.6875) < 1e-9)
check("abstain accuracy: 1 of 2", r["abstain_accuracy"] == 0.5)
check("per-kind top-1 is reported", r["top1_by_kind"] == {"x": 0.5, "y": 0.5})
check("every miss is listed with why", len(r["failures"]) == 3 and any("picked 'C'" in f[3] for f in r["failures"])
      and any(f[3] == "declined" for f in r["failures"]) and any("instead of asking" in f[3] for f in r["failures"]))
check("no unanswerable cases means abstain accuracy 1.0, not a crash", ev.evaluate(cases[:4], lambda q: table[q])["abstain_accuracy"] == 1.0)
check("no cases at all doesn't crash", ev.evaluate([], lambda q: ([], None))["top1"] == 0.0)
ev.save({"notion": r})
saved = json.loads(metrics.EVAL_FILE.read_text())
check("results are saved for Jarvis to quote", saved["suites"]["notion"]["top1"] == 0.5 and "date" in saved)
real = ev.run(["notion"])["notion"]
check("the real Notion suite runs and finds the typo/partial/reordered cases easy",
      real["top1_by_kind"]["exact"] == 1.0 and real["top1_by_kind"]["mishearing"] == 1.0)
check("...and every ambiguous or missing case is refused", real["abstain_accuracy"] == 1.0)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)