"""Small-scale CPU LoRA fine-tuning experiment.

Trains a LoRA adapter on a JSONL instruction dataset using HF transformers+peft
on CPU. Saves the adapter (not merged weights) to fine_tuning/lora/<name>.

Usage:
    python train_lora.py --base models/experimental/Qwen2.5-Coder-1.5B-Instruct-hf \
        --data fine_tuning/datasets/seed_coding_instruct \
        --out fine_tuning/lora/exp001-seed-v1 \
        --epochs 2 --max-steps 30 --seq-len 512 --batch-size 1
"""
import argparse, json, os, random, sys, time

import torch
from torch.utils.data import Dataset

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def format_example(tokenizer, rec, seq_len):
    messages = [
        {"role": "user", "content": rec["instruction"] + ("\n\n" + rec["input"] if rec.get("input") else "")},
        {"role": "assistant", "content": rec["output"]},
    ]
    text = tokenizer.apply_chat_template(messages, tokenize=False)
    enc = tokenizer(text, truncation=True, max_length=seq_len)
    ids = enc["input_ids"]
    labels = ids.copy()
    # mask prompt tokens: find where assistant content starts
    prompt_text = tokenizer.apply_chat_template(messages[:1], tokenize=False)
    prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    # safer: mask everything up to last occurrence of the assistant header is fragile;
    # use simple approach: supervise only the tail portion
    mask_at = max(0, len(ids) - len(tokenizer(rec["output"], add_special_tokens=False)["input_ids"]) - 8)
    labels = [-100] * mask_at + ids[mask_at:]
    return {"input_ids": ids, "labels": labels}


class JsonlDataset(Dataset):
    def __init__(self, path, tokenizer, seq_len):
        self.rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        self.tok, self.seq_len = tokenizer, seq_len

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        return format_example(self.tok, self.rows[i], self.seq_len)


def collate(batch, pad_id):
    maxlen = max(len(b["input_ids"]) for b in batch)
    input_ids, labels, attn = [], [], []
    for b in batch:
        pad = maxlen - len(b["input_ids"])
        input_ids.append(b["input_ids"] + [pad_id] * pad)
        labels.append(b["labels"] + [-100] * pad)
        attn.append([1] * len(b["input_ids"]) + [0] * pad)
    return {"input_ids": torch.tensor(input_ids), "labels": torch.tensor(labels),
            "attention_mask": torch.tensor(attn)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--data", required=True, help="dataset dir containing train.jsonl/val.jsonl")
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--seq-len", type=int, default=512)
    ap.add_argument("--batch-size", type=int, default=1)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--lora-r", type=int, default=8)
    ap.add_argument("--lora-alpha", type=int, default=16)
    ap.add_argument("--dtype", default="float32", choices=["float32", "bfloat16"])
    args = ap.parse_args()

    from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments
    from peft import LoraConfig, get_peft_model

    torch.manual_seed(42)
    random.seed(42)

    tok = AutoTokenizer.from_pretrained(args.base)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        args.base, dtype=getattr(torch, args.dtype), device_map="cpu")
    model.config.use_cache = False
    model.gradient_checkpointing_enable()

    lora = LoraConfig(r=args.lora_r, lora_alpha=args.lora_alpha,
                      target_modules="all-linear", lora_dropout=0.0,
                      bias="none", task_type="CAUSAL_LM")
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    train_path = os.path.join(args.data, "train.jsonl")
    ds = JsonlDataset(train_path, tok, args.seq_len)

    def lc(batch):
        return collate(batch, tok.pad_token_id)

    targs = TrainingArguments(
        output_dir=os.path.join(ROOT, args.out),
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=4,
        num_train_epochs=args.epochs,
        max_steps=args.max_steps,
        learning_rate=args.lr,
        logging_steps=5,
        save_strategy="no",
        report_to=[],
        bf16=False, fp16=False,
        dataloader_num_workers=0,
    )
    trainer = Trainer(model=model, args=targs, train_dataset=ds,
                      data_collator=lc)
    t0 = time.time()
    trainer.train()
    print(f"train time: {time.time()-t0:.0f}s")

    outdir = os.path.join(ROOT, args.out)
    os.makedirs(outdir, exist_ok=True)
    model.save_pretrained(outdir)
    tok.save_pretrained(outdir)
    with open(os.path.join(outdir, "experiment.json"), "w") as f:
        json.dump({"base": args.base, "data": args.data, "args": vars(args),
                   "train_time_s": round(time.time() - t0)}, f, indent=2)
    print("saved adapter to", outdir)


if __name__ == "__main__":
    sys.exit(main())
