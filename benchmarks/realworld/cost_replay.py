"""
Input cost and information retention on real agent traffic.

Each sampled test-split session is replayed the way a chat client sends it:
before every assistant turn, the whole history so far. Three conditions,
priced by the product's own prompt-cache stand-in (benchmarks/savings in the
product repository: byte-exact prefix caching, reads 0.1x, writes 1.25x, the
model's cache minimum):

  direct         the client calls the provider itself, no cache markers;
  direct+cache   the same client marking its own history cacheable;
  tokenmizer     the same requests through the real proxy.

Retention: what the agent did next (its command and tool-call arguments)
is the ground truth for what it needed. The product's `retention()` counts
the identifiers and paths of six or more characters it used that occur in
the history, and how many of them were still in what was sent. The direct
condition sends everything, so its retention is the ceiling.

Limits, stated before any number: input only (the stand-in answers with one
word); the assistant turns replayed are the recorded ones, so this measures
what the proxy would have sent, not what a model would have done with it;
cache entries never expire.

    python -m benchmarks.realworld.cost_replay --data DIR ... --split test \\
        --per-system 20 --json OUT.json

Sampling: `--per-system` sessions per agent system, drawn with
random.Random(1729) from the split, so every system weighs the same.
Added after the frozen protocol: an additional analysis.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from benchmarks.realworld.run_real import load_sessions

PRODUCT_REPO = Path(os.environ.get("TOKENMIZER_PRODUCT_REPO", "/home/user/tokenmizer"))
_WORKER = Path(__file__).resolve().with_name("_cost_replay_worker.py")


def _replay(session, model: str, payback_ratio=None, min_held=None) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PRODUCT_REPO)
    env.pop("PYTHONSTARTUP", None)
    proc = subprocess.run([sys.executable, str(_WORKER)],
                          input=json.dumps({"messages": session.messages, "model": model,
                                            "payback_ratio": payback_ratio,
                                            "min_held": min_held}),
                          capture_output=True, text=True, env=env, cwd=str(PRODUCT_REPO),
                          timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-1500:])
    return json.loads(proc.stdout)


def _boot(rows, f, iters=2000, seed=1729):
    rng = random.Random(seed)
    vals = sorted(f([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(iters))
    return [vals[int(0.025 * iters)], vals[int(0.975 * iters) - 1]]


def _saving(a: str, b: str):
    """Pooled saving of b relative to a: 1 - sum(b)/sum(a)."""
    return lambda rs: 1 - sum(r[b] for r in rs) / sum(r[a] for r in rs)


def _ratio(num: str, den: str):
    return lambda rs: sum(r[num] for r in rs) / max(sum(r[den] for r in rs), 1)


def summarise(rows: list[dict]) -> dict:
    out = {"sessions": len(rows), "requests": sum(r["requests"] for r in rows)}
    for key, f in (("saving_vs_direct", _saving("direct", "tokenmizer")),
                   ("saving_vs_direct_cache", _saving("direct_cache", "tokenmizer")),
                   ("cache_alone_saving_vs_direct", _saving("direct", "direct_cache")),
                   ("tokens_sent_reduction", _saving("sent_direct", "sent_tokenmizer")),
                   ("retention_tokenmizer", _ratio("kept_tokenmizer", "needed")),
                   ("retention_direct", _ratio("kept_direct", "needed"))):
        out[key] = {"value": f(rows), "ci95": _boot(rows, f)}
    # Share of sessions the proxy made MORE expensive than a self-caching client.
    out["sessions_costlier_than_direct_cache"] = (
        sum(r["tokenmizer"] > r["direct_cache"] * 1.0005 for r in rows) / len(rows))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", action="append", required=True)
    ap.add_argument("--split", choices=("dev", "test"), required=True)
    ap.add_argument("--per-system", type=int, default=20)
    ap.add_argument("--model", default="claude-sonnet-5")
    ap.add_argument("--json", required=True)
    ap.add_argument("--payback-ratio", type=float,
                    help="sensitivity analysis: override the window's payback ratio")
    ap.add_argument("--min-held", type=int,
                    help="sensitivity analysis: override the fast-growth threshold")
    args = ap.parse_args()

    by_system: dict[str, list] = defaultdict(list)
    for s, _ in load_sessions(args.data, None, args.split):
        by_system[s.id.split("__", 1)[0]].append(s)
    rng = random.Random(1729)
    sample = []
    for system in sorted(by_system):
        pool = by_system[system]
        sample += rng.sample(pool, min(args.per_system, len(pool)))

    rows, failures, started = [], 0, time.monotonic()
    for i, s in enumerate(sample):
        try:
            r = _replay(s, args.model, args.payback_ratio, args.min_held)
        except Exception as e:     # noqa: BLE001 — counted and reported
            failures += 1
            print(f"  [FAIL] {s.id}: {str(e)[:300]}", file=sys.stderr)
            continue
        if r.get("requests"):
            r["session_id"] = s.id
            r["system"] = s.id.split("__", 1)[0]
            rows.append(r)
        print(f"  {i + 1}/{len(sample)} {time.monotonic() - started:.0f}s", file=sys.stderr)

    from benchmarks.memorybench.methods import tokenmizer_real
    result = {"split": args.split, "model": args.model, "per_system": args.per_system,
              "payback_ratio": args.payback_ratio, "min_held": args.min_held,
              "failures": failures, "tokenmizer_product": tokenmizer_real.product_revision(),
              "overall": summarise(rows),
              "per_system": {sy: summarise([r for r in rows if r["system"] == sy])
                             for sy in sorted({r["system"] for r in rows})},
              "rows": rows}
    Path(args.json).write_text(json.dumps(result, indent=2))
    o = result["overall"]
    print(f"\n{o['sessions']} sessions, {o['requests']} requests, {failures} failures")
    for k in ("saving_vs_direct", "saving_vs_direct_cache", "cache_alone_saving_vs_direct",
              "tokens_sent_reduction", "retention_tokenmizer", "retention_direct"):
        v = o[k]
        print(f"  {k:30} {v['value']:7.1%}  [{v['ci95'][0]:.1%}, {v['ci95'][1]:.1%}]")
    print(f"  sessions costlier than direct+cache: {o['sessions_costlier_than_direct_cache']:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
