#!/usr/bin/env python3
"""
Label the state bills with a saved fine-tuned model (finetune_topics.py --save-model), without retraining.

The model is trained on federal bills only, so a change to the state inputs (build_topic_data.py --only state) needs
new state predictions, not a new model. Output has the same format as finetune_topics.py's state_predictions.csv.gz:
bill_id, pred, prob, pred2, prob2. Runs on CUDA, Apple MPS or CPU; float32 (finetune_topics.py predicts in float16 on
CUDA; on the 3,430 bills checked on 2026-12-03 the top label was the same for all).

Resumable: finished batches are kept in <out>.part.csv and skipped on restart.

USAGE (from the repo root):
  python3 replication/scripts/topics/predict_state_topics.py --model topic_runs_out_v1/size_all_s1/model \
      --out topic_runs_out/size_all_s1/state_predictions.csv.gz
"""

import argparse
import csv
import gzip
import os
import sys
import time

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_topic_data import CURRENT, RETIRED  # noqa: E402

csv.field_size_limit(sys.maxsize)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", default="topics_data/state_topic_data.csv.gz")
    ap.add_argument("--max-len", type=int, default=512)
    ap.add_argument("--batch", type=int, default=16)
    a = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(a.model)
    model = AutoModelForSequenceClassification.from_pretrained(a.model).eval()
    labels = CURRENT + (RETIRED if model.config.num_labels == len(CURRENT) + len(RETIRED) else [])
    assert model.config.num_labels == len(labels), "model's label count does not match the label lists"
    device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    model.to(device)

    with gzip.open(a.data, "rt", newline="", encoding="utf-8") as f:
        rows = [(r["bill_id"], r["title"] or "", r["body"] or "") for r in csv.DictReader(f)]
    part = a.out + ".part.csv"
    done = set()
    if os.path.exists(part):
        with open(part, newline="", encoding="utf-8") as f:
            done = {r[0] for r in csv.reader(f)}
    todo = [r for r in rows if r[0] not in done]
    print(f"{len(rows):,} bills, {len(done):,} already labeled, {len(todo):,} to go, on {device}", flush=True)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    t0 = time.time()
    with open(part, "a", newline="", encoding="utf-8") as g, torch.no_grad():
        w = csv.writer(g, lineterminator="\n")
        for i in range(0, len(todo), a.batch):
            b = todo[i:i + a.batch]
            enc = tok([x[1] for x in b], [x[2] or "." for x in b], truncation="longest_first", max_length=a.max_len,
                      padding=True, return_tensors="pt").to(device)
            pr = torch.softmax(model(**enc).logits.float(), -1)
            top = torch.topk(pr, 2, dim=-1)
            for (bid, _, _), (i1, i2), (p1, p2) in zip(b, top.indices.tolist(), top.values.tolist()):
                w.writerow([bid, labels[i1], f"{p1:.4f}", labels[i2], f"{p2:.4f}"])
            g.flush()
            n = i + len(b)
            if n % (a.batch * 200) < a.batch:
                rate = n / (time.time() - t0)
                print(f"  {n:,}/{len(todo):,}  {rate:.1f} bills/s, ~{(len(todo) - n) / rate / 60:.0f} min left", flush=True)

    with open(part, newline="", encoding="utf-8") as f:
        got = {r[0]: r for r in csv.reader(f)}
    missing = [bid for bid, _, _ in rows if bid not in got]
    if missing:
        sys.exit(f"{len(missing)} bills without a label; run again")
    with gzip.open(a.out + ".tmp", "wt", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["bill_id", "pred", "prob", "pred2", "prob2"])
        for bid, _, _ in rows:                 # same order as the data file
            w.writerow(got[bid])
    os.replace(a.out + ".tmp", a.out)
    os.remove(part)
    print(f"Wrote {a.out}: {len(rows):,} bills", flush=True)


if __name__ == "__main__":
    main()
