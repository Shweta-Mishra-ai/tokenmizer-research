"""
Worker for cost_replay.py. Runs inside the PRODUCT checkout (PYTHONPATH and
cwd set to $TOKENMIZER_PRODUCT_REPO by the caller), never imported by the
research code: the product's own `benchmarks.savings.runner` supplies the
prompt-cache stand-in, the proxy replay and the retention measure, so the
numbers are produced by exactly the code the product repository ships.

stdin:  {"messages": [...], "model": "..."}
stdout: {"requests": n, "direct": cost, "direct_cache": cost,
         "tokenmizer": cost, "sent_direct": tokens, "sent_tokenmizer": tokens,
         "needed": n, "kept_direct": n, "kept_tokenmizer": n, "nodes": n}
"""
import json
import logging
import sys

logging.disable(logging.CRITICAL)


def requests_and_actions(messages):
    """The request a client sends before each assistant turn (the whole
    history so far, ending on a user or tool turn) and what the agent did
    in that turn: its command text and tool-call arguments."""
    history, requests, actions = [], [], []
    for m in messages:
        if m.get("role") == "assistant":
            if history and history[-1]["role"] in ("user", "tool"):
                requests.append([dict(x) for x in history])
                args = " ".join(c.get("function", {}).get("arguments", "")
                                for c in (m.get("tool_calls") or []))
                actions.append(f"{m.get('content') or ''} {args}".strip())
        msg = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls",
                                                    "tool_call_id", "name")}
        if msg.get("content") is None:
            msg["content"] = ""
        history.append(msg)
    return requests, actions


def main() -> int:
    req = json.loads(sys.stdin.read())
    from benchmarks.savings import runner as R

    requests, actions = requests_and_actions(req["messages"])
    if not requests:
        sys.stdout.write(json.dumps({"requests": 0}))
        return 0
    model = req.get("model", "claude-sonnet-5")
    # Sensitivity analysis only (cost_replay --payback-ratio / --min-held):
    # override the window's two thresholds in this process. Both are read
    # at request time, so setting them before the replay is enough.
    if req.get("payback_ratio") is not None or req.get("min_held") is not None:
        from tokenmizer.api import app as A
        from tokenmizer.compression import window as Wm
        if req.get("payback_ratio") is not None:
            A._smart_window.payback_ratio = float(req["payback_ratio"])
        if req.get("min_held") is not None:
            Wm._MIN_HELD_REQUESTS = int(req["min_held"])
    plain = R._direct_trace(requests, model, False)
    cached = R._direct_trace(requests, model, True)
    proxied, nodes = R._proxy_trace(requests, model)

    def flat(req_msgs):
        return "\n".join(str(m.get("content") or "") for m in req_msgs)

    needed, kept_tm, _ = R.retention(requests, actions, [b["sent"] for b in proxied])
    _, kept_direct, _ = R.retention(requests, actions, [flat(r) for r in requests])
    sys.stdout.write(json.dumps({
        "requests": len(requests),
        "direct": sum(map(R._cost, plain)),
        "direct_cache": sum(map(R._cost, cached)),
        "tokenmizer": sum(map(R._cost, proxied)),
        "sent_direct": sum(b["total"] for b in plain),
        "sent_tokenmizer": sum(b["total"] for b in proxied),
        "needed": needed, "kept_direct": kept_direct, "kept_tokenmizer": kept_tm,
        "nodes": nodes,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
