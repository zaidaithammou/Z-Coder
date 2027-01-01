# Local AI Workstation

A local-first AI development environment optimized for an AMD RX 5700 XT (8 GB VRAM) + Ryzen 5 5600G + 24 GB RAM Windows 10 machine.

## Quick start (fresh clone)

The repo contains source, scripts, docs, and eval data only. These pieces are intentionally not committed (size or third-party binaries) and must be provided locally:

| Needed | Where to get it | Expected location |
|---|---|---|
| GGUF model weights | `bartowski/Qwen2.5-Coder-7B-Instruct-GGUF` (Q4_K_M) | `models/coding/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf` |
| llama.cpp (Vulkan) Windows build | https://github.com/ggml-org/llama.cpp/releases | `applications/llama_cpp/llama-server.exe` |
| Python deps | `pip install -r requirements.txt` in a venv | any venv |

Then either run the bundled launcher (`scripts\startup\start-agent-web.bat`, which auto-starts llama-server on :8090 if the expected paths above exist) or start the pieces yourself:

```bat
:: 1. model server (OpenAI-compatible API on :8090)
applications\llama_cpp\llama-server.exe -m models\coding\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf -ngl 99 -c 32768 -b 512 -ub 512 --cache-type-k q8_0 --cache-type-v q8_0 -fa on --port 8090 --host 127.0.0.1

:: 2. agent web UI on :8091
python -m agent.webui
```

### Release build

Prebuilt Windows packages are on the [Releases](https://github.com/zaidaithammou/Z-Pulse/releases) page (`zcoder-vX.Y.Z-windows.zip`). Extract and run `zcoder.exe`; it serves the UI at http://127.0.0.1:8091 and opens it in your browser. The model itself is not in the repo or the zip (4.7 GB): open Settings in the app and click **Download model** to fetch Qwen2.5-Coder-7B Q4_K_M from Hugging Face into `models/coding/` with live progress, or download it manually. You still need a running llama-server on `127.0.0.1:8090` (any install works), or place `llama-server.exe` under `applications/llama_cpp/` and the model under `models/coding/` inside the extracted folder for auto-start. Voice input additionally requires `faster-whisper` + `av` (bundled in the release exe; `pip install faster-whisper av` for source runs).

## Hardware

| Component | Spec |
|---|---|
| OS | Windows 10 Pro 19045 (x64) |
| CPU | AMD Ryzen 5 5600G (6c/12t) |
| GPU | AMD Radeon RX 5700 XT, 8 GB VRAM, RDNA1 |
| RAM | 24 GB (~20 GB usable; iGPU reserves some) |
| Storage | E: 528 GB free (models live here) |

## Acceleration strategy

- **llama.cpp Vulkan backend** is the primary inference path. ROCm is not viable on RDNA1 under Windows; CUDA is unavailable.
- RX 5700 XT has **no matrix cores** exposed to Vulkan (`int dot: 0`), so expect partial GPU offload — CPU handles a large share of compute. Use `-ngl` tuning to balance VRAM/RAM.
- Quantized GGUF models (Q4_K_M) are the standard format.

## Installed software

| Tool | Version | Location |
|---|---|---|
| llama.cpp (Vulkan) | b13145 (v1.1.1-dev) | `applications/llama_cpp/` |
| Python | 3.11.9 (venv) | `development/venv/` |
| Python packages | transformers 5.27, peft 0.22, datasets 5.2, hf_hub 2.6, accelerate | venv |
| Git | 2.55.0 | system |
| VS Code | 1.149.0 | system |

Not installed (evaluated, deferred): Ollama (CPU-only on AMD Windows — redundant with llama.cpp Vulkan), LM Studio (optional GUI, can be added later), ComfyUI (Phase 5).

## Models

| Role | Model | Quant | Repo | License | Path |
|---|---|---|---|---|---|
| Coding | Qwen2.5-Coder-7B-Instruct | Q4_K_M | bartowski/Qwen2.5-Coder-7B-Instruct-GGUF | Apache-2.0 | `models/coding/` |
| General/multimodal | Qwen3.5-4B | Q4_K_M | unsloth/Qwen3.5-4B-GGUF | Apache-2.0 | `models/general/` |

Notes:
- "Qwen3.5" is real — Qwen released a 3.5 family (0.8B–397B). Qwen3.5-4B is natively multimodal (image-text-to-text); GGUF text inference works, vision needs an mmproj file (not yet downloaded).
- Qwen2.5-Coder-7B chosen over Qwen3-Coder-30B-A3B (MoE, too large for 8 GB VRAM + ~20 GB RAM at usable quant) and Qwen3-Coder-Next (too new/large).

## Usage

### Start the coding model server (OpenAI-compatible API on :8080)

```bat
applications\llama_cpp\llama-server.exe -m models\coding\Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf -ngl 99 -c 8192 --port 8080
```

### Chat CLI

```bat
applications\llama_cpp\llama-cli.exe -m models\general\Qwen3.5-4B-Q4_K_M.gguf -ngl 99 -c 8192
```

### GPU layer tuning

`-ngl 99` offloads everything that fits. If VRAM overflows or the iGPU/display stutters, reduce to `-ngl 20`–`40` or use `--n-cpu-moe` style splits. Benchmark with `llama-bench.exe -m <model> -ngl 99`.

## Measured performance (llama-bench, -ngl 99, Vulkan)

| Model | Prompt processing | Generation |
|---|---|---|
| Qwen2.5-Coder-7B Q4_K_M | 456 t/s | 63 t/s |
| Qwen3.5-4B Q4_K_M | 836 t/s | 85 t/s |

Functional test: OpenAI-compatible `/v1/chat/completions` verified — code generation works. A debugging review test showed the 7B model gives generic feedback and can miss subtle bugs; it is a useful assistant, not a replacement for frontier models.

## Local agent (Codex-like CLI)

`agent/` is a Python agent (stdlib core; `aiohttp` for the web UI) that wraps llama-server's OpenAI API
with file/shell tools and an auto-loading skill system distilled from the
project-engineering-orchestrator.

```bat
development\venv\Scripts\python.exe -m agent
```

- Tools: `read_file`, `write_file`, `edit_file`, `list_dir`, `glob`, `grep`,
  `run_command`, `web_fetch`, `view_skill` — all file access confined to the
  workspace root.
- Skills: scans `.devin/skills`, `.agents/skills`, `~/.agents/skills`, and
  `%APPDATA%\devin\skills` for `SKILL.md` files (25 discovered). Matching
  skills are auto-injected into context per request; `/skills`, `/skill`,
  `/model`, `/status`, `/clear` are available in the REPL.
- Config: `agent/config.json` (base_url, model, context, skill tuning).
- Launchers: `scripts\startup\start-agent-stack.bat` (auto-reuses a healthy
  server), `scripts\startup\stop-agent-server.bat`.
- Evals: `development\eval\test_agent_units.py` (15 unit tests, no server
  needed) and `development\eval\agent_eval.py` (live scenarios: file tasks,
  multi-turn memory, error recovery, long context).

**Port note (2026-12-20):** `:8080` is held persistently by Steam's
`steamwebhelper.exe` (PID varies) — it is not a transient conflict. The agent
stack deliberately uses `:8090`. To reclaim 8080 you would have to stop Steam.

**Verified server config (2026-12-20):** `-ngl 99 -c 32768 -b 512 -ub 512
--cache-type-k q8_0 --cache-type-v q8_0` — full GPU offload at the model's
native 32K context (~6.7 GB VRAM dedicated, ~35 t/s generation). Requires
~6.9 GB free VRAM at startup; if it fails with `ErrorOutOfDeviceMemory`,
close GPU-heavy apps or fall back to `-ngl 20 -c 8192` (measured 16 t/s tg)
or `-c 16384` with the same KV-quant flags. Qwen2.5's native context is
32768; beyond that needs YaRN rope scaling (quality trade-off, untested).

KV-cache quantization (`q8_0`) halves KV memory with negligible quality loss
and is what makes 32K fit; `-b 512 -ub 512` shrinks the compute buffer that
was failing at c16384 with default batch.

## Coding assistants

- **Continue** (VS Code extension v2.0.0) installed; config at `~/.continue/config.yaml` points to the local servers.
- **Aider** 0.86.2 installed in isolated venv `development/venv-aider` (it pins ancient deps — cannot share the ML venv). Launch via `scripts/startup/aider-local.bat`.

## Python environments

- `development/venv` — ML/fine-tuning: transformers 5.27, peft 0.22, datasets 5.2, hf_hub 2.6, accelerate. Activate: `development\venv\Scripts\activate`
- `development/venv-aider` — aider-chat only (isolated due to pinned deps).

Note: GPU fine-tuning is effectively unavailable (no CUDA/ROCm on RDNA1/Windows); only small CPU LoRA experiments are realistic.

## Directory layout

See folder tree: `models/` (weights), `applications/` (runtimes), `development/` (venv, coding assistant), `fine_tuning/` (datasets, adapters, scripts), `configuration/` (model configs, prompts), `scripts/` (install/maintenance/diagnostics), `documentation/`, `logs/`.

## Status / changelog

See `documentation/changelog/` and `logs/`.
