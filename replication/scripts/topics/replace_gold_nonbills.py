#!/usr/bin/env python3
"""
Restrict the Table 6 gold sample to bills (Ardis 2026-12-07): the 56 sampled measures that are not bills (resolutions,
memorials, constitutional amendments; measure types from replication/scripts/state/measure_type.py) are replaced by
bills drawn at random from the same era, so each era still has 80 measures, all bills.

Why this keeps the design valid: the original draw was a simple random sample of measures within each era, so the bills
in it are a simple random sample of the era's bills; adding further bills drawn at random from the era's remaining bills
keeps it one. Weights become (bills in the era) / 80. Accuracy from the gold sample therefore describes bills only.

What changes:
  - each replaced row keeps its position in the coding sheet and its second-coder flag, and gets a new sample_id
    (G401 on), state, year, title and excerpt; any codes already entered on a replaced row are cleared (and kept in the
    log below)
  - gold_sample_key.csv: new rows, new weights, and a `replaces` column (the sample_id a replacement took over)
  - gold_sample_replaced.csv: log of every replaced row (old id, bill, measure type, any codes entered, new id and bill)
  - the sheet's dropdowns are written again (openpyxl does not keep Excel's extended data validation)
Excerpts for the new rows come from the cleaned state text used for labeling (the original 400 were drawn before the
cleaning, so their excerpts can start with headers and sponsor lists).

USAGE (from the repo root; the coding sheet must be closed in Excel):
  python3 replication/scripts/topics/replace_gold_nonbills.py [--src topics_data/state_topic_data.csv.gz]
"""

import argparse
import csv
import gzip
import os
import random
import shutil
import sys
from collections import Counter, defaultdict

from openpyxl import load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

csv.field_size_limit(sys.maxsize)
sys.path.insert(0, os.path.dirname(__file__))
from build_topic_data import CURRENT  # noqa: E402
from draw_gold_sample import ERAS, EXCERPT, PER_ERA, era_of  # noqa: E402

DIR = "documentation/topic_gold_sample"
SHEET = os.path.join(DIR, "gold_sample_coding.xlsx")
KEY = os.path.join(DIR, "gold_sample_key.csv")
LOG = os.path.join(DIR, "gold_sample_replaced.csv")
TYPES = "replication/data/processed/state_measure_types.csv"
SEED = 20261207
CODE_COLS = ["policy_area", "second_choice_if_unsure", "confidence", "honorary_or_commemorative", "notes"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="topics_data/state_topic_data.csv.gz")
    a = ap.parse_args()
    if os.path.exists(os.path.join(DIR, "~$gold_sample_coding.xlsx")):
        sys.exit("The coding sheet is open in Excel: save and close it first.")
    key = list(csv.DictReader(open(KEY, newline="", encoding="utf-8")))
    if "replaces" in key[0]:
        sys.exit("Already done: gold_sample_key.csv has a 'replaces' column.")
    mtype = {r["bill_id"]: r["measure_type"] for r in csv.DictReader(open(TYPES, newline="", encoding="utf-8"))}

    pool = defaultdict(list)          # era -> bill rows with text (as draw_gold_sample)
    with gzip.open(a.src, "rt", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            e = era_of(int(r["year"]))
            if e and r["body"].strip() and mtype.get(r["bill_id"]) == "bill":
                pool[e].append(r)
    sampled = {k["bill_id"] for k in key}
    drop = [k for k in key if mtype[k["bill_id"]] != "bill"]
    rng = random.Random(SEED)
    new_for = {}                      # old sample_id -> new state_topic_data row
    for lo, hi in ERAS:
        e = f"{lo}-{hi}"
        need = [k for k in drop if k["era"] == e]
        cand = sorted((r for r in pool[e] if r["bill_id"] not in sampled), key=lambda r: r["bill_id"])
        for k, r in zip(need, rng.sample(cand, len(need))):
            new_for[k["sample_id"]] = r
        print(f"  {e}: {len(need)} non-bills replaced; {len(pool[e]):,} bills in the era (weight {len(pool[e]) / PER_ERA:.1f})")

    shutil.copy2(SHEET, os.path.join(DIR, "gold_sample_coding_before_bills_only.xlsx"))
    wb = load_workbook(SHEET)
    ws = wb["coding"]
    head = [c.value for c in ws[1]]
    col = {h: i for i, h in enumerate(head)}
    next_id, log, renamed = 401, [], {}
    for row in ws.iter_rows(min_row=2):
        sid = row[col["sample_id"]].value
        if sid not in new_for:
            continue
        r, nid = new_for[sid], f"G{next_id}"
        next_id += 1
        renamed[sid] = nid
        old = {h: row[col[h]].value for h in CODE_COLS}
        kb = next(k["bill_id"] for k in key if k["sample_id"] == sid)
        log.append([sid, kb, mtype[kb]] + [old[h] or "" for h in CODE_COLS] + [nid, r["bill_id"]])
        body = r["body"][:EXCERPT] + (" ..." if len(r["body"]) > EXCERPT else "")
        for h, v in (("sample_id", nid), ("state", r["state"]), ("year", int(r["year"])), ("title", r["title"]),
                     ("text_excerpt", body)):
            row[col[h]].value = v
        for h in CODE_COLS:
            row[col[h]].value = None
    assert len(renamed) == len(drop), (len(renamed), len(drop))

    ws.data_validations.dataValidation = []
    n = ws.max_row
    for c, ref in (("F", f"lists!$A$1:$A${len(CURRENT)}"), ("G", f"lists!$A$1:$A${len(CURRENT)}"),
                   ("H", "lists!$B$1:$B$3"), ("I", "lists!$C$1:$C$2")):
        dv = DataValidation(type="list", formula1=f"={ref}", allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{c}2:{c}{n}")
    wb.save(SHEET)

    weight = {f"{lo}-{hi}": len(pool[f"{lo}-{hi}"]) / PER_ERA for lo, hi in ERAS}
    with open(KEY, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["sample_id", "bill_id", "era", "weight", "second_coder", "replaces"])
        for k in key:
            if k["sample_id"] in renamed:
                w.writerow([renamed[k["sample_id"]], new_for[k["sample_id"]]["bill_id"], k["era"],
                            f"{weight[k['era']]:.4f}", k["second_coder"], k["sample_id"]])
            else:
                w.writerow([k["sample_id"], k["bill_id"], k["era"], f"{weight[k['era']]:.4f}", k["second_coder"], ""])
    with open(LOG, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["old_sample_id", "old_bill_id", "old_measure_type"] + [f"old_{h}" for h in CODE_COLS]
                   + ["new_sample_id", "new_bill_id"])
        w.writerows(log)
    print(f"Replaced {len(log)} rows ({dict(Counter(x[2] for x in log))}); "
          f"{sum(1 for x in log if x[3])} had codes entered (cleared, kept in {LOG}).")
    print(f"Backup of the sheet before the change: {DIR}/gold_sample_coding_before_bills_only.xlsx")


if __name__ == "__main__":
    main()
