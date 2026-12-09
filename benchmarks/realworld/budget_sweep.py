"""
Memory per token on real agent sessions.

For each test-split session and each token budget B, every method gets one
resume block of at most B tokens, and we count how much of the session's
automatic ground truth it carries:

  - edited files (the paths the submitted patch changed), and
  - runtime errors (final exception line of each traceback in tool output),

using exactly the presence rules of `run_real.score_session`
(`resume_has_file`, `resume_has_err`), so the numbers are comparable with
the "Resume:" columns of REPORT_real_agents.md.

Methods at equal budget:
  - tokenmizer      GraphMemory.to_context_block(token_budget=B), the
                    product's own budgeted serializer (out of process, like
                    tokenmizer_real.py, so the measured product is exactly
                    $TOKENMIZER_PRODUCT_REPO);
  - recent_window   the newest messages, newest first, cut at B tokens:
                    what a client that just drops old turns keeps;
  - head_tail       the first and last B/2 tokens of the transcript;
  - mem0_style /
    graphiti_style  each method's own resume, cut at B tokens.

    python -m benchmarks.realworld.budget_sweep --data DIR [--data DIR ...] \\
        --split test --json OUT.json [--budgets 100 200 400 800]

Added after the frozen protocol in README.md: an additional analysis, not a
replacement for any frozen metric. It reads only the test split's aggregate
scores, never individual sessions.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from benchmarks.memorybench.methods import graphiti_style, mem0_style
from benchmarks.memorybench.methods.common import count_tokens
from benchmarks.memorybench.metrics import covers
from benchmarks.realworld.run_real import THRESHOLD, _norm_path, load_sessions

PRODUCT_REPO = Path(os.environ.get("TOKENMIZER_PRODUCT_REPO", "/home/user/tokenmizer"))

# Runs inside the product's interpreter path only (see tokenmizer_real.py for
# why a subprocess): build the graph once, serialize it at every budget.
_WORKER = r"""
import json, sys, tempfile
req = json.loads(sys.stdin.read())
from tokenmizer.graph_memory.graph import GraphMemory
with tempfile.TemporaryDirectory() as d:
    g = GraphMemory(req["session_id"], storage_dir=d)
    g.extract_from_messages(req["messages"], incremental=False)
    out = {str(b): g.to_context_block(token_budget=b) for b in req["budgets"]}
sys.stdout.write(json.dumps(out))
"""


def _cut(text: str, budget: int) -> str:
    """Longest prefix of `text` within `budget` tokens (binary search on
    characters, since count_tokens is not additive across a cut)."""
    if count_tokens(text) <= budget:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if count_tokens(text[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo]


def _render(messages) -> list[str]:
    return [f"{m.get('role', '')}: {m.get('content') or ''}" for m in messages]


def recent_window(session, budget: int) -> str:
    kept, used = [], 0
    for line in reversed(_render(session.messages)):
        t = count_tokens(line)
        if used + t > budget:
            kept.append(_cut(line, budget - used))
            break
        kept.append(line)
        used += t
    return "\n".join(reversed(kept))


def head_tail(session, budget: int) -> str:
    text = "\n".join(_render(session.messages))
    head = _cut(text, budget // 2)
    tail_budget = budget - count_tokens(head)
    # Tail: cut the reversed text, then restore order.
    tail = _cut(text[::-1], tail_budget)[::-1]
    return head + "\n...\n" + tail


def _tokenmizer_blocks(session, budgets: list[int]) -> dict[int, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PRODUCT_REPO)
    env.pop("PYTHONSTARTUP", None)
    proc = subprocess.run(
        [sys.executable, "-c", _WORKER],
        input=json.dumps({"session_id": session.id, "messages": session.messages,
                          "budgets": budgets}),
        capture_output=True, text=True, env=env, cwd=str(PRODUCT_REPO), timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-1500:])
    return {int(k): v for k, v in json.loads(proc.stdout).items()}


def _presence(resume: str, session, kinds: dict) -> dict:
    """Same rules as run_real.score_session's resume_* counters."""
    lines = [ln for ln in resume.replace(" | ", "\n").splitlines() if ln.strip()]
    files_gt = session.expected("files")
    runtime = [g for g in session.expected("errors") if kinds.get(g) == "runtime"]

    def has_file(g):
        n = _norm_path(g)
        return n in resume or n.rsplit("/", 1)[-1] in resume

    def has_err(g):
        return any(covers(line, g, THRESHOLD) for line in lines) or g in resume

    return {"files_gt": len(files_gt), "files_hit": sum(map(has_file, files_gt)),
            "runtime_gt": len(runtime), "runtime_hit": sum(map(has_err, runtime)),
            "tokens": count_tokens(resume)}


def _ratio(rows, num, den, iters=2000, seed=1729):
    d = sum(r[den] for r in rows)
    point = sum(r[num] for r in rows) / d if d else float("nan")
    rng, boots = random.Random(seed), []
    for _ in range(iters):
        s = [rows[rng.randrange(len(rows))] for _ in rows]
        sd = sum(r[den] for r in s)
        if sd:
            boots.append(sum(r[num] for r in s) / sd)
    boots.sort()
    return {"value": point, "ci95": [boots[int(0.025 * len(boots))],
                                     boots[int(0.975 * len(boots)) - 1]]}


METHODS = ("tokenmizer", "recent_window", "head_tail", "mem0_style", "graphiti_style")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", action="append", required=True)
    ap.add_argument("--split", choices=("dev", "test"), required=True)
    ap.add_argument("--json", required=True)
    ap.add_argument("--budgets", type=int, nargs="+", default=[100, 200, 400, 800])
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()

    sessions = load_sessions(args.data, args.limit, args.split)
    rows = {m: {b: [] for b in args.budgets} for m in METHODS}
    failures = 0
    started = time.monotonic()
    for i, (s, kinds) in enumerate(sessions):
        try:
            tm = _tokenmizer_blocks(s, args.budgets)
        except Exception as e:     # noqa: BLE001 — counted and reported
            failures += 1
            print(f"  [FAIL] tokenmizer on {s.id}: {str(e)[:200]}", file=sys.stderr)
            continue
        own = {"mem0_style": mem0_style.extract(s).resume_text or "",
               "graphiti_style": graphiti_style.extract(s).resume_text or ""}
        for b in args.budgets:
            texts = {"tokenmizer": tm[b], "recent_window": recent_window(s, b),
                     "head_tail": head_tail(s, b),
                     "mem0_style": _cut(own["mem0_style"], b),
                     "graphiti_style": _cut(own["graphiti_style"], b)}
            for m, t in texts.items():
                rows[m][b].append(_presence(t, s, kinds))
        if (i + 1) % 50 == 0:
            print(f"  {i + 1}/{len(sessions)} sessions, {time.monotonic() - started:.0f}s",
                  file=sys.stderr)

    summary = {m: {str(b): {"file_coverage": _ratio(rows[m][b], "files_hit", "files_gt"),
                            "runtime_error_coverage": _ratio(rows[m][b], "runtime_hit",
                                                             "runtime_gt"),
                            "tokens_mean": (sum(r["tokens"] for r in rows[m][b])
                                            / max(len(rows[m][b]), 1))}
                       for b in args.budgets} for m in METHODS}
    from benchmarks.memorybench.methods import tokenmizer_real
    Path(args.json).write_text(json.dumps({
        "split": args.split, "budgets": args.budgets, "sessions": len(sessions),
        "failures": failures, "tokenmizer_product": tokenmizer_real.product_revision(),
        "summary": summary}, indent=2))

    print(f"\n{'method':16}" + "".join(f"{'B=' + str(b):>22}" for b in args.budgets))
    for m in METHODS:
        cells = []
        for b in args.budgets:
            f = summary[m][str(b)]["file_coverage"]["value"]
            e = summary[m][str(b)]["runtime_error_coverage"]["value"]
            cells.append(f"files {f:5.1%} err {e:5.1%}")
        print(f"{m:16}" + "".join(f"{c:>22}" for c in cells))
    print(f"\n{len(sessions)} sessions, {failures} failures. Saved {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
