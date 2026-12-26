"""Cross-chat memory: a single markdown file the agent reads into its
system prompt every turn and updates with the normal file tools.

This is the "core memory" pattern from MemGPT/Letta, reduced to what a
7B local model can actually maintain: one bounded file, always in
context, edited deliberately. No vector store, no extra LLM calls.
"""

import os

MEMORY_FILE = "agent_memory.md"
MAX_CHARS = 3000  # what gets injected into the prompt

_HEADER = (
    "## MEMORY\n"
    "Durable facts the user wants remembered across chats live in "
    f"{MEMORY_FILE} in the workspace root. Read it with read_file and "
    "update it with write_file/edit_file when the user shares lasting "
    "preferences, project decisions, corrections, or personal context "
    "worth keeping. Keep it short and factual; prune stale entries. "
    "Current contents:\n"
)


def path(root):
    return os.path.join(root, MEMORY_FILE)


def read(root):
    try:
        with open(path(root), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def block(root):
    """System-prompt section. Returns (text, mtime) — mtime feeds the
    system-prompt cache key so memory edits take effect next turn."""
    p = path(root)
    content = read(root)
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        mtime = 0.0
    body = content[:MAX_CHARS] if content else "(empty)"
    return _HEADER + body, mtime
