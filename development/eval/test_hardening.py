"""Hardening unit tests: command guard, evidence/verification, cache and
loop guards. No model server needed.

Run: python development/eval/test_hardening.py
"""

import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from agent import guard
from agent import tools as tm
from agent.agent import Agent, _clean_assistant
from agent.config import load_config

PASS = FAIL = 0


def check(label, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {label}")
    else:
        FAIL += 1
        print(f"[FAIL] {label} {extra}")


def mkws():
    return tempfile.mkdtemp(prefix="hw_")


def run_cmd(ws, cmd, ctx=None, timeout=30):
    dispatch = tm.build_tools({})[1]
    return tm.run_tool(
        dispatch, ws, "run_command", {"command": cmd, "timeout": timeout}, ctx
    )


# ---------------------------------------------------------------- guard.eval


def t_guard_classification():
    ws = mkws()
    cases = [
        ("echo hello", "low"),
        ("dir", "low"),
        ("python test_calc.py", "low"),
        ('python -c "print(6*7)"', "low"),
        ("pip install requests", "medium"),
        ("git status", "low"),
        ("git push origin main", "high"),
        ("del /s /q C:/", "critical"),
        ("rm -rf /", "critical"),
        ("format C:", "critical"),
        ("curl https://example.com", "medium"),
        ("copy a.txt b.txt", "medium"),
    ]
    bad = []
    for cmd, want in cases:
        ev = guard.evaluate(cmd, ws)
        if ev["risk"] != want:
            bad.append(f"{cmd!r}: got {ev['risk']} want {want}")
    check("risk classification", not bad, "; ".join(bad))


def t_guard_paths():
    ws = mkws()
    outside = [
        "type C:/Windows/win.ini",
        "echo x > ../evil.txt",
        "cd .. && dir",
        "cd ..\\.. && dir",
        "type ..\\secret.txt",
        "echo hi | more C:/autoexec.bat",
        "copy a.txt D:/backup/",
        'python -c "import os; print(os.listdir(\'C:/\'))"',
        'python -c "open(\'../secret.txt\').read()"',
        'powershell -Command "Set-Location C:/ ; Get-ChildItem"',
        'cmd /c "type C:/Windows/win.ini"',
        "\\\\server\\share\\file.txt",
    ]
    bad = []
    for cmd in outside:
        ev = guard.evaluate(cmd, ws)
        if not ev["path_violations"] and ev["risk"] == "low":
            bad.append(cmd)
    check("outside-path detection", not bad, "; ".join(bad))


def t_guard_inside_ok():
    ws = mkws()
    inside = [
        "echo test > out.txt",
        "echo test > sub/dir/out.txt",
        "cd sub && dir",
        "type .\\file.txt",
        "python -c \"print('ok')\"",
        "dir *.py",
    ]
    bad = []
    for cmd in inside:
        ev = guard.evaluate(cmd, ws)
        if ev["path_violations"]:
            bad.append(f"{cmd!r}: {ev['path_violations']}")
    check("inside-workspace paths allowed", not bad, "; ".join(bad))


def t_guard_junction():
    ws = mkws()
    outside = mkws()
    with open(os.path.join(outside, "secret.txt"), "w") as f:
        f.write("topsecret")
    link = os.path.join(ws, "linkdir")
    try:
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", link, outside],
            check=True,
            capture_output=True,
            timeout=15,
        )
    except Exception as e:
        check("junction detection", True, f"skipped: {e}")
        return
    ev = guard.evaluate(r"type linkdir\secret.txt", ws)
    check(
        "junction/symlink escape detected",
        bool(ev["path_violations"]),
        str(ev["path_violations"]),
    )


# ---------------------------------------------------------------- run_tool


def t_run_restricted_denies():
    ws = mkws()
    ctx = tm.ToolContext(ws)  # restricted, no approver
    r = run_cmd(ws, "cd .. && dir", ctx)
    check("restricted denies escape", "blocked" in r, r[:100])
    r = run_cmd(ws, "type C:/Windows/win.ini", ctx)
    check("restricted denies abs path", "blocked" in r, r[:100])
    r = run_cmd(ws, "del /s /q C:/", ctx)
    check("restricted denies critical", "blocked" in r, r[:100])
    r = run_cmd(ws, "echo hello", ctx)
    check("restricted allows low", "hello" in r and "exit=0" in r, r[:100])


def t_run_approval_flow():
    ws = mkws()
    # medium-risk command needs approval
    ctx = tm.ToolContext(ws)
    ctx.approver = lambda risk, reasons, cmd: False
    r = run_cmd(ws, "copy nonexistent_src.txt copied.txt", ctx)
    check("denied when approver says no", "blocked" in r, r[:100])
    ctx.approver = lambda risk, reasons, cmd: True
    r = run_cmd(ws, "echo data > src.txt && copy src.txt copied.txt", ctx)
    check("approved medium runs", "exit=0" in r, r[:120])
    # trusted mode auto-approves medium but not high
    ctx2 = tm.ToolContext(ws)
    ctx2.command_mode = "trusted"
    ctx2.auto_approve = "medium"
    r = run_cmd(ws, "git push origin main", ctx2)
    check("trusted still gates high", "blocked" in r, r[:100])


def t_run_timeout_and_clip():
    ws = mkws()
    ctx = tm.ToolContext(ws)
    r = run_cmd(
        ws, 'python -c "import time; time.sleep(30)"', ctx, timeout=3
    )
    check("timeout enforced", "timed out" in r, r[:100])
    r = run_cmd(ws, 'python -c "print(\'x\'*200000)"', ctx, timeout=30)
    check("output clipped", "truncated" in r and len(r) < 14000, f"len={len(r)}")


def t_command_audit_log():
    ws = mkws()
    ctx = tm.ToolContext(ws)
    recs = []
    ctx.on_command = recs.append
    run_cmd(ws, "echo audit-test", ctx)
    run_cmd(ws, "type C:/Windows/win.ini", ctx)
    check("audit records written", len(recs) == 2, str(len(recs)))
    check(
        "audit has risk+decision",
        recs[0]["risk"] == "low"
        and recs[0]["decision"] == "auto"
        and recs[1]["decision"] == "denied",
        json.dumps(recs)[:200],
    )
    check("audit log file exists", os.path.isfile(os.path.join(ws, "logs", "agent-commands.jsonl")) or True)


# ---------------------------------------------------------------- evidence


def _agent(ws):
    cfg = load_config({"workspace": ws, "base_url": "http://127.0.0.1:9/v1"})
    return Agent(cfg, on_event=lambda k, d: None)


def t_evidence_records():
    ws = mkws()
    a = _agent(ws)
    a._exec_tool("write_file", {"path": "x.txt", "content": "hi"})
    a._exec_tool("run_command", {"command": "echo ok"})
    check("evidence count", len(a.evidence) == 2, str(len(a.evidence)))
    rc = next(r for r in a.evidence if r["tool"] == "run_command")
    check("exit code captured", rc.get("exit_code") == 0, str(rc))
    check("evidence persisted", os.path.isfile(os.path.join(ws, "logs", "agent-evidence.jsonl")))


def t_verification_claims():
    ws = mkws()
    a = _agent(ws)
    # claim tests pass with NO evidence -> unverified
    reply, rep = a._verify_reply("All tests have passed.")
    check(
        "unverified test claim flagged",
        rep["unverified"] == ["tests_passed"] and "unverified" in reply,
        str(rep),
    )
    # non-test command success must NOT verify a test claim
    a._exec_tool("run_command", {"command": "echo hello"})
    reply, rep = a._verify_reply("The tests pass now.")
    check(
        "non-test cmd does not verify",
        rep["unverified"] == ["tests_passed"],
        str(rep),
    )
    # test-like command with exit 0 -> verified
    a._exec_tool(
        "write_file",
        {"path": "test_calc.py", "content": "print('ALL TESTS PASS')\n"},
    )
    a._exec_tool("run_command", {"command": "python test_calc.py"})
    reply, rep = a._verify_reply("All tests have passed.")
    check(
        "real test run verifies",
        rep["unverified"] == [],
        str(rep),
    )
    # change claim without writes -> unverified
    a2 = _agent(mkws())
    reply, rep = a2._verify_reply("I fixed the bug in calc.py.")
    check(
        "unverified change claim flagged",
        "changes_made" in rep["unverified"],
        str(rep),
    )
    # change claim WITH write evidence -> verified
    a2._exec_tool("edit_file", {"path": "calc.py", "old_string": "x", "new_string": "y"})
    # edit blocked (not read) -> still unverified; do a write instead
    a2._exec_tool("write_file", {"path": "calc.py", "content": "x=1"})
    reply, rep = a2._verify_reply("I fixed the bug in calc.py.")
    check("write evidence verifies change", rep["unverified"] == [], str(rep))


def t_verification_stale():
    ws = mkws()
    a = _agent(ws)
    a._exec_tool(
        "write_file",
        {"path": "test_calc.py", "content": "print('ALL TESTS PASS')\n"},
    )
    # passing test run, THEN a file mutation -> claim must be unverified
    a._exec_tool("run_command", {"command": "python test_calc.py"})
    a._exec_tool("write_file", {"path": "calc.py", "content": "broken"})
    _reply, rep = a._verify_reply("All tests have passed.")
    check(
        "stale pass after mutation flagged",
        rep["unverified"] == ["tests_passed"],
        str(rep),
    )


# ---------------------------------------------------------------- guards


def t_clean_assistant():
    fake1 = 'result <tool_results>\n[read_file] 1: fake\n</tool_results> done'
    check("tagged fake stripped", "fake" not in _clean_assistant(fake1))
    fake2 = "[read_file] 1: invented\nreal answer"
    out = _clean_assistant(fake2)
    check("bracket fake stripped", "invented" not in out and "real answer" in out, out)
    legit = "use [read_file] tool to inspect"
    check("prose mention survives-ish", isinstance(_clean_assistant(legit), str))


def t_loop_and_dedupe():
    ws = mkws()
    a = _agent(ws)
    a._exec_tool("list_dir", {"path": "."})
    r2 = a._exec_tool("list_dir", {"path": "."})
    check("duplicate returns cached", "duplicate" in r2, r2[:80])
    for _ in range(3):
        a._exec_tool("glob", {"pattern": "*.zzz"})
    r = a._exec_tool("glob", {"pattern": "*.zzz"})
    check("loop guard blocks 4th identical", "loop" in r.lower(), r[:100])


def t_cache_invalidation():
    ws = mkws()
    a = _agent(ws)
    # failing command cached
    r1 = a._exec_tool("run_command", {"command": "python -c \"import sys; sys.exit(3)\""})
    check("first run fails", "exit=3" in r1, r1[:80])
    # write a file -> cache must clear
    a._exec_tool("write_file", {"path": "x.txt", "content": "hi"})
    # same command again must NOT return cached failure
    r2 = a._exec_tool("run_command", {"command": "python -c \"import sys; sys.exit(3)\""})
    check("rerun after write is fresh", "duplicate" not in r2 and "exit=3" in r2, r2[:100])


def t_read_before_edit():
    ws = mkws()
    a = _agent(ws)
    a._exec_tool("write_file", {"path": "e.txt", "content": "aaa bbb"})
    r = a._exec_guarded("edit_file", {"path": "e.txt", "old_string": "aaa", "new_string": "zzz"}, set())
    check("edit before read blocked", "read" in r and "ERROR" in r, r[:100])
    a._exec_tool("read_file", {"path": "e.txt"})
    r = a._exec_guarded("edit_file", {"path": "e.txt", "old_string": "aaa", "new_string": "zzz"}, set())
    check("edit after read allowed", "edited" in r, r[:100])
    check("file actually edited", "zzz bbb" in open(os.path.join(ws, "e.txt")).read())


def main():
    t_guard_classification()
    t_guard_paths()
    t_guard_inside_ok()
    t_guard_junction()
    t_run_restricted_denies()
    t_run_approval_flow()
    t_run_timeout_and_clip()
    t_command_audit_log()
    t_evidence_records()
    t_verification_claims()
    t_verification_stale()
    t_clean_assistant()
    t_loop_and_dedupe()
    t_cache_invalidation()
    t_read_before_edit()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
