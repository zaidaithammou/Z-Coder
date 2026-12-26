"""Dataset preparation pipeline for local fine-tuning.

Validates JSONL instruction datasets, scans for secrets, normalizes schemas,
and produces deterministic train/validation splits.

Accepted input schema (one JSON object per line):
    {"instruction": str, "input": str (optional), "output": str}
    or chat format: {"messages": [{"role": ..., "content": ...}, ...]}

Usage:
    python prepare_dataset.py --in raw/file.jsonl [more.jsonl ...]
        --out fine_tuning/datasets/processed/my_dataset
        [--val-frac 0.1] [--seed 42]
"""
import argparse, hashlib, json, os, random, re, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATASETS = os.path.join(ROOT, "fine_tuning", "datasets")

SECRET_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9]{20,}"), "openai-style key"),
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "github PAT"),
    (re.compile(r"hf_[A-Za-z0-9]{20,}"), "huggingface token"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "aws key id"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"(?i)(api[_-]?key|password|secret|token)\s*[:=]\s*['\"][^'\"]{8,}['\"]"), "credential assignment"),
]

REQUIRED = ("instruction", "output")


def norm_record(obj):
    """Return normalized {instruction, input, output} or None."""
    if "messages" in obj:
        msgs = obj["messages"]
        instr = next((m["content"] for m in msgs if m["role"] == "user"), "")
        out = next((m["content"] for m in reversed(msgs) if m["role"] == "assistant"), "")
        system = next((m["content"] for m in msgs if m["role"] == "system"), "")
        return {"instruction": (system + "\n\n" + instr).strip(), "input": "", "output": out}
    if all(k in obj for k in REQUIRED):
        return {"instruction": str(obj["instruction"]),
                "input": str(obj.get("input", "")),
                "output": str(obj["output"])}
    return None


def scan_secrets(text):
    return [name for pat, name in SECRET_PATTERNS if pat.search(text)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inputs", nargs="+", required=True)
    ap.add_argument("--out", required=True, help="output dataset name/dir under fine_tuning/datasets")
    ap.add_argument("--val-frac", type=float, default=0.1)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    outdir = args.out if os.path.isabs(args.out) else os.path.join(DATASETS, args.out)
    os.makedirs(outdir, exist_ok=True)

    seen, records, dropped = set(), [], {"bad_json": 0, "bad_schema": 0, "secret": 0, "dup": 0}
    for path in args.inputs:
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    dropped["bad_json"] += 1
                    continue
                rec = norm_record(obj)
                if rec is None or not rec["output"].strip():
                    dropped["bad_schema"] += 1
                    continue
                hits = scan_secrets(rec["instruction"] + rec["input"] + rec["output"])
                if hits:
                    dropped["secret"] += 1
                    continue
                h = hashlib.sha256(
                    (rec["instruction"] + "|" + rec["input"] + "|" + rec["output"]).encode()
                ).hexdigest()
                if h in seen:
                    dropped["dup"] += 1
                    continue
                seen.add(h)
                records.append(rec)

    random.Random(args.seed).shuffle(records)
    n_val = max(1, int(len(records) * args.val_frac)) if len(records) > 10 else 0
    val, train = records[:n_val], records[n_val:]

    for name, rows in (("train.jsonl", train), ("val.jsonl", val)):
        with open(os.path.join(outdir, name), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    manifest = {"total": len(records), "train": len(train), "val": len(val),
                "dropped": dropped, "seed": args.seed,
                "sources": args.inputs}
    with open(os.path.join(outdir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    sys.exit(main())
