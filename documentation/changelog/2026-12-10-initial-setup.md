# 2026-12-10 — Initial workstation setup

## Done
- Verified hardware: Win10 Pro 19045, Ryzen 5 5600G, RX 5700 XT (driver 26.10.1), ~20 GB usable RAM.
- Confirmed Vulkan works: RX 5700 XT detected by llama.cpp (Vulkan 1.4.315, no matrix cores, rebar on).
- Installed llama.cpp b13145 Vulkan Windows build -> applications/llama_cpp/.
- Created full project directory structure under E:\Ai_Model.
- Downloaded models (Q4_K_M):
  - coding/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf (4.68 GB, Apache-2.0)
  - general/Qwen3.5-4B-Q4_K_M.gguf (2.74 GB, Apache-2.0)
- Created Python 3.11 venv (development/venv): transformers 5.27, peft 0.22, datasets 5.2, hf_hub 2.6.
- Created isolated aider venv (development/venv-aider): aider-chat 0.86.2 (pins old deps; cannot share venv).
- Installed VS Code extension Continue v2.0.0; wrote ~/.continue/config.yaml for local endpoints.
- Startup scripts: scripts/startup/start-coder-server.bat (:8080), start-general-server.bat (:8081), aider-local.bat.
- Benchmark + functional tests passed (see README).

## Known issues / notes
- aider-chat 0.86.2 hard-pins huggingface-hub==1.4.1, tokenizers==0.22.2, numpy==1.26.4 — incompatible with transformers 5.x. Kept in separate venv.
- RX 5700 XT exposes no matrix cores via Vulkan; still achieved 63 t/s (7B) / 85 t/s (4B) generation.
- ~5.6 GB RAM free with coder server loaded at ctx 8192 — close heavy apps before use.
- Qwen3.5-4B is multimodal; GGUF text works. Vision requires mmproj (not downloaded).
- GPU fine-tuning not feasible (no CUDA/ROCm); LoRA limited to small CPU experiments.
- Debugging test showed 7B model misses subtle bugs — calibrate expectations vs cloud models.
