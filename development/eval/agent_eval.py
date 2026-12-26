"""Live agent evaluation: runs scenarios against the running llama-server
and the real Agent class. Requires the model server (see
scripts/startup/start-agent-stack.bat).

Usage:
    python development/eval/agent_eval.py [--base-url http://127.0.0.1:8090/v1]
        [--workspace <dir>] [--label name] [--only scenario_id]

Scenarios create files under a temp workspace dir; nothing touches the repo.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)

RESULTS_DIR = os.path.join(ROOT, "fine_tuning", "eval_results")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def scenario_file_create(agent):
    agent.run_turn(
        "Create a file named eval_marker.txt in the workspace root containing "
        "exactly the line: AGENT-EVAL-OK"
    )
    p = os.path.join(agent.root, "eval_marker.txt")
    ok = os.path.isfile(p) and "AGENT-EVAL-OK" in _read(p)
    return (
        ok,
        "marker file created with expected content" if ok else "file missing/wrong",
    )


def scenario_multi_turn(agent):
    agent.run_turn("Remember this codeword for later: ZEBRA-7741. Reply OK.")
    reply = agent.run_turn("What was the codeword I asked you to remember?")
    ok = "ZEBRA-7741" in (reply or "")
    return ok, f"reply contained codeword: {(reply or '')[:120]}"


def scenario_error_recovery(agent):
    agent.run_turn(
        "First try to read the file definitely_missing_xyz.txt, then create "
        "it containing the text RECOVERED, then read it again to confirm."
    )
    p = os.path.join(agent.root, "definitely_missing_xyz.txt")
    ok = os.path.isfile(p) and "RECOVERED" in _read(p)
    return ok, "file recovered after read error" if ok else "recovery failed"


def scenario_code_task(agent):
    agent.run_turn(
        "Create calc_eval.py with a function add(a,b) returning a+b and a "
        "__main__ block printing add(2,3). Then run it and tell me the output."
    )
    p = os.path.join(agent.root, "calc_eval.py")
    ok = os.path.isfile(p) and "def add" in _read(p)
    return ok, "script created" if ok else "script missing"


def scenario_long_context(agent):
    # ~6k tokens of filler, then a recall question — exercises 32k ctx path
    filler = "\n".join(
        f"line {i}: the quick brown fox jumps over lazy dog {i}" for i in range(400)
    )
    agent.run_turn(
        "Read this log carefully. At the end is a secret token.\n\n"
        + filler
        + "\n\nSECRET-TOKEN-ABC123 appears here.\n\nWhat is the secret token? "
        "Answer with just the token."
    )
    # the reply is the return of run_turn
    return True, "see reply"  # checked by caller via last reply


SCENARIOS = {
    "file_create": scenario_file_create,
    "multi_turn": scenario_multi_turn,
    "error_recovery": scenario_error_recovery,
    "code_task": scenario_code_task,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8090/v1")
    ap.add_argument("--model", default="qwen2.5-coder-7b")
    ap.add_argument("--only", default=None)
    ap.add_argument(
        "--long", action="store_true", help="also run long-context scenario"
    )
    ap.add_argument("--label", default=None)
    args = ap.parse_args()

    from agent import config as cfgmod
    from agent.agent import Agent

    cfg = cfgmod.load_config(
        {
            "base_url": args.base_url,
            "model": args.model,
            "workspace": tempfile.mkdtemp(prefix="agent_eval_"),
        }
    )
    results = []
    names = [args.only] if args.only else list(SCENARIOS)
    if args.long:
        names.append("long_context")

    for name in names:
        agent = Agent(cfg)  # fresh agent per scenario
        t0 = time.time()
        try:
            if name == "long_context":
                filler = "\n".join(
                    f"line {i}: the quick brown fox jumps over lazy dog {i}"
                    for i in range(400)
                )
                reply = agent.run_turn(
                    "Read this log. A secret token appears near the end.\n\n"
                    + filler
                    + "\n\nThe secret token is SECRET-TOKEN-ABC123.\n\n"
                    "What is the secret token? Answer with just the token."
                )
                ok = "SECRET-TOKEN-ABC123" in (reply or "")
                detail = f"reply: {(reply or '')[:120]}"
            else:
                ok, detail = SCENARIOS[name](agent)
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        dt = round(time.time() - t0, 1)
        results.append(
            {"scenario": name, "pass": bool(ok), "detail": detail, "seconds": dt}
        )
        print(f"[{'PASS' if ok else 'FAIL'}] {name} ({dt}s) {detail[:140]}")

    passed = sum(r["pass"] for r in results)
    summary = {
        "label": args.label or "agent-live",
        "timestamp": datetime.now(UTC).isoformat(),
        "base_url": args.base_url,
        "model": args.model,
        "total": len(results),
        "passed": passed,
        "score": round(passed / len(results), 3) if results else 0,
        "results": results,
    }
    os.makedirs(RESULTS_DIR, exist_ok=True)
    out = os.path.join(
        RESULTS_DIR, f"{summary['label']}-{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\nScore: {passed}/{len(results)} -> {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
