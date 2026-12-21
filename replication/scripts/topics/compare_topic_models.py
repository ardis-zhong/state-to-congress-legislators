#!/usr/bin/env python3
"""
Compare the two candidate Table 6 models on the same bills:
  A = RoBERTa-base, 512 tokens (size_all_s1, the model behind Table 6 through Dataverse version 2.0)
  B = ModernBERT-base, whole bill (modernbert_full_s1, finetune_topics_long.py)

  1. federal test bills (true Congress.gov labels): accuracy, macro-F1, bill-by-bill comparison, by bill length, by topic
  2. state bills: committee and subject-term consistency (topic_proxies.py), agreement between the models, by length
  3. gold sample (hand-coded state bills, era-weighted as in evaluate_topics.py): strict and lenient accuracy, against
     the final codes and the codes as first entered, bill-by-bill comparison, by era and by length
  4. confidence: share of state bills at prob >= 0.90 and gold accuracy above and below that line

Bill-by-bill comparisons use an exact two-sided McNemar test on the bills where exactly one model is right
(unweighted for the gold sample). Lengths are the ModernBERT tokenizer's count for title + body.

Output: documentation/topic_model_comparison.md
USAGE (from the repo root):  python3 replication/scripts/topics/compare_topic_models.py
"""

import csv
import gzip
import math
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from evaluate_topics import consistency, gold_accuracy, load_first_codes, load_gold, load_proxies  # noqa: E402

RUNS = "topic_runs_out"
A, B = "size_all_s1", "modernbert_full_s1"
NAMES = {A: "RoBERTa (512 tokens)", B: "ModernBERT (whole bill)"}
OUT = "documentation/topic_model_comparison.md"


def read(path):
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rt", newline="", encoding="utf-8") as f:
        return {r["bill_id"]: r for r in csv.DictReader(f) if r.get("test_set", "test") == "test"}


def macro_f1(pairs):
    labels = {y for y, _ in pairs} | {p for _, p in pairs}
    tp, fp, fn = Counter(), Counter(), Counter()
    for y, p in pairs:
        if y == p:
            tp[y] += 1
        else:
            fp[p] += 1
            fn[y] += 1
    f1 = {l: (2 * tp[l] / (2 * tp[l] + fp[l] + fn[l]) if tp[l] + fp[l] + fn[l] else 0.0) for l in labels}
    present = {y for y, _ in pairs}
    return sum(f1[l] for l in present) / len(present), f1


def mcnemar(only_a, only_b):
    n, k = only_a + only_b, min(only_a, only_b)
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def pct(x, d=1):
    return "–" if x is None else f"{100 * x:.{d}f}%"


def bucket(n):
    n = int(n)
    return "up to 512 tokens" if n <= 512 else "513–8,192 tokens" if n <= 8192 else "over 8,192 tokens"


BUCKETS = ["up to 512 tokens", "513–8,192 tokens", "over 8,192 tokens"]


def main():
    fa, fb = read(f"{RUNS}/{A}/federal_test_predictions.csv"), read(f"{RUNS}/{B}/federal_test_predictions.csv")
    sa, sb = read(f"{RUNS}/{A}/state_predictions.csv.gz"), read(f"{RUNS}/{B}/state_predictions.csv.gz")
    assert set(fa) == set(fb) and set(sa) == set(sb), "the two runs cover different bills"
    assert all(fa[b]["label"] == fb[b]["label"] for b in fa), "the two runs disagree on the true labels"
    L = []

    # 1 federal
    L += ["# Table 6 model comparison: RoBERTa vs ModernBERT", "",
          f"A = {NAMES[A]}, the model behind Table 6 through Dataverse version 2.0. B = {NAMES[B]}: bills longer than 8,192 tokens are read in "
          "sections and the section probabilities averaged; it labels Table 6 from Dataverse version 3.0 (chosen 2026-12-21). "
          "Same training bills, split, labels and settings.", "",
          "Bill-by-bill: bills only A gets right vs only B; p = exact two-sided McNemar test (the chance of a split at "
          "least this uneven if the models were equally accurate).", "",
          f"## 1. Federal test bills (n = {len(fa):,}; true Congress.gov labels)", "",
          "| | Accuracy | Macro-F1 |", "|---|---|---|"]
    f1s = {}
    for name, d in ((A, fa), (B, fb)):
        acc = sum(r["pred"] == r["label"] for r in d.values()) / len(d)
        m, f1s[name] = macro_f1([(r["label"], r["pred"]) for r in d.values()])
        L.append(f"| {NAMES[name]} | {pct(acc)} | {pct(m)} |")
    oa = sum(fa[b]["pred"] == fa[b]["label"] != fb[b]["pred"] for b in fa)
    ob = sum(fb[b]["pred"] == fb[b]["label"] != fa[b]["pred"] for b in fa)
    L += ["", f"Only A right: {oa:,} bills; only B right: {ob:,}; p = {mcnemar(oa, ob):.2g}.", "",
          "By bill length:", "", "| Length | Bills | A accuracy | B accuracy | Only A right | Only B right | p |",
          "|---|---|---|---|---|---|---|"]
    for k in BUCKETS:
        bs = [b for b in fa if bucket(fb[b]["n_tokens"]) == k]
        if not bs:
            continue
        a1 = sum(fa[b]["pred"] == fa[b]["label"] for b in bs) / len(bs)
        b1 = sum(fb[b]["pred"] == fb[b]["label"] for b in bs) / len(bs)
        x = sum(fa[b]["pred"] == fa[b]["label"] != fb[b]["pred"] for b in bs)
        y = sum(fb[b]["pred"] == fb[b]["label"] != fa[b]["pred"] for b in bs)
        L.append(f"| {k} | {len(bs):,} | {pct(a1)} | {pct(b1)} | {x:,} | {y:,} | {mcnemar(x, y):.2g} |")
    n_lab = Counter(r["label"] for r in fa.values())
    diff = sorted(n_lab, key=lambda l: f1s[B][l] - f1s[A][l])
    L += ["", "Topics with the largest F1 changes (B minus A; topics with at least 30 test bills):", "",
          "| Topic | Test bills | A F1 | B F1 |", "|---|---|---|---|"]
    big = [l for l in diff if n_lab[l] >= 30]
    for l in big[:5] + big[-5:]:
        L.append(f"| {l} | {n_lab[l]:,} | {pct(f1s[A][l])} | {pct(f1s[B][l])} |")

    # 2 state
    prox = load_proxies("state")
    L += ["", f"## 2. State bills (n = {len(sa):,}; no true labels)", "",
          "Consistency = share of bills with evidence whose predicted topic is among the topics that evidence points to. "
          "Committees fit topics loosely in the states (the hand-coded labels themselves reach only the share given in "
          "section 3), so these are comparisons, not accuracy.", "",
          "| | Committee consistency | Subject-term consistency |", "|---|---|---|"]
    for name, d in ((A, sa), (B, sb)):
        c, cn = consistency([(r["pred"], prox.get(b, {}).get("committee_areas", set())) for b, r in d.items()])
        s, sn = consistency([(r["pred"], prox.get(b, {}).get("subject_areas", set())) for b, r in d.items()])
        L.append(f"| {NAMES[name]} | {pct(c)} ({cn:,} bills) | {pct(s)} ({sn:,} bills) |")
    L += ["", "By bill length:", "",
          "| Length | Bills | Models agree | A committee | B committee | A subject | B subject |",
          "|---|---|---|---|---|---|---|"]
    for k in BUCKETS:
        bs = [b for b in sa if bucket(sb[b]["n_tokens"]) == k]
        agree = sum(sa[b]["pred"] == sb[b]["pred"] for b in bs) / len(bs)
        cells = []
        for key in ("committee_areas", "subject_areas"):
            for d in (sa, sb):
                cells.append(pct(consistency([(d[b]["pred"], prox.get(b, {}).get(key, set())) for b in bs])[0]))
        L.append(f"| {k} | {len(bs):,} | {pct(agree)} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} |")
    agree = sum(sa[b]["pred"] == sb[b]["pred"] for b in sa) / len(sa)
    L += ["", f"The two models give the same topic to {pct(agree)} of state bills."]

    # 3 gold
    gold, first = load_gold(), load_first_codes()
    assert len(gold) == 400 and all(b in sa for b in gold), "gold sample incomplete or not in the predictions"
    pa, pb = {b: r["pred"] for b, r in sa.items()}, {b: r["pred"] for b, r in sb.items()}
    L += ["", "## 3. Gold sample (400 hand-coded state bills, 80 per era, weighted by era; ± = 95% margin)", "",
          "Scored once for ModernBERT; nothing was tuned on these codes. Strict = the model's topic is the coded topic; "
          "lenient = it is the coded topic or the coder's second choice. The codes were made from each bill's title "
          "and first 2,500 characters, so they cannot fully show what reading the whole bill adds.", "",
          "| Codes | Model | Strict | Lenient |", "|---|---|---|---|"]
    for gname, g in (("Final codes", gold), ("Codes as first entered", first)):
        for name, p in ((A, pa), (B, pb)):
            s, sm, _ = gold_accuracy(g, p)
            l, lm, _ = gold_accuracy(g, p, True)
            L.append(f"| {gname} | {NAMES[name]} | {pct(s)} ± {100 * sm:.1f} | {pct(l)} ± {100 * lm:.1f} |")
    for gname, g in (("final codes", gold), ("codes as first entered", first)):
        x = sum(pa[b] == g[b][0] != pb[b] for b in g)
        y = sum(pb[b] == g[b][0] != pa[b] for b in g)
        L.append(f"\nStrict, {gname}: only A right {x}, only B right {y} (unweighted), p = {mcnemar(x, y):.2g}.")
    L += ["", "By era (final codes, strict; unweighted within era):", "", "| Era | Bills | A | B |", "|---|---|---|---|"]
    ea, eb = gold_accuracy(gold, pa)[2], gold_accuracy(gold, pb)[2]
    for era in sorted(ea):
        L.append(f"| {era} | {ea[era][1]} | {pct(ea[era][0])} | {pct(eb[era][0])} |")
    L += ["", "By bill length (final codes, strict; unweighted):", "",
          "| Length | Bills | A | B | Only A right | Only B right |", "|---|---|---|---|---|---|"]
    for k in BUCKETS:
        bs = [b for b in gold if bucket(sb[b]["n_tokens"]) == k]
        if bs:
            x = sum(pa[b] == gold[b][0] != pb[b] for b in bs)
            y = sum(pb[b] == gold[b][0] != pa[b] for b in bs)
            L.append(f"| {k} | {len(bs)} | {pct(sum(pa[b] == gold[b][0] for b in bs) / len(bs))} | "
                     f"{pct(sum(pb[b] == gold[b][0] for b in bs) / len(bs))} | {x} | {y} |")

    # 4 confidence
    L += ["", "## 4. Confidence (the model's probability for its topic)", "",
          "| Model | State bills at prob ≥ 0.90 | Gold strict at ≥ 0.90 | Gold strict below 0.90 |", "|---|---|---|---|"]
    for name, d, p in ((A, sa, pa), (B, sb, pb)):
        hi = {b for b, r in d.items() if float(r["prob"]) >= 0.9}
        gh = {b: v for b, v in gold.items() if b in hi}
        gl = {b: v for b, v in gold.items() if b not in hi}
        L.append(f"| {NAMES[name]} | {pct(len(hi) / len(d))} | {pct(gold_accuracy(gh, p)[0])} ({len(gh)}) | "
                 f"{pct(gold_accuracy(gl, p)[0])} ({len(gl)}) |")
    open(OUT, "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
