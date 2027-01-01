"""Configuration for the local agent.

Defaults target the coding model server started by
scripts/startup/start-agent-stack.bat (Qwen2.5-Coder-7B on :8090).
Override via CLI flags or a agent/config.json next to this package.
"""

import json
import os
import sys

if getattr(sys, "frozen", False):
    # PyInstaller bundle: the exe may sit at the project root or inside a
    # build folder (dist/zcoder/, zcoder/). Walk upward until the project
    # layout (agent/config.json) is found.
    _d = os.path.dirname(os.path.abspath(sys.executable))
    ROOT = _d
    for _ in range(4):
        if os.path.isfile(os.path.join(_d, "agent", "config.json")):
            ROOT = _d
            break
        _parent = os.path.dirname(_d)
        if _parent == _d:
            break
        _d = _parent
    PKG_DIR = os.path.join(ROOT, "agent")
else:
    ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    PKG_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(PKG_DIR, "config.json")


def _config_path():
    if os.path.isfile(CONFIG_PATH):
        return CONFIG_PATH
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = os.path.join(meipass, "agent", "config.json")
        if os.path.isfile(bundled):
            return bundled
    return CONFIG_PATH

DEFAULTS = {
    "base_url": "http://127.0.0.1:8080/v1",
    "model": "qwen2.5-coder-7b",
    "workspace": ROOT,
    "context_tokens": 8192,
    "max_tokens": 2048,
    "temperature": 0.0,
    "max_iterations": 25,
    # directories scanned for skills (SKILL.md files)
    "skill_dirs": [
        os.path.join(ROOT, ".devin", "skills"),
        os.path.join(ROOT, ".agents", "skills"),
        os.path.expanduser(r"~\.agents\skills"),
        os.path.expandvars(r"%APPDATA%\devin\skills"),
    ],
    # discovered skills excluded from the agent (non-coding helpers that
    # share the same global skill dirs, e.g. video/promo and meta tools)
    "skill_blocklist": [
        "brag",
        "hyperframes",
        "hyperframes-cli",
        "hyperframes-registry",
        "media-use",
        "ponytail-gain",
        "ponytail-help",
        "project-engineering-orchestrator",
        "wifi-optimizer",
    ],
    # skills auto-injected when their keywords match a user request
    "skill_match_threshold": 4,
    "max_auto_skills": 2,
    "skill_body_chars": 6000,
    # run_command policy: "restricted" (low-risk auto, rest needs approval)
    # or "trusted" (low+medium auto, high/critical still need approval)
    "command_mode": "restricted",
    # hand-tuned paraphrase triggers merged into skill keywords at discovery
    "skill_aliases": {
        "brag": [
            "promotional clip",
            "promo clip",
            "launch clip",
            "trailer",
            "promotional video",
            "launch video",
            "brag preview",
            "make a video",
            "promo video",
        ],
        "ponytail-debt": [
            "cut corners",
            "shortcut debt",
            "tech debt",
            "ponytail shortcuts",
        ],
        "agent-reach": [
            "look up online",
            "search the web",
            "fetch this link",
            "read this url",
            "check this link",
        ],
        "unslop": ["ai writing", "robotic writing", "humanize", "slop"],
        "egm-draft": [
            "draft a",
            "draft the",
            "draft spec",
            "write a spec",
            "design document",
            "draft design",
        ],
        "egm-drift-report": [
            "docs and code",
            "out of sync",
            "out-of-sync",
            "drifted",
            "consistency check",
            "documentation drift",
        ],
        "egm-review": ["goldfish review", "design review", "review the design"],
        "ponytail-review": [
            "code review",
            "review the code",
            "check this diff",
            "review the changes",
        ],
    },
}


def load_config(overrides=None):
    cfg = dict(DEFAULTS)
    path = _config_path()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    if overrides:
        cfg.update({k: v for k, v in overrides.items() if v is not None})
    return cfg
