#!/usr/bin/env python3
"""
Fine-tune ModernBERT on Congress.gov policy areas using the FULL text of each federal bill, then label every state bill
from its full text. One run: the model that labels Table 6 from Dataverse version 3.0 (chosen 2026-12-21 over the
512-token RoBERTa run size_all_s1 after compare_topic_models.py; the size and time windows stay with RoBERTa,
finetune_topics.py).

Why another model: RoBERTa reads 512 tokens, so most bills were labeled from their opening. ModernBERT-base reads 8,192.

How a whole bill is read:
  - A bill that fits is one input: title [SEP] body.
  - A longer bill is cut into consecutive sections that together cover the whole body, each with the title in front.
    Prediction: every section is labeled and the probabilities are averaged, weighted by section length.
    Training: one section per epoch, drawn at random (so later sections are seen in training too).
  - Titles are cut at TITLE_TOKENS tokens (a few state titles run to pages; the bill text follows anyway).

Everything else follows the RoBERTa run it is compared with (size_all_s1): same bills, same hash split (10% test, 3%
validation), 33 labels, 3 epochs, 16 bills per step, AdamW 2e-5, weight decay 0.01, 6% warmup, clipping at 1.0, best
epoch by validation macro-F1. Long bills take a lot of memory, so the 16 bills of a step are run in smaller groups of
similar length (--tokens) and their gradients added up; the step is the same.

Restartable: tokenized texts, training state (every --save-every steps and after each epoch) and predictions are
kept, and the same command carries on where it stopped (with the same bill order, sections and dropout).

Inputs (build_topic_fulltext.py): topics_data/federal_topic_fulltext.csv.xz, topics_data/state_topic_fulltext.csv.xz
Outputs in <out>/<run-id>/ (same format as finetune_topics.py, plus n_tokens and n_sections):
  metrics.json, federal_val_predictions.csv, federal_test_predictions.csv, state_predictions.csv.gz, model/

USAGE (from the repo root; run_modernbert.sh wraps these)
  python3 replication/scripts/topics/finetune_topics_long.py --smoke          # tiny check, a few minutes
  python3 replication/scripts/topics/finetune_topics_long.py --time-only      # full data, 150 steps: estimates the run
  python3 replication/scripts/topics/finetune_topics_long.py                  # the run
"""

import argparse
import csv
import gzip
import json
import lzma
import os
import random
import shutil
import sys
import time

import numpy as np
import torch
import torch.nn.functional as F
from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

csv.field_size_limit(sys.maxsize)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_topic_data import CURRENT  # noqa: E402
from finetune_topics import macro_f1, split_of  # noqa: E402

TITLE_TOKENS = 1024
WARMUP = 0.06


# ---------------------------------------------------------------- tokenized texts on disk

def tokenize(kind, src, dst, tok, smoke):
    """One flat uint16 file of token ids per kind, plus a .json with bill ids, labels and offsets. Made once."""
    meta_path = dst + ".json"
    stamp = [os.path.getsize(src), tok.name_or_path, TITLE_TOKENS, smoke]
    if os.path.exists(meta_path):
        meta = json.load(open(meta_path))
        if meta["stamp"] == stamp:
            return meta
    assert len(tok) < 65536
    print(f"Tokenizing the {kind} bills (once) ...", flush=True)
    meta = {"stamp": stamp, "bill_id": [], "label": [], "congress": [], "title": [], "body": []}
    pos, t0, buf = 0, time.time(), []

    def flush(g):
        nonlocal pos
        if not buf:
            return
        ti = tok([r["title"] or "." for r in buf], add_special_tokens=False, truncation=True,
                 max_length=TITLE_TOKENS)["input_ids"]
        bo = tok([r["body"] or "." for r in buf], add_special_tokens=False, verbose=False)["input_ids"]
        for r, a, b in zip(buf, ti, bo):
            np.asarray(a + b, dtype=np.uint16).tofile(g)
            meta["bill_id"].append(r["bill_id"])
            meta["label"].append(r.get("label", ""))
            meta["congress"].append(r.get("congress", ""))
            meta["title"].append([pos, pos + len(a)])
            meta["body"].append([pos + len(a), pos + len(a) + len(b)])
            pos += len(a) + len(b)
        buf.clear()

    with lzma.open(src, "rt", newline="", encoding="utf-8") as f, open(dst + ".bin", "wb") as g:
        chars = 0
        for i, r in enumerate(csv.DictReader(f)):
            if smoke and i >= smoke:
                break
            buf.append(r)
            chars += len(r["body"])
            if len(buf) >= 500 or chars > 20_000_000:      # bounded by size too: some bills run to millions of characters
                flush(g)
                chars = 0
            if i and i % 20000 == 0:
                print(f"  {i:,} ({time.time() - t0:.0f}s)", flush=True)
        flush(g)
    json.dump(meta, open(meta_path + ".tmp", "w"))
    os.replace(meta_path + ".tmp", meta_path)
    print(f"  {len(meta['bill_id']):,} bills, {pos:,} tokens ({time.time() - t0:.0f}s)", flush=True)
    return meta


class Bills:
    def __init__(self, meta, path, tok, max_len):
        self.m, self.max_len = meta, max_len
        self.ids = np.memmap(path + ".bin", dtype=np.uint16, mode="r")
        self.cls, self.sep, self.pad = tok.cls_token_id, tok.sep_token_id, tok.pad_token_id

    def room(self, i):
        a, b = self.m["title"][i]
        return self.max_len - 3 - min(b - a, self.max_len // 4)

    def n_tokens(self, i):
        return self.m["body"][i][1] - self.m["title"][i][0] + 3

    def n_sections(self, i):
        a, b = self.m["body"][i]
        return max(1, -(-(b - a) // self.room(i)))

    def length(self, i, s):
        return len(self.get(i, s))

    def get(self, i, s):
        """Token ids of section s of bill i. Sections are equal in length (to within a token), and cover the body."""
        ta, tb = self.m["title"][i]
        tb = min(tb, ta + self.max_len // 4)
        a, b = self.m["body"][i]
        k = self.n_sections(i)
        lo, hi = a + (b - a) * s // k, a + (b - a) * (s + 1) // k
        return np.concatenate([[self.cls], self.ids[ta:tb], [self.sep], self.ids[lo:hi], [self.sep]]).astype(np.int64)

    def collate(self, items, device):
        seqs = [self.get(i, s) for i, s in items]
        n = max(len(x) for x in seqs)
        n = -(-n // 64) * 64 if n <= self.max_len - 64 else n      # few distinct shapes
        ids = np.full((len(seqs), n), self.pad, dtype=np.int64)
        mask = np.zeros((len(seqs), n), dtype=np.int64)
        for j, x in enumerate(seqs):
            ids[j, :len(x)], mask[j, :len(x)] = x, 1
        return torch.from_numpy(ids).to(device), torch.from_numpy(mask).to(device)


def groups(items, lengths, budget):
    """Split items (sorted by length) into groups whose padded size stays within `budget` tokens."""
    order = sorted(range(len(items)), key=lambda j: -lengths[j])
    out, cur, top = [], [], 0
    for j in order:
        if cur and (len(cur) + 1) * top > budget:
            out.append(cur)
            cur = []
        if not cur:
            top = lengths[j]
        cur.append(items[j])
    return out + [cur] if cur else out


# ---------------------------------------------------------------- number format

def finite_masks(model):
    """Keep padding from turning into NaN on a GPU. The library blocks attention with the lowest float32 value, which
    becomes minus infinity in bfloat16. Padding more than 64 tokens past a bill's end then has nothing left to attend
    to, and the softmax of an all-blocked row is NaN. -10,000 blocks just as fully (its weight is exactly 0) and stays
    finite. Full-precision results are unchanged."""
    original = model.model._update_attention_mask
    model.model._update_attention_mask = lambda *x, **k: tuple(m.clamp(min=-1e4) for m in original(*x, **k))
    return original


def compare_formats(model, original, bills, train, y, device, budget):
    """Short test only: the same bills in full precision and in bfloat16. Prints whether loss and gradients agree."""
    pick = sorted(train, key=bills.n_tokens)
    pick = [pick[int(q * (len(pick) - 1))] for q in (0.02, 0.2, 0.4, 0.6, 0.8, 0.9)]
    ids, mask = bills.collate([(i, 0) for i in pick], device)
    ids, mask = ids[:, :budget // len(pick)], mask[:, :budget // len(pick)]
    target = torch.tensor([y[i] for i in pick], device=device)
    fixed = model.model._update_attention_mask

    def run(amp):
        model.zero_grad()
        for rep in range(2):                              # the second one is timed
            if device == "cuda":
                torch.cuda.synchronize()
            t = time.time()
            model.zero_grad()
            with torch.autocast(device_type=device, dtype=torch.bfloat16, enabled=amp):
                logits = model(input_ids=ids, attention_mask=mask).logits
            loss = F.cross_entropy(logits.float(), target)
            loss.backward()
            value = loss.item()
        return value, [p.grad.float().cpu() for p in model.parameters()], time.time() - t

    model.eval()
    print(f"Number format check (torch {torch.__version__}), bills of {mask.sum(1).tolist()} tokens:", flush=True)
    l32, g32, t32 = run(False)
    l16, g16, t16 = run(True)
    model.model._update_attention_mask = original
    l_old, g_old, _ = run(True)
    model.model._update_attention_mask = fixed
    model.zero_grad()
    norm = lambda g: sum(x.pow(2).sum() for x in g).sqrt().item()
    cos = sum((a * b).sum() for a, b in zip(g32, g16)).item() / (norm(g32) * norm(g16))
    each = [F.cosine_similarity(a.flatten(), b.flatten(), 0).item() for a, b in zip(g32, g16)]
    bad = lambda g: sum(not bool(x.isfinite().all()) for x in g)
    print(f"  full precision: loss {l32:.4f}, {t32:.2f} s, bad gradients {bad(g32)}\n"
          f"  bfloat16:       loss {l16:.4f}, {t16:.2f} s, bad gradients {bad(g16)}\n"
          f"  bfloat16 without the padding fix: loss {l_old:.4f}, bad gradients {bad(g_old)}\n"
          f"  gradient agreement, 1 = same: overall {cos:.3f}, median layer {np.median(each):.3f}, "
          f"lowest {min(each):.3f}; size {norm(g16) / norm(g32):.3f}", flush=True)


# ---------------------------------------------------------------- prediction

def predict(model, bills, idx, device, amp, budget, part=None):
    """idx -> averaged probabilities (len(idx) x labels) over all sections. `part` keeps finished bills (restartable)."""
    model.eval()
    done = {}
    if part and os.path.exists(part):
        with open(part) as f:
            for line in f:
                try:
                    r = json.loads(line)
                    done[r[0]] = r[1]
                except ValueError:          # a half-written last line
                    pass
    todo = sorted((i for i in idx if i not in done), key=bills.n_tokens)
    g = open(part, "a") if part else None
    if g and done:
        g.write("\n")
    t0, n_done = time.time(), 0
    total = sum(bills.n_tokens(i) for i in todo)
    seen = 0
    with torch.no_grad():
        for c in range(0, len(todo), 256):
            chunk = todo[c:c + 256]
            items = [(i, s) for i in chunk for s in range(bills.n_sections(i))]
            lens = [bills.length(*x) for x in items]
            size = dict(zip(items, lens))
            acc = {i: [0.0, 0] for i in chunk}
            for grp in groups(items, lens, budget):
                ids, mask = bills.collate(grp, device)
                with torch.autocast(device_type=device, dtype=torch.bfloat16, enabled=amp):
                    logits = model(input_ids=ids, attention_mask=mask).logits
                pr = torch.softmax(logits.float(), -1).cpu().numpy()
                for x, p in zip(grp, pr):
                    acc[x[0]][0] = acc[x[0]][0] + p.astype(np.float64) * size[x]
                    acc[x[0]][1] += size[x]
            for i in chunk:
                done[i] = (acc[i][0] / acc[i][1]).round(6).tolist()
                if g:
                    g.write(json.dumps([i, done[i]]) + "\n")
            if g:
                g.flush()
            n_done += len(chunk)
            seen += sum(bills.n_tokens(i) for i in chunk)
            if part and (c // 256) % 20 == 0:
                el = time.time() - t0
                print(f"  {n_done:,}/{len(todo):,} bills, ~{el / seen * (total - seen) / 60:.0f} min left", flush=True)
    if g:
        g.close()
    return np.array([done[i] for i in idx])


def write_predictions(path, bills, idx, probs, labels, with_label):
    op = gzip.open if path.endswith(".gz") else open
    with op(path + ".tmp", "wt", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow((["bill_id", "congress", "label"] if with_label else ["bill_id"])
                   + ["pred", "prob", "pred2", "prob2", "n_tokens", "n_sections"])
        for i, p in zip(idx, probs):
            a, b = np.argsort(-p, kind="stable")[:2]
            w.writerow([bills.m["bill_id"][i]] + ([bills.m["congress"][i], bills.m["label"][i]] if with_label else [])
                       + [labels[a], f"{p[a]:.4f}", labels[b], f"{p[b]:.4f}", bills.n_tokens(i), bills.n_sections(i)])
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------- training

def epoch_steps(train, bills, seed, ep, batch):
    """The epoch's steps: lists of (bill, section). The same for a given seed and epoch, so a restart can skip ahead.
    Bills are shuffled, sorted by length inside pools of 50 steps (similar lengths run together), and the steps are
    shuffled again."""
    rng = random.Random(seed * 1000 + ep)
    items = [(i, rng.randrange(bills.n_sections(i))) for i in train]
    rng.shuffle(items)
    steps = []
    for c in range(0, len(items), batch * 50):
        pool = sorted(items[c:c + batch * 50], key=lambda x: min(bills.n_tokens(x[0]), bills.max_len))
        steps += [pool[k:k + batch] for k in range(0, len(pool), batch)]
    rng.shuffle(steps)
    return steps


def save(path, obj):
    torch.save(obj, path + ".tmp")
    os.replace(path + ".tmp", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default="modernbert_full_s1")
    ap.add_argument("--data-dir", default="topics_data")
    ap.add_argument("--out", default="topic_runs_out")
    ap.add_argument("--model", default="answerdotai/ModernBERT-base")
    ap.add_argument("--max-len", type=int, default=8192)
    ap.add_argument("--tokens", type=int, default=32768, help="largest padded group on the GPU; halve it if memory runs out")
    ap.add_argument("--batch", type=int, default=16, help="bills per optimizer step")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--save-every", type=int, default=1000)
    ap.add_argument("--device", default="", help="cuda, mps or cpu (default: the best one there is)")
    ap.add_argument("--precision", choices=["bf16", "fp32"], default="bf16", help="number format on an NVIDIA GPU")
    ap.add_argument("--smoke", action="store_true", help="600 federal and 300 state bills, 1 epoch")
    ap.add_argument("--time-only", action="store_true", help="150 training steps on the full data, then an estimate")
    a = ap.parse_args()
    if a.smoke:
        a.run_id, a.epochs, a.save_every = a.run_id + "_smoke", 1, 3

    random.seed(a.seed)
    np.random.seed(a.seed)
    torch.manual_seed(a.seed)
    device = a.device if a.device else "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    amp = device == "cuda" and a.precision == "bf16"
    if amp:
        assert torch.cuda.is_bf16_supported(), "this GPU has no bfloat16 (needs A10, L40, A100, H100 or newer)"
    if device == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = True
    labels, lid = CURRENT, {l: i for i, l in enumerate(CURRENT)}

    out = os.path.join(a.out, a.run_id)
    work = os.path.join(out, "work")                 # tokenized texts, checkpoints, partial predictions
    os.makedirs(work, exist_ok=True)
    small = a.smoke and device != "cuda"             # laptop check of the code path only
    if small:
        a.max_len, a.tokens = 256, 1024
    tok = AutoTokenizer.from_pretrained(a.model)
    fed_path, st_path = os.path.join(work, "federal"), os.path.join(work, "state")
    fed = Bills(tokenize("federal", os.path.join(a.data_dir, "federal_topic_fulltext.csv.xz"), fed_path, tok,
                         (150 if small else 600) if a.smoke else 0), fed_path, tok, a.max_len)
    state = Bills(tokenize("state", os.path.join(a.data_dir, "state_topic_fulltext.csv.xz"), st_path, tok,
                           (60 if small else 300) if a.smoke else 0), st_path, tok, a.max_len)
    parts = {"train": [], "val": [], "test": []}
    for i, b in enumerate(fed.m["bill_id"]):
        parts[split_of(b)].append(i)
    y = [lid[x] for x in fed.m["label"]]
    print(f"{a.run_id} on {device}: " + ", ".join(f"{len(v):,} {k}" for k, v in parts.items())
          + f", {len(state.m['bill_id']):,} state bills; read in one piece: federal "
          + f"{np.mean([fed.n_sections(i) == 1 for i in range(len(y))]):.1%}, state "
          + f"{np.mean([state.n_sections(i) == 1 for i in range(len(state.m['bill_id']))]):.1%}", flush=True)

    attn = "sdpa"                                    # needs no extra package
    model = AutoModelForSequenceClassification.from_pretrained(
        a.model, num_labels=len(labels), attn_implementation=attn, reference_compile=False).to(device)
    original = finite_masks(model)
    if a.smoke:
        compare_formats(model, original, fed, parts["train"], y, device, a.tokens // 2)
        if device != "cpu":
            getattr(torch, device).empty_cache()
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=0.01)
    per_epoch = -(-len(parts["train"]) // a.batch)
    total = a.epochs * per_epoch
    sched = get_linear_schedule_with_warmup(opt, int(WARMUP * total), total)

    ck_path, best_path = os.path.join(work, "checkpoint.pt"), os.path.join(work, "best.pt")
    settings = {k: getattr(a, k) for k in ("model", "max_len", "batch", "epochs", "lr", "seed", "precision")}
    settings["n_train"] = len(parts["train"])
    st = {"ep": 1, "step": 0, "best": -1.0, "best_epoch": 0, "log": [], "seconds": 0.0, "trained": False}
    if os.path.exists(ck_path) and not a.time_only:
        ck = torch.load(ck_path, map_location="cpu", weights_only=False)
        if ck["settings"] != settings:
            sys.exit(f"{ck_path} belongs to a run with other settings {ck['settings']}; move {out} away first")
        st = ck["st"]
        model.load_state_dict(ck["model"])
        opt.load_state_dict(ck["opt"])
        sched.load_state_dict(ck["sched"])
        print(f"Carrying on at epoch {st['ep']}, step {st['step']:,}", flush=True)
        del ck

    def checkpoint():
        save(ck_path, {"settings": settings, "st": st, "model": model.state_dict(), "opt": opt.state_dict(),
                       "sched": sched.state_dict()})

    t0 = time.time()
    while not st["trained"]:
        ep = st["ep"]
        steps = epoch_steps(parts["train"], fed, a.seed, ep, a.batch)
        model.train()
        for k in range(st["step"], len(steps)):
            items = steps[k]
            run_loss = 0.0
            torch.manual_seed(a.seed * 10_000_000 + (ep - 1) * per_epoch + k)     # same dropout after a restart
            for grp in groups(items, [fed.length(*x) for x in items], a.tokens):
                ids, mask = fed.collate(grp, device)
                target = torch.tensor([y[i] for i, _ in grp], device=device)
                with torch.autocast(device_type=device, dtype=torch.bfloat16, enabled=amp):
                    logits = model(input_ids=ids, attention_mask=mask).logits
                loss = F.cross_entropy(logits.float(), target, reduction="sum") / len(items)
                loss.backward()
                run_loss += loss.item()
            if not np.isfinite(run_loss):
                sys.exit(f"loss is {run_loss} at epoch {ep} step {k}: stopping (last checkpoint is kept)")
            norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            if not torch.isfinite(norm):
                sys.exit(f"gradient is {norm.item()} at epoch {ep} step {k}: stopping (last checkpoint is kept)")
            opt.step()
            sched.step()
            opt.zero_grad()
            st["step"] = k + 1
            if a.time_only and k + 1 == 10:
                t0, k0 = time.time(), k + 1            # leave the start-up steps out
            if a.time_only and k + 1 == 150:
                per = (time.time() - t0) / (150 - k0)
                tr, tr_tok = per * total / 3600, sum(min(fed.n_tokens(i), a.max_len) for i in parts["train"])
                pr_tok = sum(state.n_tokens(i) for i in range(len(state.m["bill_id"]))) \
                    + sum(fed.n_tokens(i) for i in parts["test"] + a.epochs * parts["val"])
                pred = tr / a.epochs * pr_tok / tr_tok / 3          # a forward pass alone takes about a third
                mem = torch.cuda.max_memory_allocated() / 1e9 if device == "cuda" else 0
                print(f"\nESTIMATE: {per:.2f} s per step; training ~{tr:.1f} h + labeling ~{pred:.1f} h = "
                      f"~{tr + pred:.1f} h. Peak GPU memory {mem:.0f} GB.", flush=True)
                return
            if (k + 1) % (10 if a.smoke else 200) == 0:
                el = st["seconds"] + time.time() - t0
                frac = ((ep - 1) * per_epoch + k + 1) / total
                print(f"  epoch {ep} step {k + 1:,}/{len(steps):,} loss {run_loss:.3f}  "
                      f"{el / 3600:.2f} h so far, ~{el / frac * (1 - frac) / 3600:.1f} h of training left", flush=True)
            if (k + 1) % a.save_every == 0 and k + 1 < len(steps):
                st["seconds"] += time.time() - t0
                t0 = time.time()
                checkpoint()
        vp = predict(model, fed, parts["val"], device, amp, a.tokens)
        vy, vh = [y[i] for i in parts["val"]], vp.argmax(1).tolist()
        f1, acc = macro_f1(vy, vh, len(labels)), float(np.mean(np.array(vy) == np.array(vh)))
        print(f"  epoch {ep}: validation accuracy {acc:.4f}, macro-F1 {f1:.4f}", flush=True)
        st["log"].append({"epoch": ep, "val_accuracy": round(acc, 4), "val_macro_f1": round(f1, 4)})
        if f1 > st["best"]:
            st["best"], st["best_epoch"] = f1, ep
            save(best_path, model.state_dict())
        st["ep"], st["step"], st["trained"] = ep + 1, 0, ep >= a.epochs
        st["seconds"] += time.time() - t0
        t0 = time.time()
        checkpoint()

    model.load_state_dict(torch.load(best_path, map_location="cpu", weights_only=True))
    model.save_pretrained(os.path.join(out, "model"))
    tok.save_pretrained(os.path.join(out, "model"))
    metrics = dict(run_id=a.run_id, design="full_text", train_from="101", label_set="current", **settings,
                   n_val=len(parts["val"]), best_epoch=st["best_epoch"], val_macro_f1=round(st["best"], 4),
                   epochs_log=st["log"], title_tokens=TITLE_TOKENS, tokens_per_group=a.tokens, attention=attn,
                   pooling=getattr(model.config, "classifier_pooling", None), device=device, smoke=a.smoke,
                   sections="average of section probabilities, weighted by section length", labels=labels)
    for name in ("val", "test"):
        print(f"Federal {name} bills:", flush=True)
        pr = predict(model, fed, parts[name], device, amp, a.tokens, os.path.join(work, f"{name}.part.jsonl"))
        write_predictions(os.path.join(out, f"federal_{name}_predictions.csv"), fed, parts[name], pr, labels, True)
        yy, pp = [y[i] for i in parts[name]], pr.argmax(1).tolist()
        metrics[f"{name}_n"] = len(yy)
        metrics[f"{name}_accuracy"] = round(float(np.mean(np.array(yy) == np.array(pp))), 4)
        metrics[f"{name}_macro_f1"] = round(macro_f1(yy, pp, len(labels)), 4)
    print("State bills:", flush=True)
    every = list(range(len(state.m["bill_id"])))
    pr = predict(model, state, every, device, amp, a.tokens, os.path.join(work, "state.part.jsonl"))
    write_predictions(os.path.join(out, "state_predictions.csv.gz"), state, every, pr, labels, False)
    metrics["seconds"] = round(st["seconds"] + time.time() - t0)
    json.dump(metrics, open(os.path.join(out, "metrics.json"), "w"), indent=1)
    shutil.rmtree(work)
    print(f"Done {a.run_id}: test accuracy {metrics['test_accuracy']}, macro-F1 {metrics['test_macro_f1']}, "
          f"{metrics['seconds'] / 3600:.1f} h", flush=True)


if __name__ == "__main__":
    main()
