"""Local model evaluation harness.

Runs eval_cases.jsonl against an OpenAI-compatible llama-server endpoint and
scores responses with executable checks (code_exec) or text checks
(contains / regex). Writes timestamped JSON results.

Usage:
    python run_eval.py [--base-url http://127.0.0.1:8080/v1] [--model coder]
                       [--cases eval_cases.jsonl] [--out results.json]
                       [--max-tokens 1024]
"""

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
RESULTS_DIR = os.path.join(ROOT, "fine_tuning", "eval_results")


def chat(base_url, model, prompt, max_tokens, no_think=False):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.2,
    }
    if no_think:
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)["choices"][0]["message"]["content"]


def extract_code(text, lang):
    blocks = re.findall(
        r"```" + lang + r"\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE
    )
    if not blocks:
        blocks = re.findall(r"```\s*\n(.*?)```", text, re.DOTALL)
    if not blocks:
        # fall back to raw text if it looks like code
        return text
    return max(blocks, key=len)


def run_code_exec(check, response):
    code = extract_code(response, check.get("extract", "python"))
    setup = check.get("setup", "")
    test = check.get("test", "")
    ns = {}
    try:
        if setup:
            exec(setup, ns)
        exec(code, ns)
        exec(test, ns)
        return True, "pass"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def check_response(check, response):
    t = check["type"]
    if t == "code_exec":
        return run_code_exec(check, response)
    low = response.lower()
    if t == "contains":
        allok = all(s.lower() in low for s in check.get("all", []))
        anyok = (not check.get("any")) or any(s.lower() in low for s in check["any"])
        forb = any(s.lower() in low for s in check.get("forbidden", []))
        ok = allok and anyok and not forb
        return ok, "text-match"
    if t == "regex":
        return bool(re.search(check["pattern"], response, re.DOTALL)), "regex"
    return False, f"unknown check type {t}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--model", default="coder")
    ap.add_argument("--cases", default=os.path.join(HERE, "eval_cases.jsonl"))
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument(
        "--no-think",
        action="store_true",
        help="disable reasoning/thinking output (Qwen3.x style models)",
    )
    ap.add_argument("--label", default=None, help="run label, e.g. base or lora-v1")
    args = ap.parse_args()

    cases = [json.loads(l) for l in open(args.cases, encoding="utf-8") if l.strip()]
    label = args.label or args.model
    results = []
    passed = 0
    for c in cases:
        try:
            resp = chat(
                args.base_url, args.model, c["prompt"], args.max_tokens, args.no_think
            )
            ok, detail = check_response(c["check"], resp)
        except Exception as e:
            resp, ok, detail = "", False, f"request error: {e}"
        results.append(
            {
                "id": c["id"],
                "category": c["category"],
                "pass": ok,
                "detail": detail,
                "response": resp[:4000],
            }
        )
        passed += ok
        print(f"[{'PASS' if ok else 'FAIL'}] {c['id']} ({c['category']}) {detail}")

    summary = {
        "label": label,
        "model": args.model,
        "base_url": args.base_url,
        "timestamp": datetime.now(UTC).isoformat(),
        "total": len(cases),
        "passed": passed,
        "score": round(passed / len(cases), 3) if cases else 0,
        "by_category": {},
    }
    for c, r in zip(cases, results):
        cat = c["category"]
        summary["by_category"].setdefault(cat, [0, 0])
        summary["by_category"][cat][0] += r["pass"]
        summary["by_category"][cat][1] += 1

    os.makedirs(RESULTS_DIR, exist_ok=True)
    out = args.label and os.path.join(RESULTS_DIR, f"{label}.json") or None
    if not out:
        out = os.path.join(
            RESULTS_DIR, datetime.now().strftime("eval-%Y%m%d-%H%M%S.json")
        )
    payload = {"summary": summary, "results": results}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"\nScore: {passed}/{len(cases)} = {summary['score']:.0%}  ->  {out}")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
