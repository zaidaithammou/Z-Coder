"""Unit tests for agent tool-call extraction and skill matching.

No model server needed — run: python development/eval/test_agent_units.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from agent import skills as sm
from agent.agent import extract_text_tool_calls
from agent.config import load_config

NAMES = {
    "write_file",
    "read_file",
    "run_command",
    "edit_file",
    "list_dir",
    "glob",
    "grep",
    "web_fetch",
    "view_skill",
}
PASS = FAIL = 0


def check(label, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {label}")
    else:
        FAIL += 1
        print(f"[FAIL] {label} {extra}")


def fence(obj):
    return "```json\n" + json.dumps(obj) + "\n```"


# 1. simple fenced call with nested arguments
t = "Sure!\n" + fence(
    {
        "name": "write_file",
        "arguments": {"path": "a.py", "content": "def f():\n    return {1: 2}\n"},
    }
)
c, m = extract_text_tool_calls(t, NAMES)
check(
    "nested-args fenced call",
    len(c) == 1
    and c[0]["name"] == "write_file"
    and c[0]["arguments"]["path"] == "a.py",
    str(c),
)

# 2. malformed fenced call -> malformed count
t = '```json\n{"name": "write_file", "arguments": {bad\n```'
c, m = extract_text_tool_calls(t, NAMES)
check("malformed fenced detected", c == [] and m == 1, f"{c} {m}")

# 3. bare JSON without fence
t = 'call {"name": "read_file", "arguments": {"path": "x.txt"}} now'
c, m = extract_text_tool_calls(t, NAMES)
check("bare json call", len(c) == 1 and c[0]["arguments"]["path"] == "x.txt")

# 4. non-tool JSON ignored
t = 'example: {"name": "not_a_tool", "x": 1} and {"foo": 2}'
c, m = extract_text_tool_calls(t, NAMES)
check("non-tool json ignored", c == [])

# 5. two calls
t = (
    fence({"name": "list_dir", "arguments": {"path": "."}})
    + "\n"
    + fence({"name": "glob", "arguments": {"pattern": "*.py"}})
)
c, m = extract_text_tool_calls(t, NAMES)
check("two calls", [x["name"] for x in c] == ["list_dir", "glob"])

# 6. arguments as JSON string
t = fence({"name": "grep", "arguments": json.dumps({"pattern": "foo"})})
c, m = extract_text_tool_calls(t, NAMES)
check("string arguments parsed", c and c[0]["arguments"] == {"pattern": "foo"}, str(c))

# 7. duplicate identical calls in one message -> deduped
t = fence({"name": "list_dir", "arguments": {}}) + fence(
    {"name": "list_dir", "arguments": {}}
)
c, m = extract_text_tool_calls(t, NAMES)
check("duplicate calls deduped", len(c) == 1)

# 8. prose with braces that aren't calls
t = 'Use {"key": "value"} format. Done.'
c, m = extract_text_tool_calls(t, NAMES)
check("prose braces ignored", c == [])

# --- skill matching ---
cfg = load_config()
skills = sm.discover(cfg["skill_dirs"], aliases=cfg.get("skill_aliases"))

cases = [
    ("audit this codebase for bloat", "ponytail-audit"),
    ("review my PR please", "ponytail-review"),
    ("make a launch video for the project", "brag"),
    ("list ponytail debt", "ponytail-debt"),
    ("draft a spec for the new agent feature", "egm-draft"),
    ("run a goldfish review of the design doc", "egm-review"),
]
for q, expect in cases:
    got = [
        s.name
        for s in sm.match(
            skills, q, cfg["skill_match_threshold"], cfg["max_auto_skills"]
        )
    ]
    check(f"skill '{expect}' for '{q[:40]}'", expect in got, str(got))

# paraphrase robustness: should still find *something* relevant or nothing bad
q = "the README and code have drifted apart, check consistency"
got = [
    s.name
    for s in sm.match(skills, q, cfg["skill_match_threshold"], cfg["max_auto_skills"])
]
check(
    "paraphrase drift -> egm-drift-report or egm",
    any("drift" in g or g == "egm" for g in got),
    str(got),
)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
