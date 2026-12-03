"""
Retrieval accuracy for Jarvis.   Run from Project-Jarvis:
    python tests/eval_retrieval.py                 # all suites
    python tests/eval_retrieval.py --suite notion  # one suite
    python tests/eval_retrieval.py --failures      # also list every query it got wrong

A SUITE is a list of labeled questions ("when I say X, the right answer is Y, or none") plus a function that
retrieves. Cases live in tests/retrieval_cases.json: add your own, with a "kind" label, to grow the test.

Metrics (answerable = a right answer exists):
    top-1            the system's final choice was right                       (what actually happens in use)
    recall@k         the right answer was among the k best candidates          (does the ranking find it?)
    MRR              mean of 1/rank of the right answer                        (1.0 = always ranked first)
    wrong pick       it confidently chose the WRONG item                       (the dangerous one: a wrong tick)
    declined         it asked / refused when there WAS a right answer          (annoying, but safe)
  Unanswerable (ambiguous or missing):
    abstain accuracy it correctly refused to guess

The result is saved to logs/retrieval_eval.json, so Jarvis can say it when asked "what's your retrieval accuracy".
Numbers are only as good as the cases: say how many there are and where they came from when you quote them.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CASES_FILE = Path(__file__).with_name("retrieval_cases.json")


def evaluate(cases, retrieve, k=3):
    """cases: [{"query", "expected": str | None, "kind"}]. retrieve(query) -> (ranked ids best-first, decision id | None)."""
    answerable = [c for c in cases if c["expected"] is not None]
    unanswerable = [c for c in cases if c["expected"] is None]
    top1 = in_top_k = wrong = declined = 0
    mrr = 0.0
    failures = []
    by_kind = {}
    for c in answerable:
        ranked, decision = retrieve(c["query"])
        ok = decision == c["expected"]
        top1 += ok
        wrong += (decision is not None and not ok)
        declined += (decision is None)
        in_top_k += c["expected"] in ranked[:k]
        mrr += 1 / (ranked.index(c["expected"]) + 1) if c["expected"] in ranked else 0
        bucket = by_kind.setdefault(c.get("kind", "other"), [0, 0])
        bucket[0] += ok
        bucket[1] += 1
        if not ok:
            failures.append((c.get("kind", "other"), c["query"], c["expected"],
                             "declined" if decision is None else f"picked {decision!r}"))
    abstained = 0
    for c in unanswerable:
        _, decision = retrieve(c["query"])
        if decision is None:
            abstained += 1
        else:
            failures.append((c.get("kind", "other"), c["query"], None, f"picked {decision!r} instead of asking"))
    n_a, n_u = len(answerable), len(unanswerable)
    return {
        "n": len(cases), "n_answerable": n_a, "n_unanswerable": n_u, "k": k,
        "top1": top1 / n_a if n_a else 0.0,
        "recall_at_k": in_top_k / n_a if n_a else 0.0,
        "mrr": mrr / n_a if n_a else 0.0,
        "wrong_pick_rate": wrong / n_a if n_a else 0.0,
        "declined_rate": declined / n_a if n_a else 0.0,
        "abstain_accuracy": abstained / n_u if n_u else 1.0,
        "top1_by_kind": {kind: ok / total for kind, (ok, total) in by_kind.items()},
        "failures": failures,
    }


# ------------------------------------------------------------------ the suites
def notion_retriever(corpus):
    """Notion to-do matching exactly as Jarvis does it: rank by score, and only act when the match is clear."""
    from tools import notion_tools as nt
    todos = [{"id": text, "text": text, "checked": False} for text in corpus]

    def retrieve(query):
        ranked = [t["id"] for t in sorted(todos, key=lambda t: nt.score(query, t["text"]), reverse=True)]
        try:
            return ranked, nt.best_match(query, todos)["id"]
        except nt.NotionError:
            return ranked, None                      # "which one do you mean?" / "I couldn't find..."
    return retrieve


SUITES = {"notion": notion_retriever}


def run(names, k=3):
    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    results = {}
    for name in names:
        suite = data[name]
        results[name] = evaluate(suite["cases"], SUITES[name](suite["corpus"]), k)
    return results


def show(name, r, failures=False):
    print(f"\n{name}: {r['n']} labeled queries ({r['n_answerable']} answerable, {r['n_unanswerable']} that should be declined)")
    print(f"  first pick right (top-1)        {r['top1']:.1%}")
    print(f"  right answer in top {r['k']}           {r['recall_at_k']:.1%}")
    print(f"  mean reciprocal rank            {r['mrr']:.3f}")
    print(f"  confidently WRONG               {r['wrong_pick_rate']:.1%}")
    print(f"  asked instead of answering      {r['declined_rate']:.1%}")
    print(f"  correctly refused to guess      {r['abstain_accuracy']:.1%}")
    print("  top-1 by kind: " + ", ".join(f"{k} {v:.0%}" for k, v in r["top1_by_kind"].items()))
    if failures:
        print("  misses:")
        for kind, query, expected, got in r["failures"]:
            print(f"    [{kind}] {query!r}: wanted {expected!r}, {got}")


def save(results):
    from tools import metrics
    try:
        old = json.loads(metrics.EVAL_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {"suites": {}}
    for name, r in results.items():
        old.setdefault("suites", {})[name] = {key: r[key] for key in
                                              ("n", "k", "top1", "recall_at_k", "mrr", "wrong_pick_rate", "abstain_accuracy")}
    old["date"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    metrics.EVAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    metrics.EVAL_FILE.write_text(json.dumps(old, indent=2), encoding="utf-8")
    return metrics.EVAL_FILE


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Jarvis retrieval accuracy")
    ap.add_argument("--suite", choices=sorted(SUITES), help="run one suite (default: all)")
    ap.add_argument("--k", type=int, default=3, help="the k in recall@k")
    ap.add_argument("--failures", action="store_true", help="list every miss")
    ap.add_argument("--no-save", action="store_true", help="don't write logs/retrieval_eval.json")
    args = ap.parse_args()
    results = run([args.suite] if args.suite else sorted(SUITES), args.k)
    for name, r in results.items():
        show(name, r, args.failures)
    if not args.no_save:
        print(f"\nsaved to {save(results)}")