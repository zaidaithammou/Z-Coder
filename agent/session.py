"""Session persistence: save/restore agent message history as JSON.

Files live in <workspace>/agent_sessions/ (gitignore-worthy, may contain
project context). Each chat gets one stable file that is overwritten on
every turn, so the sidebar can list "recent conversations" and resume
them verbatim. Resume restores messages verbatim; the system prompt is
rebuilt on the next turn anyway.
"""

import json
import os
import re
import time


def sessions_dir(root):
    return os.path.join(root, "agent_sessions")


def chat_title(messages, fallback=""):
    """Derive a display title from the first real user message."""
    for m in messages or []:
        if m.get("role") != "user":
            continue
        text = (m.get("content") or "").strip()
        if not text or text.startswith("<tool_results>"):
            continue
        text = re.sub(r"\s+", " ", text)
        return text[:60] + ("…" if len(text) > 60 else "") or fallback
    return fallback or "untitled chat"


def save(root, messages, meta=None, filename=None):
    os.makedirs(sessions_dir(root), exist_ok=True)
    name = filename or time.strftime("session-%Y%m%d-%H%M%S.json")
    if not name.endswith(".json"):
        name += ".json"
    path = os.path.join(sessions_dir(root), name)
    payload = {
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "meta": meta or {},
        "messages": messages,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return path


def latest(root):
    d = sessions_dir(root)
    if not os.path.isdir(d):
        return None
    files = sorted(f for f in os.listdir(d) if f.endswith(".json"))
    return os.path.join(d, files[-1]) if files else None


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def list_sessions(root):
    """Return [(filename, meta)] newest first. meta carries title,
    saved_at and n_messages when the session was written by the web UI."""
    d = sessions_dir(root)
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                data = json.load(fh)
            meta = data.get("meta", {})
            meta.setdefault("saved_at", data.get("saved_at", ""))
            meta.setdefault("n_messages", len(data.get("messages", [])))
            meta.setdefault("title", chat_title(data.get("messages", []), f))
            out.append((f, meta))
        except Exception:
            out.append((f, {}))
    out.sort(key=lambda t: t[1].get("saved_at", ""), reverse=True)
    return out
