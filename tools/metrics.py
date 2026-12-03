"""
metrics.py - latency and accuracy numbers for Jarvis, measured on YOUR machine.

What is recorded (logs/latency.jsonl, one JSON line each): a timestamp, a kind ("command" or "llm"), milliseconds,
and a few numbers. NEVER the text you typed or Jarvis's reply.

    command  total time for one message, with `path` = which part handled it
             (memory, confirm, reference, open_website, router, social, chat, tools, metrics, other)
    llm      one call to the local model, with Ollama's own timings:
             load_ms (loading the model into video memory: this is the COLD START), prompt_tokens, prompt_ms
             (reading the prompt, which is roughly the time to the first word), gen_tokens, gen_ms (writing the answer)

Ask Jarvis:  "what's your latency"   /   "what's your retrieval accuracy"
Or run:      python tools/metrics.py

Reading the numbers honestly:
  * p50 (median) = the typical case. p95 = 19 of 20 commands are faster than this. With fewer than 20 samples the
    p95 is just a rough upper bound.
  * A fair report says what it measured on: your laptop, the model, warm or cold, and how many samples.
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = Path(os.getenv("JARVIS_LOG_DIR", ROOT / "logs"))
LATENCY_LOG = LOG_DIR / "latency.jsonl"
EVAL_FILE = LOG_DIR / "retrieval_eval.json"
MAX_LOG_BYTES = 5_000_000
COLD_LOAD_MS = 1000                 # an llm call that spent more than this loading the model was a cold start

_lock = threading.Lock()


# ------------------------------------------------------------------ recording
def record(kind: str, ms: float, **fields) -> None:
    """Append one measurement. Never raises: measuring must never break Jarvis."""
    try:
        row = {"ts": round(time.time(), 3), "kind": kind, "ms": round(float(ms), 2), **fields}
        with _lock:
            LATENCY_LOG.parent.mkdir(parents=True, exist_ok=True)
            if LATENCY_LOG.exists() and LATENCY_LOG.stat().st_size > MAX_LOG_BYTES:
                lines = LATENCY_LOG.read_text(encoding="utf-8").splitlines()
                LATENCY_LOG.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
            with open(LATENCY_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
    except Exception:
        pass


@contextmanager
def timed(kind: str, **fields):
    start = time.perf_counter()
    try:
        yield
    finally:
        record(kind, (time.perf_counter() - start) * 1000, **fields)


def load(kind: Optional[str] = None, last: Optional[int] = None, path: Optional[Path] = None) -> List[dict]:
    rows: List[dict] = []
    try:
        for line in (path or LATENCY_LOG).read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if kind is None or row.get("kind") == kind:
                rows.append(row)
    except OSError:
        return []
    return rows[-last:] if last else rows


# ------------------------------------------------------------------ statistics
def percentile(values: List[float], p: float) -> float:
    """Nearest-rank percentile: the smallest value that at least p% of the samples are at or below."""
    if not values:
        return 0.0
    ordered = sorted(values)
    k = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[min(k, len(ordered)) - 1]


def summarize(rows: List[dict], key: str = "path") -> Dict[str, dict]:
    groups: Dict[str, List[float]] = {}
    for r in rows:
        groups.setdefault(str(r.get(key, "other")), []).append(float(r["ms"]))
    return {k: {"n": len(v), "p50": percentile(v, 50), "p95": percentile(v, 95),
                "mean": statistics.fmean(v), "max": max(v)} for k, v in groups.items()}


def fmt_ms(ms: float) -> str:
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


# ------------------------------------------------------------------ reports
def latency_report(last: int = 300) -> str:
    rows = load("command", last)
    if not rows:
        return ("I haven't timed any commands yet, ma'am. Use me for a while, or run: python tests/bench_latency.py")
    by_path = summarize(rows)
    lines = [f"📊 Latency over my last {len(rows)} commands (median / 95th percentile):"]
    for path, s in sorted(by_path.items(), key=lambda kv: kv[1]["n"], reverse=True):
        rough = "  *few samples" if s["n"] < 20 else ""
        lines.append(f"  {path:<13} {fmt_ms(s['p50']):>8} / {fmt_ms(s['p95']):<8} (n={s['n']}){rough}")

    llm = load("llm", last)
    warm = [r for r in llm if r.get("load_ms", 0) < COLD_LOAD_MS]
    cold = [r["load_ms"] for r in llm if r.get("load_ms", 0) >= COLD_LOAD_MS]
    if warm:
        tps = [r["gen_tokens"] / (r["gen_ms"] / 1000) for r in warm if r.get("gen_ms") and r.get("gen_tokens")]
        first = [r["prompt_ms"] for r in warm if r.get("prompt_ms")]
        bits = [f"{len(warm)} warm model calls: median {fmt_ms(percentile([r['ms'] for r in warm], 50))}"]
        if tps:
            bits.append(f"{statistics.median(tps):.0f} tokens/s")
        if first:
            bits.append(f"first word after about {fmt_ms(statistics.median(first))}")
        lines.append("  model: " + ", ".join(bits))
    if cold:
        lines.append(f"  model cold start (loading into video memory): {fmt_ms(statistics.median(cold))} (seen {len(cold)}x)")
    return "\n".join(lines)


def accuracy_report() -> str:
    try:
        data = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "I haven't been measured for retrieval accuracy yet, ma'am. Run: python tests/eval_retrieval.py"
    lines = [f"🎯 Retrieval accuracy (measured {data.get('date', 'earlier')}):"]
    for name, s in data.get("suites", {}).items():
        lines.append(f"  {name}: {s['n']} labeled queries: first pick right {s['top1']:.0%}, "
                     f"right answer in top {s['k']} {s['recall_at_k']:.0%}, wrong pick {s['wrong_pick_rate']:.0%}, "
                     f"correctly declined {s['abstain_accuracy']:.0%} of unanswerable ones")
    return "\n".join(lines) if len(lines) > 1 else "No retrieval suites have been measured yet, ma'am."


_LATENCY_Q = re.compile(r"\b(?:your\s+(?:average\s+|typical\s+)?(?:latency|response\s+time|speed)|how\s+fast\s+are\s+you|"
                        r"(?:latency|speed|performance)\s+(?:stats|numbers|report))\b", re.I)
_ACCURACY_Q = re.compile(r"\b(?:your\s+(?:retrieval\s+)?accuracy|retrieval\s+accuracy|how\s+accurate\s+are\s+you|"
                         r"accuracy\s+(?:stats|numbers|report))\b", re.I)


def handle(text: str) -> Optional[str]:
    """If the user is asking about Jarvis's own speed or accuracy, the report; otherwise None."""
    t = (text or "").strip()
    if len(t.split()) > 10:
        return None
    if _LATENCY_Q.search(t):
        return latency_report()
    if _ACCURACY_Q.search(t):
        return accuracy_report()
    return None


if __name__ == "__main__":
    print(latency_report())
    print()
    print(accuracy_report())
    print(f"\n(log: {LATENCY_LOG})  generated {datetime.now():%Y-%m-%d %H:%M}")