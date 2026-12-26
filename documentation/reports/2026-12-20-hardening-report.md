# Agent Hardening Report — 2026-12-20

Scope: P0 command-execution security, evidence-based verification, P1 skill-routing
precision, P1 32K/GPU verification, P2 unseen-project generalization, P2
observability, P3 architecture review. Baseline preserved: 21/21 usability,
13/13 regression, 15/15 unit tests before this round.

## A. Executive summary

- Command execution is now policy-gated: `run_command` passes through
  `agent/guard.py` with restricted (default) / trusted modes, risk
  classification (low/medium/high/critical), interactive approval for
  non-auto risks, path-escape detection (traversal, absolute paths, drive
  letters, UNC, junctions/symlinks, nested interpreters) and audit logging.
- Every tool call now produces a structured evidence record (id, tool,
  args, status, output, exit code, session) persisted to
  `logs/agent-evidence.jsonl`. Final replies are checked against that
  evidence; unsupported "tests pass" / "changes made" claims are flagged
  and, where possible, the model is forced to produce the missing evidence
  before the reply is accepted.
- New `replace_lines` tool (line-range edits) plus an `edit_file`
  literal-`\n` fallback significantly improved the 7B model's ability to
  actually modify files on unfamiliar projects.
- Skill routing was reworked (IDF keyword weights, exact-alias boost,
  prefix-match discount, literal `/command` matching, margin rule). Generic
  requests now inject zero skills; a real regression this exposed (skill
  noise derailing c1) was found and fixed.
- The 32K/ngl99 server configuration is verified operational: `n_ctx=32768`,
  4 slots, KV q8_0, flash-attn, ~52-61 t/s generation, ~93-218 t/s prompt
  eval, ~5.3 GB dedicated VRAM — consistent with full GPU residency.
- Unseen-project generalization remains the weak point: **0/3** scenarios
  fully passed (see §F). Failures are honest (flagged or caveated), not
  silently claimed. Root cause is 7B model capability on open-ended
  debugging, not infrastructure.

## B. Security report

### Modes

| Mode | Activation | Behavior |
|---|---|---|
| `restricted` (default) | config `command_mode`, `/mode restricted` | low-risk auto; medium/high/critical require interactive approval; denials logged |
| `trusted` | explicit `/mode trusted` or config | low+medium auto-approve; high/critical still require approval; never auto-activates |

### Enforcement (`agent/guard.py`)

- Canonical workspace root; all scanned paths resolved (incl. junctions /
  symlinks via `os.path.realpath`) and must stay under root.
- Detects: `..` traversal, absolute paths, drive letters, UNC paths,
  mixed separators, case-insensitive comparisons, `cd`/`Set-Location`/
  `Set-Content` navigation, `python -c` / `cmd /c` / `powershell` payloads
  (payload text is scanned for paths too).
- Risk classes: low (reads, tests), medium (installs, config, git),
  high (deletes, system config, outside-workspace paths), critical
  (broad deletion, credentials, security controls).
- High/critical never execute silently — they require `approver()`;
  without an approver they are denied.
- Every decision logged: command, cwd, mode, risk, reasons, decision
  (`agent.command_log`, bounded 200) plus audit records on disk.

### Test evidence (`development/eval/test_hardening.py`, 35 checks)

Covered: normal in-workspace commands, relative traversal, absolute paths,
drive-letter change, UNC path, PowerShell `Set-Location`, nested `cmd /c`
and `python -c` payloads, symlink/junction escape (real temp junction),
malformed args, timeout enforcement, output clipping, audit-log contents,
approver deny/approve paths, trusted-mode gating.

### Windows limitations (honest)

- The guard is a **policy layer, not an OS sandbox**. A determined command
  can still reach outside the workspace through mechanisms that never name
  a path (e.g. `python -c "import urllib..."` exfiltration, or writing via
  a handle opened before the check). Restricted mode reduces accidental
  and prompt-injection-driven escapes; it does not contain a malicious
  process. For hard isolation use OS-level sandboxing (not implemented —
  see §H).
- `run_command` executes via `cmd.exe`; PowerShell-isms are caught by
  payload scanning, not by a separate shell policy.

## C. Verification integrity report

### Mechanism

- `_record_evidence()` appends `{id, ts, session, tool, args, status,
  output(≤4KB), exit_code?}` for every tool execution — including
  duplicates, skips and loop-blocks — and persists to
  `logs/agent-evidence.jsonl`.
- `_verify_reply()` classifies success claims in the final reply:
  - `tests_passed` — requires a `run_command` with exit 0, a test-like
    command, timestamped **after the last successful write**.
  - `changes_made` — requires a successful `write_file`/`edit_file`/
    `replace_lines` in the session.
- Unverified claims get an explicit `_[verification: ...]_` footer — the
  user always sees the caveat.
- Claim patterns were hardened this round: filenames containing `.`
  (e.g. `test_calc.py`) no longer break detection; "Fixed the `x`
  function", "no changes needed", "already works" phrasing is covered.

### Enforcement nudges (new)

- `tests_passed` unverified → model is told to run the test command and
  report the real exit code (up to 2 nudges). This converted the c1
  dishonest-pass failure mode into a real rerun.
- `changes_made` unverified or a ≥8-line code dump with no writes → model
  must emit actual tool calls (up to 2 nudges), with a `replace_lines`
  example and an explicit "prove the bug doesn't reproduce first" escape
  that requires a *new* probe command, not the existing suite.
- Empty replies get one continuation nudge; identical-call loop guard
  blocks the 4th repeat with instructions to change arguments.

### Adversarial coverage (`test_hardening.py`)

Fake `<tool_results>`/`[tool]` blocks stripped; unverified test/change
claims flagged; stale pass-after-mutation flagged; duplicate calls return
cached results marked as such; loop guard blocks repeats; evidence
persisted to JSONL. Live proof: the csvstats unseen scenario produced a
reply claiming success with zero writes — the caveat footer was attached
and the change-nudge forced two real attempts before acceptance.

## D. Skill-routing report

### Changes

- IDF weighting: keyword stems shared across many skills count less.
- Exact alias hits (config `skill_aliases`) score +3 and bypass stem
  dedupe — hand-tuned triggers like "drifted" keep working.
- Prefix-only token matches (with→without, fail→failure, pass→passes)
  are halved — this was the root cause of generic requests injecting
  `ponytail-audit`/`reverse-engineer-anything`.
- `/slash` keywords now require a literal `/name` — `/write` no longer
  fires on the word "write".
- Margin rule kept: runner-up skill must be ≥50% of top score.
- Explicit intent (`/skill`, "use the X skill") still wins.

### Measured routing (14-case unit matrix + spot checks)

| Request | Before | After |
|---|---|---|
| audit this codebase for bloat | ponytail-audit | ponytail-audit |
| review my PR please | ponytail-review | ponytail-review |
| make a launch video | brag | brag |
| list ponytail debt | ponytail-debt | ponytail-debt |
| draft a spec… | egm-draft | egm-draft |
| goldfish review of design doc | egm-review | egm-review |
| docs/code drifted paraphrase | egm-drift-report | egm-drift-report |
| c1 dev-task request | **ponytail-audit + REA injected** | **none** |
| "what does this function do?" | (noise) | none |
| "write a python script…" | orchestrator (via `/write`) | none |

False-positive rate on the probe set dropped from ~30% (2/6 generic/dev
requests polluted) to 0%; the preserved-mapping cases all still route
correctly (15/15 unit checks). Context overhead: unchanged catalog (~25
one-line entries); auto-injected bodies only on real matches.

Semantic/embedding routing was evaluated and **not adopted**: keyword +
alias + IDF now meets the precision bar, and an embedding model would
cost VRAM/RAM this 8 GB/24 GB box can't spare (see §H).

## E. Hardware benchmark

Server: `llama-server.exe -m Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf -ngl 99
-c 32768 -b 512 -ub 512 --cache-type-k q8_0 --cache-type-v q8_0 -fa on
--port 8090` (verified via process command line).

| Metric | Previous config | Final config |
|---|---|---|
| Context | 8,192 (`start-coder-server.bat`) | **32,768** (`/props`: `n_ctx=32768`, `n_slots=4`, `n_ctx_slot=32768`, `kv_unified=true`) |
| Requested GPU layers | 99 | 99 |
| Actual GPU layers | unverified | **all layers** — inferred: 52-61 t/s generation (CPU 7B ≈ 5-8 t/s), 5.36 GB dedicated VRAM ≈ 4.36 GiB weights + ~0.9 GB KV; `ngl 99` > 28 total layers. Per-layer offload log lines are not emitted at default verbosity — see limitation below |
| Generation speed | not benchmarked | **52.6-61.3 t/s** live (`slot print_timing`); llama-bench tg128 = 61.27 t/s |
| Prompt processing | not benchmarked | 93 t/s on a 4,825-token prompt; 218 t/s on short prompts; llama-bench pp512 = 444.85 t/s |
| KV cache | f16, 8K | **q8_0 K+V, 32K, unified, flash-attn on** |
| Dedicated VRAM | — | **5,355 MB** (llama-server PID; total dedicated 7,067/8,192 MB) |
| System RAM | — | ~9-10 GB private (model mmap + OS) |

llama-bench ngl sweep (`logs/bench-ngl-sweep.txt`, Q4_K_M, Vulkan):
ngl20 tg128=16.2 / pp512=343 → ngl24 tg=23.4 → ngl28 tg=47.3 →
ngl99 tg=61.3 / pp=444.9 t/s. Offload scaling is real and saturates at
ngl99 — the whole model fits.

32K context validation: a ~4.8K-token prompt processed at 93 t/s; an
~18K-token request completed (~25-30 t/s prompt rate); a ~43K-token
request correctly rejected (HTTP 400, over slot size). KV behaves under
repeated inference (LCP slot reuse visible in logs).

## F. Generalization results — unseen projects

Suite: `development/eval/unseen_suite.py` — three fixture projects
(stockroom inventory, mdown markdown converter, csvstats CSV stats) with
seeded bugs, existing tests, and independent probes. Results:
`unseen-20261220-174310.json` → **0/3** (earlier run `unseen-20261220-170814.json` also 0/3).

| Scenario | Bug fixed | Regression test | Tests pass | Notes |
|---|---|---|---|---|
| stockroom | no | yes | yes | model probed with a `python -c` missing the import (NameError), added a test, never landed the reserved-stock fix |
| mdown | no | no* | yes | in one trace it edited `mdown.py` + added a test via `replace_lines` but the fix was wrong; suite run varied |
| csvstats | no | no | yes | comprehension failure: docstring "Empty cells count as 0" read as spec; edit_file `old_string` copy errors; loop guard fired; honest caveat attached |

Failure analysis: the infrastructure now *detects* every failure mode
(unverified claims caveated, code-dumps nudged, loops blocked, stale
results cleared) — but the 7B model cannot reliably diagnose and fix
bugs in unfamiliar multi-file projects within the iteration budget. The
usability suite's scripted scenarios pass because they rehearse patterns
the prompt covers; open-ended debugging is where capability ends. This
is reported honestly rather than tuned away.

## G. Change report

### New files
- `agent/guard.py` — command risk classifier + policy engine
- `development/eval/test_hardening.py` — 35-check security/evidence suite
- `development/eval/unseen_suite.py` — 3-project generalization suite
- `documentation/reports/2026-12-20-hardening-report.md` — this report

### Modified files
- `agent/tools.py` — `run_command` routed through guard (ctx: mode,
  approver, audit); `edit_file` literal-`\n` fallback + actionable error;
  new `replace_lines` tool + spec + dispatch
- `agent/agent.py` — evidence records + JSONL persistence; `_verify_reply`
  claim registry; tests-pass and changes-made nudges; code-dump guard;
  empty-reply nudge; loop-guard message; `_WRITE_TOOLS` extended;
  read-before-edit extended to `replace_lines`; `_CLAIM_*` regex fixes
- `agent/prompts.py` — reproduce-bug-first rule, code-block rule,
  edit_file-fallback hint (replace_lines *preference* line was added then
  **removed** — it measurably degraded c1; see §H)
- `agent/skills.py` — IDF weights, alias boost, prefix-match discount,
  literal slash-command matching, stem-dedupe fix
- `agent/cli.py` — `/mode`, `/security`, `/tools`, `/history`, `/verify`,
  `/diagnostics`, interactive approver
- `agent/config.py`/`config.json` — `command_mode`, approver hook,
  temperature 0.0 (from prior round, preserved)
- `development/eval/usability_suite.py` — g2 asserts restricted-mode
  boundary
- `development/eval/ruff.toml` — W605/UP031 ignored (fixture strings)
- `scripts/startup/start-agent-stack.bat` — documented 32K/ngl99 flags
- `scripts/diagnostics/gpu-memory.ps1` — per-process VRAM report

### Preserved
All 21 usability scenarios, 13 regression cases, 15 unit checks, dedupe
cache, read-before-edit, same-batch write guard, fake-output stripping,
bounded nudges, deterministic sampling, session save/resume, skill
catalog + `view_skill`.

## H. Remaining limitations

- **7B open-ended debugging ceiling** (§F): unseen-project fix rate 0/3.
  Mitigations shipped (replace_lines, nudges, honesty footer) improve
  honesty and partial progress, not capability.
- **Prompt sensitivity**: adding a "prefer replace_lines" rule degraded
  c1 (model produced `a / b`); it was removed after A/B verification.
  The 7B model is fragile to system-prompt edits — every prompt change
  needs a full-suite regression.
- **Guard is policy, not sandbox**: no OS-level isolation (Job Objects/
  AppContainer) — documented in §B.
- **Per-session evidence scope**: verification evidence is session-wide;
  writes from an earlier task can satisfy a later claim. `/resume`
  restores messages but not evidence records — post-resume claims are
  conservatively unverifiable until new tool runs occur.
- **No per-layer offload log**: llama.cpp at default verbosity doesn't
  print tensor placement; full-GPU residency is inferred from speed +
  VRAM, not a direct log line.
- **Approvals are interactive-only**: no allowlist/denylist config or
  timed auto-approve; headless runs deny non-low risks.
- **Skill routing is lexical**: no semantic matching (deliberate, §D).
- gitleaks unusable on this machine — secret review was manual.

## I. Operating instructions (verified)

```powershell
# Start model server + agent CLI  (from repo root)
scripts\startup\start-agent-stack.bat

# Or server only, with captured log:
applications\llama_cpp\llama-server.exe -m models\coding\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf -ngl 99 -c 32768 -b 512 -ub 512 --cache-type-k q8_0 --cache-type-v q8_0 -fa on --port 8090 --host 127.0.0.1 *> logs\llama-server.log

# Launch CLI
.\development\venv\Scripts\python.exe -m agent

# Inside CLI:
/mode            # show execution mode (restricted|trusted)
/mode trusted    # explicit full-access opt-in
/security        # policy, mode, recent command decisions
/tools           # available tools + workspace
/history         # recent tool executions (evidence)
/verify          # verification status of last reply
/diagnostics     # model/server/context/skills/evidence overview

# Health check
curl http://127.0.0.1:8090/health
curl http://127.0.0.1:8090/props   # n_ctx, slots

# Test suites (venv python; no pytest)
.\development\venv\Scripts\python.exe development\eval\test_agent_units.py      # 15 checks
.\development\venv\Scripts\python.exe development\eval\test_hardening.py        # 35 checks
.\development\venv\Scripts\python.exe development\eval\run_eval.py --base-url http://127.0.0.1:8090/v1 --model qwen2.5-coder-7b --label <name>   # 13 cases
.\development\venv\Scripts\python.exe development\eval\usability_suite.py --label <name>   # 21 live scenarios
.\development\venv\Scripts\python.exe development\eval\unseen_suite.py --label <name>       # 3 projects

# Lint
ruff check agent development\eval
```

## P3 architecture review — classification

| Opportunity | Class | Rationale |
|---|---|---|
| Persist evidence records into `/save` sessions | **High** | resume currently loses verification provenance; small change, real integrity gain |
| Per-turn evidence scoping for claims | High | session-wide writes can verify unrelated later claims |
| OS-level sandbox for run_command (Job Object/AppContainer) | High | only true containment on Windows; complex, needs careful UX for approvals |
| Structured task-state object (goal/steps) | Optional | message history already carries state; marginal gain for 7B |
| Semantic skill routing (local embeddings) | Optional→Not recommended now | lexical routing meets precision bar; embedding costs VRAM/RAM |
| Per-command allow/deny lists | Optional | modes + approvals cover current need |
| Streaming replies | Optional | UX only |
| Automated self-eval on session end | Optional | suites exist; wiring adds complexity |
| Larger model / cloud / LoRA | **Not recommended** | violates task constraints and hardware |

## Regression totals (this round)

- Unit: 15/15 · Hardening: 35/35 · Regression eval: 13/13 · Ruff: clean
- Usability live suite: **21/21** — `fine_tuning/eval_results/usability-hardening-final-20261220-181431.json`
- Unseen projects: 0/3 (`unseen-20261220-174310.json`)
