"""Workspace intake scan: a compact text summary of a project directory
that gets injected into the agent's system prompt so it starts every
chat already understanding the project layout.

Pure filesystem walk, bounded and deterministic — no LLM calls.
"""

import fnmatch
import json
import os

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env",
    "__pycache__", ".idea", ".vscode", "dist", "build", ".next",
    ".nuxt", "target", "agent_sessions", "logs", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "_internal",
}
SKIP_EXT = {".gguf", ".bin", ".pt", ".pth", ".ckpt", ".safetensors", ".zip", ".7z", ".rar"}

MANIFESTS = [
    "package.json", "pyproject.toml", "setup.py", "requirements.txt",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
    "composer.json", "Gemfile", "pubspec.yaml", "*.sln", "Makefile",
    "docker-compose.yml", "docker-compose.yaml", "Dockerfile",
]

MAX_DEPTH = 3
MAX_ENTRIES = 4000
MAX_OUT = 2600


def _manifest_name(path):
    """Best-effort project name from a manifest file."""
    try:
        if path.endswith("package.json"):
            with open(path, encoding="utf-8") as f:
                return json.load(f).get("name", "")
        if path.endswith("pyproject.toml"):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("name") and "=" in line:
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def scan(root, max_depth=MAX_DEPTH):
    """Return a compact markdown-ish summary of the workspace."""
    root = os.path.abspath(root)
    lines = [f"Workspace root: {root}"]
    if not os.path.isdir(root):
        return "\n".join(lines) + "\n(not a directory)"

    try:
        top = sorted(os.listdir(root))
    except OSError as e:
        return "\n".join(lines) + f"\n(unreadable: {e})"

    dirs, files = [], []
    for name in top:
        p = os.path.join(root, name)
        if os.path.isdir(p):
            if name not in SKIP_DIRS and not name.startswith("."):
                dirs.append(name)
        elif os.path.isfile(p):
            files.append(name)
    lines.append("Top level: " + ", ".join(dirs + files)[:400])

    # manifests + key docs anywhere in the tree (bounded walk)
    manifests, docs = [], []
    ext_hist = {}
    n_files = 0
    manifest_names = {m.lower() for m in MANIFESTS}
    stack = [(root, 0)]
    while stack and n_files < MAX_ENTRIES:
        d, depth = stack.pop()
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            continue
        for name in entries:
            p = os.path.join(d, name)
            if os.path.isdir(p):
                if depth < max_depth and name not in SKIP_DIRS \
                        and not name.startswith("."):
                    stack.append((p, depth + 1))
                continue
            if not os.path.isfile(p):
                continue
            n_files += 1
            ext = os.path.splitext(name)[1].lower() or "(none)"
            ext_hist[ext] = ext_hist.get(ext, 0) + 1
            rel = os.path.relpath(p, root)
            base = name.lower()
            if base in manifest_names or any(
                fnmatch.fnmatch(base, m.lower())
                for m in MANIFESTS if "*" in m
            ):
                manifests.append(rel)
            elif base in ("readme.md", "agents.md", "claude.md",
                          "contributing.md"):
                docs.append(rel)

    if manifests:
        lines.append("Manifests: " + ", ".join(manifests[:15]))
        for rel in manifests[:4]:
            nm = _manifest_name(os.path.join(root, rel))
            if nm:
                lines.append(f"  {rel}: name={nm}")
    if docs:
        lines.append("Docs: " + ", ".join(docs[:8]))
        for rel in docs[:2]:
            try:
                with open(os.path.join(root, rel), encoding="utf-8",
                          errors="replace") as f:
                    head = " ".join(f.read(400).split())[:300]
                if head:
                    lines.append(f"  {rel}: {head}")
            except OSError:
                pass
    if ext_hist:
        top_ext = sorted(ext_hist.items(), key=lambda kv: -kv[1])[:8]
        lines.append(
            f"Files scanned: {n_files} — types: "
            + ", ".join(f"{e}×{c}" for e, c in top_ext)
        )
    return "\n".join(lines)[:MAX_OUT]
