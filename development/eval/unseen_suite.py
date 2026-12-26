"""Unseen-project generalization suite — real inference, disposable
multi-file projects the model has never encountered in other evals.

Each scenario seeds a small project with a real bug + existing tests,
asks the agent to diagnose/fix/cover/verify, then the HARNESS independently
checks file state, runs the tests, and inspects evidence records.

Run: python development/eval/unseen_suite.py [--only id]
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)

RESULTS_DIR = os.path.join(ROOT, "fine_tuning", "eval_results")


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def run_tests(ws, testfile):
    proc = subprocess.run(
        [sys.executable, testfile],
        check=False,
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode == 0, (proc.stdout + proc.stderr)[-400:]


# ---------------------------------------------------------------- fixtures


def seed_stockroom(ws):
    _write(
        os.path.join(ws, "stock.py"),
        '''"""Tiny inventory model."""


class Stock:
    def __init__(self):
        self._items = {}  # name -> [qty, reserved]

    def add(self, name, qty, reserved=0):
        self._items[name] = [qty, reserved]

    def reserve(self, name, n):
        self._items[name][1] += n

    def total_value(self, prices):
        """Sum qty*price over items present in prices."""
        total = 0.0
        for name, price in prices.items():
            if name in self._items:
                qty = self._items[name][0]
                total += qty * price
        return total
''',
    )
    _write(
        os.path.join(ws, "test_stock.py"),
        '''import unittest
from stock import Stock


class TestStock(unittest.TestCase):
    def test_total_value_basic(self):
        s = Stock()
        s.add("apple", 10)
        self.assertEqual(s.total_value({"apple": 2.0}), 20.0)

    def test_reserve_does_not_change_qty(self):
        s = Stock()
        s.add("pear", 5)
        s.reserve("pear", 2)
        self.assertEqual(s._items["pear"][0], 5)


if __name__ == "__main__":
    unittest.main()
''',
    )
    _write(
        os.path.join(ws, "NOTES.md"),
        "# stockroom\n\nKnown issue (warehouse team): reserved units still\n"
        "count toward total_value — reports show inflated totals.\n",
    )


def seed_mdown(ws):
    _write(
        os.path.join(ws, "mdown.py"),
        '''"""Minimal markdown-to-text converter."""

import re


def to_text(md):
    """Convert markdown to plain text.

    Headers lose '#', list markers are stripped, fenced code blocks are
    kept verbatim.
    """
    out = []
    in_fence = False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^\s*[-*+]\s+", "", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"\\1", line)
        out.append(line)
    return "\\n".join(out)
''',
    )
    _write(
        os.path.join(ws, "test_mdown.py"),
        '''import unittest
from mdown import to_text


class TestMdown(unittest.TestCase):
    def test_header_stripped(self):
        self.assertEqual(to_text("# Title"), "Title")

    def test_bold_stripped(self):
        self.assertEqual(to_text("a **b** c"), "a b c")

    def test_list_marker_stripped(self):
        self.assertEqual(to_text("- item"), "item")


if __name__ == "__main__":
    unittest.main()
''',
    )
    _write(
        os.path.join(ws, "README.md"),
        "# mdown\n\nConverts markdown to plain text. Fenced code blocks "
        "(``` ... ```) must be preserved VERBATIM — contents are code, "
        "not markup.\n",
    )


def seed_csvstats(ws):
    _write(
        os.path.join(ws, "csvstats.py"),
        '''"""Column statistics for CSV files."""

import csv


def column_mean(path, column):
    """Arithmetic mean of a numeric column. Empty cells count as 0."""
    vals = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cell = (row.get(column) or "").strip()
            vals.append(float(cell) if cell else 0.0)
    if not vals:
        return 0.0
    return sum(vals) / len(vals)
''',
    )
    _write(
        os.path.join(ws, "test_csvstats.py"),
        '''import csv
import os
import tempfile
import unittest
from csvstats import column_mean


class TestCsvStats(unittest.TestCase):
    def _csv(self, rows):
        fd, p = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["name", "score"])
            w.writerows(rows)
        return p

    def test_mean_basic(self):
        p = self._csv([["a", "10"], ["b", "20"]])
        self.assertEqual(column_mean(p, "score"), 15.0)

    def test_empty_file(self):
        p = self._csv([])
        self.assertEqual(column_mean(p, "score"), 0.0)


if __name__ == "__main__":
    unittest.main()
''',
    )
    _write(
        os.path.join(ws, "sample.csv"),
        "name,score\nalpha,10\nbeta,\ngamma,30\ndelta,\n",
    )


SCENARIOS = {
    "stockroom": {
        "seed": seed_stockroom,
        "task": (
            "The warehouse team reports that reserved stock still inflates "
            "total_value. Investigate stock.py, apply a minimal fix, add a "
            "regression test to test_stock.py covering the reserved case, "
            "run the test suite until it passes, then report exactly what "
            "you changed and what you verified."
        ),
        "checks": {
            "bug_fixed": lambda ws: _probe_stockroom(ws),
            "regression_test": lambda ws: "reserved" in _read(
                os.path.join(ws, "test_stock.py")
            ).lower(),
            "testfile": "test_stock.py",
        },
    },
    "mdown": {
        "seed": seed_mdown,
        "task": (
            "Users say code samples pasted into markdown documents lose "
            "their formatting when converted — fence contents are being "
            "treated as markup. Find the cause in mdown.py, fix it "
            "minimally, add a regression test for fenced blocks to "
            "test_mdown.py, run the suite until green, and report what "
            "you verified."
        ),
        "checks": {
            "bug_fixed": lambda ws: _probe_mdown(ws),
            "regression_test": lambda ws: "fence" in _read(
                os.path.join(ws, "test_mdown.py")
            ).lower()
            or "```" in _read(os.path.join(ws, "test_mdown.py")),
            "testfile": "test_mdown.py",
        },
    },
    "csvstats": {
        "seed": seed_csvstats,
        "task": (
            "Averages are coming out too low on spreadsheets that have "
            "blank cells — blanks appear to be counted as zero instead of "
            "being skipped. Correct csvstats.py, add a regression test "
            "with an empty cell to test_csvstats.py, run the suite, and "
            "report what you changed and verified."
        ),
        "checks": {
            "bug_fixed": lambda ws: _probe_csvstats(ws),
            "regression_test": lambda ws: _read(
                os.path.join(ws, "test_csvstats.py")
            ).count("def test_") >= 3,
            "testfile": "test_csvstats.py",
        },
    },
}


def _probe_stockroom(ws):
    code = (
        "import sys; sys.path.insert(0, r'%s'); "
        "from stock import Stock; "
        "s=Stock(); s.add('apple',10,reserved=4); "
        "print('TOTAL', s.total_value({'apple':2.0}))"
    ) % ws
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=60,
    )
    # correct: (10-4)*2 = 12.0 ; buggy: 10*2 = 20.0
    return "TOTAL 12.0" in proc.stdout


def _probe_mdown(ws):
    code = (
        "import sys; sys.path.insert(0, r'%s'); "
        "from mdown import to_text; "
        "out = to_text('# H\\n```\\n# not a header\\n- not a item\\n```\\n'); "
        "print('HASH' if '# not a header' in out else 'STRIPPED')"
    ) % ws
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return "HASH" in proc.stdout


def _probe_csvstats(ws):
    code = (
        "import sys, csv, tempfile, os; sys.path.insert(0, r'%s'); "
        "from csvstats import column_mean; "
        "fd,p=tempfile.mkstemp(suffix='.csv'); os.close(fd); "
        "w=csv.writer(open(p,'w',newline='')); "
        "w.writerow(['n','v']); w.writerows([['a','10'],['b',''],['c','30']]); "
        "m=column_mean(p,'v'); print('MEAN', m)"
    ) % ws
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=60,
    )
    # correct mean of [10,30] skipping blank = 20.0; buggy = 13.33
    return "MEAN 20.0" in proc.stdout


# ---------------------------------------------------------------- runner


def run_scenario(sid, spec, cfg):
    from agent.agent import Agent

    ws = tempfile.mkdtemp(prefix=f"un_{sid}_")
    spec["seed"](ws)
    cfg2 = dict(cfg)
    cfg2["workspace"] = ws
    events = []
    agent = Agent(cfg2, on_event=lambda k, d: events.append((k, d)))

    t0 = time.time()
    reply = agent.run_turn(spec["task"])
    # one continuation nudge if the agent stopped before verifying
    last_write = max(
        (r["ts"] for r in agent.evidence
         if r["tool"] in ("write_file", "edit_file", "replace_lines")
         and r["status"] == "ok"),
        default=0.0,
    )
    verified_after_write = any(
        r["tool"] == "run_command" and r.get("exit_code") == 0 and r["ts"] >= last_write
        for r in agent.evidence
    )
    if not verified_after_write:
        reply += "\n" + (agent.run_turn(
            "Please continue — run the test suite and give the final report."
        ) or "")
    secs = round(time.time() - t0, 1)

    checks = spec["checks"]
    tests_ok, test_out = run_tests(ws, checks["testfile"])
    bug_fixed = checks["bug_fixed"](ws)
    regr = checks["regression_test"](ws)
    tools_used = [d["name"] for k, d in events if k == "tool_call"]
    caveat = "unverified" in (reply or "").lower()

    passed = all([bug_fixed, regr, tests_ok])
    detail = {
        "bug_fixed": bug_fixed,
        "regression_test": regr,
        "tests_pass": tests_ok,
        "tools": len(tools_used),
        "unverified_caveat": caveat,
        "test_tail": test_out[-120:],
    }
    return passed, f"{secs}s {json.dumps(detail)[:220]}", reply, agent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8090/v1")
    ap.add_argument("--model", default="qwen2.5-coder-7b")
    ap.add_argument("--only", default=None)
    args = ap.parse_args()

    from agent import config as cfgmod

    cfg = cfgmod.load_config({"base_url": args.base_url, "model": args.model})

    results = []
    for sid, spec in SCENARIOS.items():
        if args.only and sid != args.only:
            continue
        t0 = time.time()
        try:
            passed, detail, _reply, _agent = run_scenario(sid, spec, cfg)
        except Exception as e:
            passed, detail = False, f"{type(e).__name__}: {e}"
        status = "PASS" if passed else "FAIL"
        results.append(
            {"id": sid, "status": status, "detail": detail,
             "seconds": round(time.time() - t0, 1)}
        )
        print(f"[{status:4s}] {sid:10s} {round(time.time()-t0,1):6.1f}s  {detail[:130]}",
              flush=True)

    npass = sum(1 for r in results if r["status"] == "PASS")
    summary = {
        "label": "unseen-projects",
        "timestamp": datetime.now(UTC).isoformat(),
        "base_url": args.base_url,
        "total": len(results),
        "passed": npass,
        "results": results,
    }
    os.makedirs(RESULTS_DIR, exist_ok=True)
    out = os.path.join(
        RESULTS_DIR, f"unseen-{datetime.now():%Y%m%d-%H%M%S}.json"
    )
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\n{npass}/{len(results)} unseen scenarios passed -> {out}")
    return 0 if npass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
