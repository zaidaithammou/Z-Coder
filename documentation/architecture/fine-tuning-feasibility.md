# Fine-Tuning on This Hardware — Feasibility & Methods

## Hardware reality check

| Resource | Available for training |
|---|---|
| GPU | RX 5700 XT 8 GB — **no CUDA, no ROCm on RDNA1/Windows**. Vulkan is inference-only in llama.cpp; PyTorch has no usable AMD Windows backend for training. |
| RAM | ~20 GB usable total; ~9-12 GB realistically free after closing browsers/servers |
| CPU | Ryzen 5 5600G, 6c/12t — all training is CPU-bound |

**Conclusion: GPU training is not possible. CPU LoRA only, and only for small models.**

## Memory math (bf16 weights, LoRA r=8 all-linear, seq 512, batch 1, grad checkpointing)

| Base model | Weights (bf16) | Est. total RAM | Verdict |
|---|---|---|---|
| Qwen2.5-Coder-0.5B | ~1.0 GB | ~3 GB | comfortable |
| Qwen2.5-Coder-1.5B | ~3.1 GB | ~6-8 GB | works (this experiment) |
| Qwen2.5-Coder-3B | ~6.2 GB | ~11-13 GB | marginal, close everything else |
| Qwen2.5-Coder-7B | ~15 GB (bf16) | ~20+ GB | **not feasible** in fp32/bf16 |
| Qwen3.5-4B | ~8.4 GB | ~14-16 GB | marginal; arch support in transformers unverified |

Notes:
- fp32 doubles weight memory — always use `--dtype bfloat16` on this machine.
- QLoRA/8-bit needs bitsandbytes; CPU support is experimental — not relied upon here.
- Alternative backends (ROCm on Windows for RDNA1, DirectML, ZLUDA) are dead ends or unmaintained for this GPU. Don't pursue.

## Speed reality

CPU training throughput on the 5600G is roughly **1-4 s per step** at seq 512 / batch 1 for a 1.5B model (measured: see experiment.json train_time_s). A 30-step run takes tens of minutes, not seconds. Plan experiments in tens of steps, not thousands.

## Deployment path: LoRA adapter -> GGUF -> llama.cpp (verified)

llama.cpp supports PEFT LoRA adapters natively at inference time — **no merge or re-quantization of the base model needed**:

1. Train adapter with `train_lora.py` -> `fine_tuning/lora/<exp>/` (adapter_model.safetensors + adapter_config.json)
2. Convert to GGUF using llama.cpp's `convert_lora_to_gguf.py` (source cloned at `applications/llama_cpp_src/`):

   ```bat
   development\venv\Scripts\python.exe applications\llama_cpp_src\convert_lora_to_gguf.py ^
       fine_tuning\lora\<exp> --base <hf-base-model-dir> --outfile fine_tuning\lora\<exp>.gguf --outtype f16
   ```

   (`--base` needs only the HF config files; the base weights are not required. `gguf` python package may need `pip install gguf`.)

3. Serve with the adapter:

   ```bat
   applications\llama_cpp\llama-server.exe -m models\coding\<base>.gguf --lora fine_tuning\lora\<exp>.gguf ...
   ```

   `--lora` is repeatable and supports `--lora-scaled <file> <scale>` for strength tuning. Hot-reload is supported by llama-server.

**Compatibility caveats:**
- The adapter must be trained against the *same architecture* as the GGUF base. An adapter trained on Qwen2.5-Coder-1.5B will NOT work on the 7B GGUF.
- llama.cpp LoRA support covers Qwen2-family and newer Qwen3/3.5 archs (per llama.cpp docs, qwen-family supported).
- GGUF adapters are not quantization-aware; use f16/f32 outtype for fidelity.

## Versioning / rollback

- Base GGUFs in `models/` are never modified.
- Adapters live separately in `fine_tuning/lora/<experiment-name>/`.
- Eval results in `fine_tuning/eval_results/<label>.json` — always labeled (`base-*`, `lora-*`).
- Rollback = simply don't pass `--lora`, or point the server at the unmodified base GGUF.
