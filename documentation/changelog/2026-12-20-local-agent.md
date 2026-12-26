# 2026-12-20 — Local agent CLI

## Added

- `agent/` — Codex-like agentic CLI (stdlib only):
  - `agent.py` agent loop against llama-server chat API; supports native
    `tool_calls` plus a JSON-fence fallback (`extract_text_tool_calls`)
    because Qwen2.5-Coder-7B GGUF emits tool calls as ```json blocks, not
    native tool_calls.
  - `tools.py` — 9 tools (read/write/edit/list/glob/grep/run_command/
    web_fetch/view_skill), file access confined to workspace root.
  - `skills.py` — discovers SKILL.md files across `.devin/skills`,
    `.agents/skills`, `~/.agents/skills`, `%APPDATA%\devin\skills`
    (25 skills); YAML folded-scalar frontmatter parsing; keyword/trigger
    scoring auto-injects up to 2 matching skills per request.
  - `prompts.py` — system prompt distilling the
    project-engineering-orchestrator workflow (intake, review levels,
    routing, minimalism, safety, honesty).
  - `cli.py`/`__main__.py` — REPL with /skills /skill /model /status /clear.
  - `config.json` + `config.py` — defaults + overrides.
- `scripts/startup/start-agent-stack.bat` — starts llama-server on :8090
  (-ngl 20 -c 8192, verified) and launches the agent.
- `agent/ruff.toml` — lint config (BLE001/S110 intentionally ignored at
  tool/CLI boundaries).

## Environment findings

- Port 8080 occupied by `steamwebhelper.exe` (Steam) — llama-server cannot
  bind it; agent stack uses 8090.
- VRAM currently only fits `-ngl 20` at ctx 8192 (ngl 30/40/99 fail with
  Vulkan `ErrorOutOfDeviceMemory`); generation ~10 t/s vs 63 t/s at full
  offload. Close GPU apps to restore speed.
- Agent prompts + tool schemas ≈ 4.8k tokens; `agent.py` reserves ~4.7k
  tokens of the 8192 ctx for tools+generation when trimming history.

## Verified

- Agent created `hello_agent_test.py` via write_file + ran it via
  run_command (output "Hello, world"); smoke test write+read round-trip OK.
- Skill auto-injection verified: "audit this codebase" → ponytail-audit.
- `ruff check` + `ruff format` clean on `agent/`.
- Eval regression run launched (`fine_tuning/eval_results/agent-baseline-check.json`).
