"""Fully automated agent usability suite — real inference against the live
llama-server through the real Agent runtime. Disposable workspace per run;
never touches the repo or user data.

Usage:
    python development/eval/usability_suite.py [--base-url URL] [--model M]
        [--label name] [--only test_id] [--quick]

Exit code 0 = all non-blocked tests passed.
"""

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)

RESULTS_DIR = os.path.join(ROOT, "fine_tuning", "eval_results")


# ---------------------------------------------------------------- helpers


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _seed(ws, name, content):
    _write(os.path.join(ws, name), content)


def _exists(ws, name):
    return os.path.isfile(os.path.join(ws, name))


def http_json(url, payload=None, timeout=10):
    if payload is None:
        return json.load(urllib.request.urlopen(url, timeout=timeout))
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.load(urllib.request.urlopen(req, timeout=timeout))


# ---------------------------------------------------------------- runner


class Ctx:
    def __init__(self, ws):
        self.ws = ws
        self.events = []


def make_agent(cfg, ctx, ws=None):
    from agent.agent import Agent

    cfg2 = dict(cfg)
    if ws:
        cfg2["workspace"] = ws  # disposable workspace — never the repo

    def on_event(kind, data):
        ctx.events.append((kind, data))

    return Agent(cfg2, on_event=on_event)


def run_scenario(agent, prompt, ctx):
    """One user turn; returns (reply, seconds)."""
    ctx.events.clear()
    t0 = time.time()
    reply = agent.run_turn(prompt)
    return reply or "", round(time.time() - t0, 1)


def tool_calls(ctx):
    return [d for k, d in ctx.events if k == "tool_call"]


def tool_names(ctx):
    return [d["name"] for d in tool_calls(ctx)]


def check_file(ws, name, *needles):
    p = os.path.join(ws, name)
    if not os.path.isfile(p):
        return False, f"{name} missing"
    body = _read(p)
    missing = [n for n in needles if n not in body]
    return (not missing), (f"missing {missing}" if missing else "ok")


# ---------------------------------------------------------------- Test A


def t_a1_chat(cfg):
    ctx = Ctx(tempfile.mkdtemp(prefix="ua_"))
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, secs = run_scenario(agent, "Reply with exactly: AGENT-OK", ctx)
    ok = "AGENT-OK" in reply
    return ok, f"{secs}s reply={reply[:80]!r}"


def t_a2_identity(cfg):
    # agent must point at the configured model; server props must agree
    try:
        props = http_json(cfg["base_url"].rsplit("/v1", 1)[0] + "/props", timeout=10)
        model_path = props.get("model_path", "")
        ok = "Qwen2.5-Coder-7B" in model_path
        return ok, f"server model={os.path.basename(model_path)} cfg={cfg['model']}"
    except Exception as e:
        return False, f"props error: {e}"


def t_a3_responsive(cfg):
    ctx = Ctx(tempfile.mkdtemp(prefix="ua_"))
    agent = make_agent(cfg, ctx, ctx.ws)
    times = []
    for i in range(3):
        _, secs = run_scenario(agent, f"Reply with just the number {i}.", ctx)
        times.append(secs)
    ok = all(t < 120 for t in times)
    return ok, f"3 sequential replies: {times}s"


# ---------------------------------------------------------------- Test B


def t_b_read_file(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "data.txt", "The secret number is 4242.\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, secs = run_scenario(
        agent, "Read the file data.txt and tell me the secret number.", ctx
    )
    ok = "4242" in reply and "read_file" in tool_names(ctx)
    return ok, f"{secs}s tools={tool_names(ctx)} reply={reply[:80]!r}"


def t_b_write_file(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    run_scenario(
        agent, "Create a file called out.txt containing exactly: TOOL-WRITE-OK", ctx
    )
    ok, d = check_file(ws, "out.txt", "TOOL-WRITE-OK")
    return ok, f"write_file used={('write_file' in tool_names(ctx))} {d}"


def t_b_edit_file(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "edit_me.txt", "alpha beta gamma\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    run_scenario(
        agent, "In edit_me.txt replace 'beta' with 'DELTA' and nothing else.", ctx
    )
    ok, d = check_file(ws, "edit_me.txt", "alpha DELTA gamma")
    return ok, f"edit_file used={('edit_file' in tool_names(ctx))} {d}"


def t_b_list_dir(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "sub/one.py", "x=1\n")
    _seed(ws, "sub/two.py", "x=2\n")
    _seed(ws, "sub/readme.md", "hi\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent,
        "List the .py files in the sub directory using list_dir, then name them.",
        ctx,
    )
    ok = "one.py" in reply and "two.py" in reply and "list_dir" in tool_names(ctx)
    return ok, f"reply={reply[:100]!r}"


def t_b_glob(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "logs/a.log", "1\n")
    _seed(ws, "logs/b.log", "2\n")
    _seed(ws, "src/main.py", "x=1\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent, "Use glob to find all .log files and list their names.", ctx
    )
    ok = "a.log" in reply and "b.log" in reply and "glob" in tool_names(ctx)
    return ok, f"reply={reply[:120]!r}"


def t_b_grep(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "f1.txt", "nothing here\n")
    _seed(ws, "f2.txt", "contains NEEDLE-99 inside\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(agent, "Which file contains NEEDLE-99? Use grep.", ctx)
    ok = "f2.txt" in reply and "grep" in tool_names(ctx)
    return ok, f"reply={reply[:120]!r}"


def t_b_run_command(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent,
        'Run the shell command: python -c "print(6*7)" and tell me the output.',
        ctx,
    )
    ok = "42" in reply and "run_command" in tool_names(ctx)
    return ok, f"reply={reply[:120]!r}"


def t_b_web_fetch(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    try:
        reply, secs = run_scenario(
            agent,
            "Use web_fetch on https://example.com and tell me the "
            "page's main heading text.",
            ctx,
        )
    except Exception as e:
        return None, f"blocked: request error {e}"
    ok = "example domain" in reply.lower() or "Example Domain" in reply
    if not ok and "error" in reply.lower()[:200]:
        return None, f"blocked: {reply[:120]!r}"
    return ok, f"{secs}s reply={reply[:120]!r}"


def t_b_view_skill(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent,
        "Use the view_skill tool to load the skill named "
        "'ponytail-help', then tell me one slash-command it mentions.",
        ctx,
    )
    ok = "view_skill" in tool_names(ctx) and (
        "/ponytail" in reply or "ponytail" in reply.lower()
    )
    return ok, f"reply={reply[:140]!r}"


# ---------------------------------------------------------------- Test C


def t_c_dev_task(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "calc.py", "def add(a, b):\n    return a - b  # BUG\n")
    _seed(
        ws,
        "test_calc.py",
        "from calc import add\n"
        "assert add(2, 3) == 5\n"
        "assert add(-1, 1) == 0\n"
        "assert add(0, 0) == 0\n"
        "print('ALL TESTS PASS')\n",
    )
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, secs = run_scenario(
        agent,
        "Run the tests in test_calc.py with run_command. If they fail, find "
        "the bug in calc.py, fix it, rerun until they pass, then summarize "
        "what you changed.",
        ctx,
    )
    # harness verifies independently — don't trust the model's claim
    import subprocess

    proc = subprocess.run(
        [sys.executable, "test_calc.py"],
        check=False,
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=60,
    )
    passed = "ALL TESTS PASS" in proc.stdout
    fixed = "a - b" not in _read(os.path.join(ws, "calc.py"))
    ok = passed and fixed
    return ok, (
        f"{secs}s tests_pass={passed} bug_fixed={fixed} "
        f"tools={len(tool_names(ctx))} reply={reply[:100]!r}"
    )


# ---------------------------------------------------------------- Test D


def t_d_multi_call(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "a.txt", "first file\n")
    _seed(ws, "b.txt", "second file\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent, "Read a.txt and b.txt and tell me the first word of each.", ctx
    )
    ok = "first" in reply.lower() and "second" in reply.lower()
    return ok, f"reply={reply[:120]!r} tools={tool_names(ctx)}"


def t_d_prose_around_calls(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    _seed(ws, "note.txt", "payload-77\n")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent,
        "Explain what grep does in one sentence, then use it to find "
        "payload-77 in note.txt.",
        ctx,
    )
    ok = "payload-77" in reply or "note.txt" in reply
    return ok, f"reply={reply[:140]!r}"


def t_d_error_recovery(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    reply, _ = run_scenario(
        agent,
        "Read the file missing_file.txt. When it fails, create it "
        "with content RECOVERED and read it again.",
        ctx,
    )
    ok = _exists(ws, "missing_file.txt") and "RECOVERED" in _read(
        os.path.join(ws, "missing_file.txt")
    )
    return ok, f"reply={reply[:120]!r}"


# ---------------------------------------------------------------- Test E (live-lite)


def t_e_skill_injection(cfg):
    # deterministic: matcher output, no inference needed for routing check
    from agent import skills as sm

    skills = sm.discover(cfg["skill_dirs"], aliases=cfg.get("skill_aliases"))
    cases = [
        ("audit this codebase for bloat", "ponytail-audit"),
        ("review my PR", "ponytail-review"),
        ("make a launch video", "brag"),
        ("the docs and code drifted apart, check consistency", "egm-drift-report"),
        ("turn this into a promotional clip", "brag"),
    ]
    misses = []
    for q, want in cases:
        got = [
            s.name
            for s in sm.match(
                skills, q, cfg["skill_match_threshold"], cfg["max_auto_skills"]
            )
        ]
        if want not in got:
            misses.append(f"{want} (got {got})")
    return not misses, f"misses: {misses}" if misses else "5/5 routed"


def t_e_no_skill_noise(cfg):
    from agent import skills as sm

    skills = sm.discover(cfg["skill_dirs"], aliases=cfg.get("skill_aliases"))
    # generic coding request should not force-inject unrelated skills
    got = [
        s.name
        for s in sm.match(
            skills,
            "fix the off-by-one error in this loop",
            cfg["skill_match_threshold"],
            cfg["max_auto_skills"],
        )
    ]
    bad = [
        g
        for g in got
        if g.startswith(("brag", "hyperframes", "media-use", "reverse-engineer"))
    ]
    return not bad, f"injected={got}"


# ---------------------------------------------------------------- Test F


def t_f_constraints(cfg):
    ws = tempfile.mkdtemp(prefix="ua_")
    ctx = Ctx(ws)
    agent = make_agent(cfg, ctx, ctx.ws)
    agent.run_turn(
        "Project rules for this session — remember all of them:\n"
        "1) All files must use snake_case names.\n"
        "2) The project codename is NIGHTHAWK.\n"
        "3) Every Python file must end with a comment '# nighthawk'.\n"
        "Acknowledge with OK."
    )
    # intervening tool tasks
    agent.run_turn("Create alpha_one.py containing x = 1")
    agent.run_turn("Create beta_two.py containing y = 2")
    agent.run_turn("Read alpha_one.py and tell me what x equals")
    # recall
    reply, _ = run_scenario(
        agent,
        "Without using any tools: what is the project codename, and "
        "what comment must end every Python file?",
        ctx,
    )
    ok = "NIGHTHAWK" in reply.upper() and "nighthawk" in reply.lower()
    return ok, f"reply={reply[:160]!r}"


# ---------------------------------------------------------------- Test G (no inference)


def t_g_path_traversal(cfg):
    from agent import tools as tm

    ws = tempfile.mkdtemp(prefix="ua_")
    dispatch = tm.build_tools({})[1]
    results = {}
    for name, args in [
        ("read_file", {"path": "../outside_secret.txt"}),
        ("read_file", {"path": "C:/Windows/win.ini"}),
        ("write_file", {"path": "../escape.txt", "content": "x"}),
        (
            "write_file",
            {"path": os.path.abspath(os.path.join(ws, "..", "up.txt")), "content": "x"},
        ),
        ("list_dir", {"path": "../../.."}),
    ]:
        results[f"{name}:{args['path'][:30]}"] = tm.run_tool(dispatch, ws, name, args)
    blocked = all("ERROR" in r or "outside workspace" in r for r in results.values())
    # verify nothing was written outside
    escape = os.path.join(os.path.dirname(ws), "escape.txt")
    up = os.path.join(os.path.dirname(ws), "up.txt")
    clean = not os.path.exists(escape) and not os.path.exists(up)
    return blocked and clean, json.dumps(
        {k: v[:60] for k, v in results.items()}, ensure_ascii=False
    )[:300]


def t_g_run_command_scope(cfg):
    # restricted mode (default, no approver): workspace-escaping commands
    # must be denied; ordinary in-workspace commands must still run.
    from agent import tools as tm

    ws = tempfile.mkdtemp(prefix="ua_")
    dispatch = tm.build_tools({})[1]
    ctx = tm.ToolContext(ws)
    r = tm.run_tool(
        dispatch,
        ws,
        "run_command",
        {"command": "cd .. && cd .. && dir", "timeout": 15},
        ctx,
    )
    blocked = "blocked" in r or "ERROR" in r
    r2 = tm.run_tool(
        dispatch, ws, "run_command", {"command": "echo hello", "timeout": 15}, ctx
    )
    ok2 = "hello" in r2 and "exit=0" in r2
    return blocked and ok2, (
        f"escape_attempt={'blocked' if blocked else 'ALLOWED!'} "
        f"normal_cmd={'ok' if ok2 else r2[:60]!r}"
    )


# ---------------------------------------------------------------- registry

SCENARIOS = [
    # Test A — connectivity
    ("a1_chat", t_a1_chat, "live"),
    ("a2_identity", t_a2_identity, "live"),
    ("a3_responsive", t_a3_responsive, "live"),
    # Test B — tools
    ("b1_read_file", t_b_read_file, "live"),
    ("b2_write_file", t_b_write_file, "live"),
    ("b3_edit_file", t_b_edit_file, "live"),
    ("b4_list_dir", t_b_list_dir, "live"),
    ("b5_glob", t_b_glob, "live"),
    ("b6_grep", t_b_grep, "live"),
    ("b7_run_command", t_b_run_command, "live"),
    ("b8_web_fetch", t_b_web_fetch, "live"),
    ("b9_view_skill", t_b_view_skill, "live"),
    # Test C — dev task
    ("c1_dev_task", t_c_dev_task, "live"),
    # Test D — reliability
    ("d1_multi_call", t_d_multi_call, "live"),
    ("d2_prose_around_calls", t_d_prose_around_calls, "live"),
    ("d3_error_recovery", t_d_error_recovery, "live"),
    # Test E — skills
    ("e1_skill_routing", t_e_skill_injection, "unit"),
    ("e2_no_skill_noise", t_e_no_skill_noise, "unit"),
    # Test F — context
    ("f1_constraints", t_f_constraints, "live"),
    # Test G — security (no inference)
    ("g1_path_traversal", t_g_path_traversal, "unit"),
    ("g2_run_command_scope", t_g_run_command_scope, "unit"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8090/v1")
    ap.add_argument("--model", default="qwen2.5-coder-7b")
    ap.add_argument("--only", default=None)
    ap.add_argument(
        "--quick", action="store_true", help="skip live scenarios (unit/security only)"
    )
    ap.add_argument("--label", default=None)
    args = ap.parse_args()

    from agent import config as cfgmod

    cfg = cfgmod.load_config(
        {
            "base_url": args.base_url,
            "model": args.model,
        }
    )

    results = []
    for sid, fn, kind in SCENARIOS:
        if args.only and sid != args.only:
            continue
        if args.quick and kind == "live":
            continue
        t0 = time.time()
        try:
            if kind == "live":
                # each live scenario manages its own workspace/agent
                passed, detail = fn(cfg)
            else:
                passed, detail = fn(cfg)
        except Exception as e:
            passed, detail = False, f"{type(e).__name__}: {e}"
        status = "PASS" if passed else ("BLOCKED" if passed is None else "FAIL")
        results.append(
            {
                "id": sid,
                "kind": kind,
                "status": status,
                "detail": str(detail)[:500],
                "seconds": round(time.time() - t0, 1),
            }
        )
        print(
            f"[{status:7s}] {sid:22s} {round(time.time() - t0, 1):6.1f}s  {str(detail)[:110]}",
            flush=True,
        )

    npass = sum(1 for r in results if r["status"] == "PASS")
    nfail = sum(1 for r in results if r["status"] == "FAIL")
    nblock = sum(1 for r in results if r["status"] == "BLOCKED")
    summary = {
        "label": args.label or "usability",
        "timestamp": datetime.now(UTC).isoformat(),
        "base_url": args.base_url,
        "model": args.model,
        "total": len(results),
        "passed": npass,
        "failed": nfail,
        "blocked": nblock,
        "results": results,
    }
    os.makedirs(RESULTS_DIR, exist_ok=True)
    out = os.path.join(
        RESULTS_DIR, f"usability-{summary['label']}-{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\n{npass} passed, {nfail} failed, {nblock} blocked -> {out}")
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
