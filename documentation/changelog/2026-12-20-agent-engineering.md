# 2026-12-20 — Agent performance, context & reliability engineering

Work order: expand context, optimize GPU use, harden tool calls, smarter
context management, better skill routing, expanded evals, infra fixes.
All changes verified against the live server; baseline preserved in
`fine_tuning/eval_results/`.

## P0 — Context & GPU (measured, not assumed)

llama-bench sweep (`logs/bench-ngl-sweep.txt`), pp512/tg128:

| ngl | pp t/s | tg t/s |
|---|---|---|
| 20 | 343 | 16.2 |
| 24 | 421 | 23.4 |
| 28 | 432 | 47.3 |
| 99 | 445 | 61.3 |

VRAM forensics (`scripts/diagnostics/gpu-memory.ps1`, new): earlier ngl
failures were competing apps, not a hard ceiling — with ~6.9 GB free,
**ngl 99 works**. Verified server configs:

- `-ngl 99 -c 8192` — works, fast.
- `-ngl 99 -c 16384` — FAILS at default batch (compute pp buffer OOM);
  works with `-b 512 -ub 512 --cache-type-k q8_0 --cache-type-v q8_0`.
- `-ngl 99 -c 32768 -b 512 -ub 512 --cache-type-k/-v q8_0` — **works**,
  ~6.7 GB dedicated VRAM, ~35 t/s generation. This is Qwen2.5's native
  max context; beyond needs YaRN (untested).

`agent/config.json`: `context_tokens` 8192 → **32768**.
`start-agent-stack.bat` now launches this config and reuses a healthy
server; `stop-agent-server.bat` added (kills PID on :8090).

## P1 — Reliability & context management (`agent/agent.py` rewrite)

- `extract_text_tool_calls` rewritten: `JSONDecoder.raw_decode` scanning
  handles nested arguments; fenced + bare-JSON fallback; per-message
  dedupe; reports malformed fenced blocks.
- Malformed tool-call JSON now gets an explicit retry instruction instead
  of being treated as a final answer.
- `_exec_tool`: session-level dedupe cache (50 entries) — identical
  repeated calls return the cached result with a `[duplicate]` marker
  instead of re-executing side effects.
- `_enforce_budget` replaces blind `del messages[1]`: protects system +
  first user message + 8-message tail; compresses the middle via a
  model-generated summary ("Earlier session summary"), falling back to
  oldest-first drops; hard-truncates the largest message as last resort.
  Budget = ctx − 3400 (tool template) − 1300 (generation reserve).

## P2 — Skill discovery (`agent/skills.py`)

- Char 3-gram cosine similarity added as a paraphrase signal on top of
  keyword/trigger scoring (triggers still dominate: +5, name +4).
- Verified: "the readme and the code drifted apart" → `egm-drift-report`;
  all 6 literal-trigger cases still route correctly.

## P2 — Evaluation (new)

- `development/eval/test_agent_units.py` — 15 unit tests (no server):
  extraction edge cases + skill routing. **15/15 pass.**
- `development/eval/agent_eval.py` — live scenarios vs real server:
  file_create, multi_turn memory, error_recovery, code_task,
  long_context (~6k-token recall). **5/5 pass**
  (`agent-v2-full-20261220-043739.json`, ~24–250 s per scenario).
- `development/eval/ruff.toml` — eval scripts intentionally exec model
  code; S102/BLE001/SIM115 ignored there only.
- `run_eval.py` lint-normalized (imports, re aliases, unused import) —
  behavior unchanged.

## P3 — Infra

- :8080 confirmed held by `steamwebhelper.exe` persistently — documented;
  stack uses :8090. `start-coder-server.bat` got a pointer comment.
- `scripts/diagnostics/gpu-memory.ps1` — per-process dedicated VRAM report.

## Validation

- `ruff check` + `ruff format --check`: clean on `agent/`, `development/eval/`.
- gitleaks: **could not run** — the `~/.local/bin/gitleaks.exe` binary
  crashes at startup (wazero/re2 init panic) on this machine. Manual
  review: new files contain no secrets.
- Model eval regression (`agent-baseline-check.json`): 13/13.

## Known limits

- ~6.7/8 GB VRAM used at c32768 — startup fails if GPU apps hold memory;
  rerun after closing them.
- Summarization path tested via stub; live overflow is rare at 32K.
- Skill n-gram similarity is a weak paraphrase signal, not embeddings.

## Usability-validation round (same day, later)

Drove the real agent through `development/eval/usability_suite.py`
(21 scenarios, real inference, disposable workspaces). Iterated on
measured failures until **21/21 pass**
(`usability-v5-full-20261220-155440.json`); regression suite still 13/13.

Fixes that mattered, in order of impact:

- **Stale tool-result cache poisoned the debug loop** — dedupe returned
  the cached *failing* `run_command` output after a fix, so the model
  never saw tests pass. Cache now clears on any successful
  write_file/edit_file.
- **Result labels lost call association** — parallel text-call results
  were `[name] output` with no args, so the model could not tell which
  output belonged to which file. Results now carry args:
  `[read_file {"path": "a.txt"}] ...`.
- **Read-before-edit guardrail** — `edit_file` on a never-read file now
  returns an error telling the model to read first (it was inventing
  file contents and wrong fixes).
- **Same-batch write conflict guard** — two write calls to one file in a
  single batch: first executes, rest get a SKIPPED notice (model was
  emitting fix-then-revert pairs).
- **Fabricated output stripping** — assistant replies had fake
  `<tool_results>` blocks and `[tool] ...` mimic lines removed before
  storing/returning.
- **Truncation + premature-stop nudges** — `finish_reason=length` replies
  and short "Let's do X" replies that end the turn get one bounded
  continue-nudge each.
- **Few-shot tool-call example** in the system prompt (read two files,
  batch both calls, copy words verbatim) — took d1 from ~1/3 to 4/4.
- **Prompt rules**: edit_file old_string must include every changed
  line; trust run_command exit codes; copy values verbatim; `python
  file.py` for assert scripts (unittest skips them); one write call per
  file per response.
- **temperature 0.2 -> 0.0** — greedy decoding was measurably better for
  this tool-loop task once the prompt/example fixes landed (d1 4/4,
  c1 3/3 + full suite).
- Workspace-confined path errors now hint at relative paths.

Remaining honesty note: the 7B model still occasionally *claims* it
reran tests when it didn't — the eval harness verifies file/test state
independently, so suite results reflect reality, but CLI users should
spot-check summaries on long tasks.

## Hardening round (same day, later)

Full report: `documentation/reports/2026-12-20-hardening-report.md`.

- **P0 command security** — new `agent/guard.py`: restricted (default) /
  trusted modes, low→critical risk classes, interactive approval,
  path-escape detection (traversal, absolute/drive/UNC, junctions,
  symlinks, `cd`/`Set-Location`, `python -c`/`cmd /c`/PowerShell payloads),
  audit log + `/mode` `/security` CLI commands.
- **P0 evidence & verification** — every tool call records a structured
  evidence event (`logs/agent-evidence.jsonl`); final replies are checked
  for unverified `tests_passed`/`changes_made` claims (footer caveat +
  forced-rerun nudges); fake tool-output stripping kept; loop guard and
  empty-reply nudge added.
- **New `replace_lines` tool** — 1-based line-range edits; `edit_file`
  gained a literal-`\n` fallback and actionable errors. Read-before-edit
  and same-batch guards extended to it.
- **P1 skill routing** — IDF keyword weights, exact-alias boost, prefix-
  match discount (with→without class of false hits), literal `/cmd`
  matching, margin rule. Generic requests now inject zero skills; the
  c1 derailment caused by skill noise was found via A/B and fixed.
- **P1 32K verification** — `/props` confirms n_ctx=32768, 4 slots,
  kv_unified; live ~52-61 t/s gen, ~93-218 t/s prompt, 5.36 GB dedicated
  VRAM → full GPU residency (ngl 99 > 28 layers).
- **P2 observability** — `/tools` `/history` `/verify` `/diagnostics`.
- **P2 unseen projects** — `unseen_suite.py` (stockroom/mdown/csvstats):
  **0/3** — honest failures documented; 7B open-ended debugging is the
  ceiling, infrastructure detects/caveats every failure mode.
- **Prompt sensitivity lesson** — a "prefer replace_lines" rule measurably
  broke c1 (`a - b` → `a / b`); removed after bisect. Prompt edits need
  full-suite regression on this model.

Results: usability 21/21 (`usability-hardening-final-20261220-181431.json`),
regression 13/13, unit 15/15, hardening 35/35, ruff clean.

## Web UI (2026-12-25)

- New `agent/webui.py` — aiohttp single-page chat UI on :8091 wrapping the
  same Agent as the CLI. SSE streaming of tool calls/results/assistant
  text, inline command-approval cards (queued approvals resolved via
  /api/decision — replaces CLI input() prompts), mode switcher, session
  save/resume, live status sidebar (model, mode, skills, ctx, evidence,
  last verification).
- New `scripts/startup/start-agent-web.bat` — starts llama-server if
  needed, then the UI.
- No new dependencies (aiohttp already in venv). Verified live: status,
  index, SSE chat, tool_call streaming, approval queue (medium-risk
  `git add .` → pending → allow → executed), mode switching.
- Regression: unit 15/15, hardening 35/35, ruff clean.

## Voice input (2026-12-25)

- New `agent/stt.py` — faster-whisper `small` int8 on CPU, lazy-loaded on
  first use, VAD-filtered. Zero GPU cost; never competes with the coding
  model for VRAM. Model override via `AGENT_STT_MODEL` env var.
- `agent/webui.py` — `POST /api/transcribe` accepts browser
  MediaRecorder audio (webm/ogg/wav/mp4) and returns text; mic button
  next to Send toggles recording, transcribed text appends to the input.
- Deps added to `development/venv`: faster-whisper 1.2.1 (+ctranslate2,
  av, onnxruntime, protobuf, flatbuffers).
- Verified: SAPI-synthesized WAV -> exact transcript; unit 15/15,
  hardening 35/35, ruff clean.

## Desktop exe + rename (2026-12-25)

- Product renamed to **Z Coder**: web UI title/header, CLI banner/prompt
  (`zcoder>`), prog name.
- `agent/webui.py` — self-contained startup: `_ensure_server` spawns
  llama-server (detached, same flags as start-agent-web.bat) when the
  local backend is down, and the frozen exe auto-opens the browser.
- `agent/config.py` — frozen-aware paths: when packaged, ROOT/PKG_DIR
  resolve to the exe's directory (project root) so config.json,
  workspace, skills and logs are found correctly.
- `zcoder.py` entry + `zcoder.spec`; `zcoder.exe` (~380 MB, onefile)
  built with PyInstaller at project root. dist/zcoder.exe is the raw
  build output.
- Verified frozen: /api/status shows :8090 + 32K ctx + project
  workspace + 25 skills; chat round-trip OK; /api/transcribe OK
  (faster-whisper bundled); cold-start server spawn verified.
- Mic note: getUserMedia fails inside the Devin preview pane; works in
  a normal browser. Friendlier error hint added to the UI.

## Conversations, memory, fast exe (2026-12-26)

- `agent/session.py` — named session files, `chat_title()` derived from
  first user message, `list_sessions` newest-first with title/saved_at/
  n_messages meta.
- `agent/memory.py` — cross-chat memory: `agent_memory.md` in the
  workspace, injected into the system prompt every turn (mtime-keyed
  cache), agent updates it via normal file tools. Core-memory pattern,
  no vector store.
- `agent/agent.py` — `_build_system` appends the MEMORY section.
- `agent/webui.py` — autosave after every turn (one stable file per
  chat), "Recent conversations" sidebar with click-to-resume and
  history re-render, `/api/sessions` now GET, resume returns transcript.
- `agent/config.py` — frozen mode walks upward from the exe to find
  agent/config.json (works from project root or build subfolder).
- Rebuilt as PyInstaller **onedir** at `zcoder/zcoder.exe` (~374 MB,
  torch/scipy/pandas/transformers excluded): UI up in ~2s vs 20-30s
  onefile extraction. Old onefile exes removed.
- Verified: unit 15/15, hardening 35/35, chat ONEDIR-OK, transcribe OK,
  sessions list/resume OK, cross-chat memory recall OK.

## Workspace picker + metrics panel + intake scan (2026-12-26)

- `agent/scan.py` — bounded filesystem intake: top-level layout,
  manifests (package.json/pyproject/Cargo/go.mod/...), README/AGENTS.md
  excerpts, file-type histogram. Skips vendored/build dirs.
- `agent/agent.py` — scans workspace at init, injects a WORKSPACE
  section into the system prompt every turn.
- `agent/webui.py` — `POST /api/workspace` rebuilds the Agent on a new
  folder (preserves command mode + approver, resets chat); header gains
  a workspace path input + Set button; sidebar stats (Workspace,
  Evidence, Last verification, Skills matched) moved into a Metrics
  popover at the sidebar's bottom-right.
- Rebuilt `zcoder/zcoder.exe` (onedir, ~2s launch). Verified: workspace
  switch E:\DEV WORKSPACE -> Ai_Model, agent answered from new root,
  transcribe OK, unit 15/15, hardening 35/35.

## Native folder picker (2026-12-26)

- `agent/webui.py` — `POST /api/pick_workspace` opens the native Windows
  folder dialog server-side (tkinter filedialog, PowerShell
  FolderBrowserDialog fallback) and returns the chosen path; header
  button is now "Select…" which picks and applies in one click. Typing
  a path + Enter still works.
- Rebuilt `zcoder/zcoder.exe`. tkinter confirmed bundled in the exe.
