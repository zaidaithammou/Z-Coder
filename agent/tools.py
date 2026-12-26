"""Tool definitions and dispatch for the local agent.

All file tools are confined to the workspace root. Command execution runs
through the shell with a timeout and truncated output.
"""

import glob as globmod
import json
import os
import re
import subprocess
import time
import urllib.request

from . import guard

MAX_TOOL_OUTPUT = 12000


class ToolContext:
    """Per-agent execution context: command mode, approver, audit log."""

    def __init__(self, root):
        self.root = root
        self.command_mode = "restricted"  # or "trusted"
        self.auto_approve = "low"  # risk ceiling that skips approval
        self.approver = None  # callable(risk, reasons, cmd) -> bool
        self.on_command = None  # callable(record_dict) audit hook
        self.session_id = ""


def _roots(root):
    """Accept a single root or a list of workspace roots."""
    rs = root if isinstance(root, (list, tuple)) else [root]
    return [os.path.abspath(r) for r in rs]


def _within(p, r):
    try:
        return os.path.commonpath(
            [os.path.normcase(p), os.path.normcase(r)]
        ) == os.path.normcase(r)
    except ValueError:
        return False


def _confine(root, path):
    """Resolve path inside any workspace root. Relative paths bind to the
    first (primary) root; absolute paths may point into any root."""
    rs = _roots(root)
    if os.path.isabs(path):
        p = os.path.abspath(path)
        for r in rs:
            if _within(p, r):
                return p
        raise PermissionError(
            f"path outside workspace: {path} — use a path inside one of "
            "the selected workspace folders"
        )
    p = os.path.abspath(os.path.join(rs[0], path))
    if not _within(p, rs[0]):
        raise PermissionError(
            f"path outside workspace: {path} — use a path relative to the "
            "workspace root (e.g. 'src/main.py'), not an absolute or "
            "parent-relative path"
        )
    return p


def _rel(root, p):
    """Display path relative to its containing root; multi-root results
    are prefixed with the folder name to stay unambiguous."""
    rs = _roots(root)
    for r in rs:
        if _within(p, r):
            rel = os.path.relpath(p, r)
            if len(rs) > 1:
                return os.path.join(os.path.basename(r), rel)
            return rel
    return os.path.relpath(p, rs[0])


def _clip(text):
    if len(text) > MAX_TOOL_OUTPUT:
        return (
            text[:MAX_TOOL_OUTPUT]
            + f"\n... [truncated {len(text) - MAX_TOOL_OUTPUT} chars]"
        )
    return text


def t_read_file(root, args):
    p = _confine(root, args["path"])
    offset = max(1, int(args.get("offset", 1)))
    limit = min(int(args.get("limit", 400)), 2000)
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return f"cannot read: {args['path']}." + _siblings_hint(root, args["path"])
    chunk = lines[offset - 1 : offset - 1 + limit]
    body = "".join(f"{i + offset}: {l}" for i, l in enumerate(chunk))
    return _clip(body or "(empty or out of range)")


def t_write_file(root, args):
    p = _confine(root, args["path"])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    content = args["content"]
    existed = os.path.exists(p)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return f"{'updated' if existed else 'created'} {_rel(root, p)} ({len(content)} chars)"


def t_edit_file(root, args):
    p = _confine(root, args["path"])
    with open(p, encoding="utf-8", errors="replace") as f:
        text = f.read()
    old, new = args["old_string"], args["new_string"]
    n = text.count(old)
    if n == 0 and "\\n" in old:
        # model emitted literal \n sequences instead of real newlines —
        # retry with them unescaped before giving up
        cand_old = old.replace("\\n", "\n").replace("\\t", "\t")
        if text.count(cand_old):
            old = cand_old
            new = new.replace("\\n", "\n").replace("\\t", "\t")
            n = text.count(old)
    if n == 0:
        return (
            "ERROR: old_string not found — it must match the file "
            "byte-for-byte, including whitespace, quotes and line breaks. "
            "Re-read the file and copy the exact lines into old_string, "
            "or use replace_lines with the line numbers from read_file."
        )
    if n > 1 and not args.get("replace_all"):
        return (
            f"ERROR: old_string occurs {n} times; add more context or set replace_all"
        )
    text = (
        text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    )
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return f"edited {_rel(root, p)} ({n if args.get('replace_all') else 1} replacement(s))"


def t_replace_lines(root, args):
    """Replace a 1-based inclusive line range — easier for small models
    than reproducing exact old_string text."""
    p = _confine(root, args["path"])
    with open(p, encoding="utf-8", errors="replace") as f:
        lines = f.read().split("\n")
    start, end = int(args["start"]), int(args["end"])
    if not (1 <= start <= end <= len(lines)):
        return (
            f"ERROR: line range {start}-{end} out of bounds "
            f"(file has {len(lines)} lines)"
        )
    if end - start + 1 > 200:
        return "ERROR: range too large (max 200 lines) — use write_file instead"
    new = args["new_lines"]
    if "\\n" in new:
        new = new.replace("\\n", "\n").replace("\\t", "\t")
    lines[start - 1 : end] = new.split("\n")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    return (
        f"edited {_rel(root, p)} "
        f"(replaced lines {start}-{end})"
    )


def _siblings_hint(root, path):
    """Suggest similar entries when a path lookup fails."""
    rs = _roots(root)
    base = (
        os.path.abspath(path)
        if os.path.isabs(path)
        else os.path.join(rs[0], path)
    )
    parent = os.path.dirname(base) or rs[0]
    try:
        entries = sorted(os.listdir(parent))
    except OSError:
        return ""
    want = os.path.basename(path.rstrip("/\\")).lower()
    close = [e for e in entries if want and (want in e.lower() or e.lower() in want)][
        :8
    ]
    if close:
        return " Did you mean: " + ", ".join(close) + "?"
    return (
        " Entries in parent: "
        + ", ".join(entries[:12])
        + ("..." if len(entries) > 12 else "")
        + "."
    )


def t_list_dir(root, args):
    p = _confine(root, args.get("path", "."))
    if not os.path.isdir(p):
        return f"not a directory: {args.get('path', '.')}." + _siblings_hint(
            root, args.get("path", ".")
        )
    entries = []
    for e in sorted(os.listdir(p)):
        full = os.path.join(p, e)
        kind = "d" if os.path.isdir(full) else "f"
        entries.append(f"{kind} {e}")
    return _clip("\n".join(entries) or "(empty)")


def t_glob(root, args):
    pattern = args["pattern"]
    hits = []
    for r in _roots(root):
        for h in globmod.glob(os.path.join(r, "**", pattern), recursive=True):
            if os.path.isfile(h):
                hits.append(_rel(root, h))
    return _clip("\n".join(hits[:500]) or "(no matches)")


def t_grep(root, args):
    pattern = args["pattern"]
    sub = args.get("path", ".")
    base = _confine(root, sub)
    files = []
    if os.path.isfile(base):
        files = [base]
    else:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d
                for d in dirnames
                if d
                not in {
                    ".git",
                    "venv",
                    "venv-aider",
                    "node_modules",
                    "__pycache__",
                    "llama_cpp_src",
                }
            ]
            for fn in filenames:
                files.append(os.path.join(dirpath, fn))
    try:
        rx = re.compile(pattern, re.IGNORECASE if args.get("ignore_case") else 0)
    except re.error as e:
        return f"ERROR: bad regex: {e}"
    out, count = [], 0
    max_hits = int(args.get("max_results", 60))
    for fp in files:
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if rx.search(line):
                        out.append(
                            f"{_rel(root, fp)}:{i}: {line.rstrip()[:200]}"
                        )
                        count += 1
                        if count >= max_hits:
                            return _clip("\n".join(out) + "\n... [hit limit]")
        except OSError:
            continue
    return _clip("\n".join(out) or "(no matches)")


def t_run_command(root, args, ctx=None):
    cmd = args["command"]
    timeout = min(int(args.get("timeout", 120)), 600)

    mode = getattr(ctx, "command_mode", "restricted") if ctx else "restricted"
    auto = getattr(ctx, "auto_approve", "low") if ctx else "low"
    approver = getattr(ctx, "approver", None) if ctx else None

    _allowed, needs, ev = guard.decide(cmd, root, mode, auto)
    if needs:
        approved = bool(approver and approver(ev["risk"], ev["reasons"], cmd))
        decision = "approved" if approved else "denied"
        if not approved:
            _log_command(ctx, cmd, mode, ev, decision, None, 0.0)
            return (
                f"ERROR: command blocked — risk={ev['risk']} "
                f"({'denied' if approver else 'no approver configured'}). "
                f"Reasons: {'; '.join(ev['reasons'][:3]) or 'none'}. "
                "Do not retry the same command; tell the user it needs "
                "approval or simplify it."
            )
    else:
        decision = "auto"

    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            shell=True,
            cwd=_roots(root)[0],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        status = "ok" if proc.returncode == 0 else "error"
        dur = round(time.time() - t0, 2)
        out = (
            (proc.stdout or "")
            + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        )
        result = _clip(f"exit={proc.returncode}\n{out or '(no output)'}")
        _log_command(ctx, cmd, mode, ev, decision, status, dur)
        return result
    except subprocess.TimeoutExpired:
        _log_command(ctx, cmd, mode, ev, decision, "timeout", round(time.time() - t0, 2))
        return f"ERROR: command timed out after {timeout}s"


def _log_command(ctx, cmd, mode, ev, decision, status, dur):
    if ctx is None or not getattr(ctx, "on_command", None):
        return
    try:
        ctx.on_command(
            {
                "ts": time.time(),
                "command": cmd[:500],
                "cwd": getattr(ctx, "root", ""),
                "mode": mode,
                "risk": ev["risk"],
                "reasons": ev["reasons"][:5],
                "path_violations": [t for t, _ in ev["path_violations"]][:5],
                "decision": decision,
                "status": status,
                "seconds": dur,
                "session": getattr(ctx, "session_id", ""),
            }
        )
    except Exception:
        pass


def t_web_fetch(root, args):
    url = args["url"]
    if not url.startswith(("http://", "https://")):
        return "ERROR: only http(s) URLs"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "local-agent/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read(200000).decode("utf-8", errors="replace")
        # strip tags crudely for readability
        data = re.sub(
            r"<script.*?</script>|<style.*?</style>",
            " ",
            data,
            flags=re.DOTALL | re.IGNORECASE,
        )
        data = re.sub(r"<[^>]+>", " ", data)
        data = re.sub(r"\s+", " ", data)
        return _clip(data[:8000])
    except Exception as e:
        return f"ERROR: {e}"


def make_view_skill(skills):
    def t_view_skill(root, args):
        name = args["name"]
        s = skills.get(name)
        if not s:
            avail = ", ".join(sorted(skills)) or "none"
            return f"ERROR: unknown skill '{name}'. Available: {avail}"
        body = s.body[:12000]
        return f"# Skill: {name}\n{body}"

    return t_view_skill


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file from the workspace. Returns numbered lines.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer", "description": "1-based start line"},
                    "limit": {
                        "type": "integer",
                        "description": "max lines (default 400)",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file in the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact string in a file. old_string must be unique unless replace_all.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "replace_lines",
            "description": "Replace lines start..end (1-based, inclusive) of a file with new_lines. Use the line numbers shown by read_file. Easier than edit_file for small changes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                    "new_lines": {"type": "string"},
                },
                "required": ["path", "start", "end", "new_lines"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List directory entries (d=dir, f=file).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "relative to workspace, default .",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "glob",
            "description": "Find files by glob pattern, recursive under workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "e.g. '**/*.py'"}
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Regex search file contents under workspace. Skips venvs and llama_cpp_src.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {
                        "type": "string",
                        "description": "subdir or file, default .",
                    },
                    "ignore_case": {"type": "boolean"},
                    "max_results": {"type": "integer"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command in the workspace root. Returns exit code + output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout": {"type": "integer", "description": "seconds, max 600"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Fetch a web page (http/https) and return readable text.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "view_skill",
            "description": "Load the full instructions of a skill from the catalog before doing that kind of work.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
]

DISPATCH = {
    "read_file": t_read_file,
    "write_file": t_write_file,
    "edit_file": t_edit_file,
    "replace_lines": t_replace_lines,
    "list_dir": t_list_dir,
    "glob": t_glob,
    "grep": t_grep,
    "run_command": t_run_command,
    "web_fetch": t_web_fetch,
}


def build_tools(skills):
    """Return (specs, dispatch) with view_skill bound to discovered skills."""
    d = dict(DISPATCH)
    d["view_skill"] = make_view_skill(skills)
    return TOOL_SPECS, d


def run_tool(dispatch, root, name, arguments, ctx=None):
    fn = dispatch.get(name)
    if not fn:
        return f"ERROR: unknown tool '{name}'"
    try:
        args = (
            json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
        )
        if name == "run_command":
            return t_run_command(root, args, ctx)
        return fn(root, args)
    except PermissionError as e:
        return f"ERROR: {e}"
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"
