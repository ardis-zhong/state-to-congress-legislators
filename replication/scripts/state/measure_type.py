#!/usr/bin/env python3
"""
Measure type of every state measure in Table 4 (for Table 6's `measure_type` column; Ardis 2026-12-07: keep every
measure, add a type column so analyses can keep bills only).

Types:
  bill                        bills (including Maine's LDs, claims bills, Iowa study bills)
  constitutional_amendment    a measure proposing an amendment to the STATE constitution, whatever its form (joint or
                              concurrent resolution, or a bill-numbered joint resolution as in Pennsylvania)
  joint_resolution            other joint resolutions (in some states they have the force of law)
  concurrent_resolution       concurrent resolutions (including Louisiana's concurrent study requests)
  simple_resolution           one-chamber resolutions (including South Dakota's commemorations and Louisiana's study requests)
  memorial                    memorials, joint and concurrent memorials (petitions, mostly to Congress or federal agencies)

How (column `basis`):
  legiscan      LegiScan's bill_type (BillType in legiscan_bill_passed.csv: B, CL = bill; JRCA, CA = constitutional
                amendment; JR; CR, CSR; R, SR, C, P, A = simple resolution; M, JM, CM = memorial)
  designator    the archive bill number's prefix (HJR, SCR, AR, HM ...), with state-specific prefixes listed below
  text          a bill-numbered measure whose own text names it a resolution or memorial (states that number every
                measure in one H/S series: North Carolina, South Carolina, and others; Pennsylvania joint resolutions are
                numbered HB/SB): the earliest type phrase in the title and first 600 characters of text decides (a phrase
                describing a resolution, as in 'approved by concurrent resolution', does not count)
  + amendment   a joint or concurrent resolution (or bill-numbered joint resolution) whose title or opening text proposes
                an amendment to the state constitution in its first 1,200 characters (not the U.S. Constitution, a convention call, or Congress)

Output: replication/data/processed/state_measure_types.csv (bill_id, state, designator, measure_type, basis)

USAGE (from the repo root, after Table 4 and legiscan_passed.py):
  python3 replication/scripts/state/measure_type.py
"""

import collections
import csv
import re
import sys

csv.field_size_limit(sys.maxsize)
T4 = "datasets/csv/table4_state_bill_text.csv"
LEGISCAN = "legiscan_bill_passed.csv"
OUT = "replication/data/processed/state_measure_types.csv"

LEGISCAN_TYPES = {"B": "bill", "CL": "bill", "SB": "bill", "CB": "bill", "RB": "bill",
                  "JRCA": "constitutional_amendment", "CA": "constitutional_amendment",
                  "JR": "joint_resolution", "CR": "concurrent_resolution", "CSR": "concurrent_resolution",
                  "R": "simple_resolution", "SR": "simple_resolution", "C": "simple_resolution",
                  "P": "simple_resolution", "A": "simple_resolution",
                  "M": "memorial", "JM": "memorial", "CM": "memorial"}

BILL_PREFIXES = {"HB", "SB", "AB", "A", "S", "H", "HF", "SF", "LB", "LD", "ABX", "SBX", "SSSB", ""}
CA_PREFIXES = {"ACA", "SCA", "ACAX", "SCAX", "CACR", "HJRCA", "SJRCA"}
MEMORIAL_PREFIXES = {"HM", "SM", "HJM", "SJM", "HCM", "SCM", "AJM", "SJMEM"}
STATE_PREFIXES = {   # (state, prefix): type, where the generic reading would be wrong or the prefix is unusual
    ("NY", "J"): "simple_resolution", ("NY", "K"): "simple_resolution",   # Senate / Assembly resolutions
    ("SD", "SC"): "simple_resolution",                                     # Senate commemorations
    ("SD", "HC"): "simple_resolution",                                     # House commemorations
    ("MN", "SC"): "concurrent_resolution", ("MN", "HC"): "concurrent_resolution",
    ("MS", "SC"): "concurrent_resolution", ("MS", "HC"): "concurrent_resolution",
    ("VA", "HJ"): "joint_resolution", ("VA", "SJ"): "joint_resolution",
    ("MD", "HJ"): "joint_resolution", ("MD", "SJ"): "joint_resolution",
    ("MT", "HJ"): "joint_resolution", ("MT", "SJ"): "joint_resolution",
    ("VT", "JRS"): "joint_resolution", ("VT", "JRH"): "joint_resolution",
    ("LA", "HCSR"): "concurrent_resolution", ("LA", "SCSR"): "concurrent_resolution",
    ("LA", "HSR"): "simple_resolution", ("LA", "SSR"): "simple_resolution",
    ("AR", "HMR"): "simple_resolution", ("AR", "SMR"): "simple_resolution",   # memorial resolutions (in memory of)
}
SIMPLE_PREFIXES = {"HR", "SR", "AR", "R", "LR"}
# LegiScan types every measure in these states as B, resolutions included (one H/S or HF/SF number series); elsewhere a
# phrase like 'adopt a resolution' in a bill's text is not trusted to override LegiScan
TEXT_SIMPLE_STATES = {"NC", "MN"}

# earliest type phrase in a bill-numbered measure's title + opening text
TYPE_PHRASES = [
    ("bill", re.compile(r"\b(?:a bill|an act|bill for an act|for an act|a b i l l|be it enacted)\b")),
    ("joint_resolution", re.compile(r"\bjoint resolution\b")),
    ("concurrent_resolution", re.compile(r"\bconcurrent resolution\b")),
    ("memorial", re.compile(r"\b(?:a|house|senate|joint|concurrent) memorial\b(?=\s+(?:to|requesting|urging|no\b|relating|"
                            r"expressing|memorializing|asking|petitioning|of the))")),
    ("simple_resolution", re.compile(r"\b(?:a|house|senate|assembly|legislative) resolution\b|\bresolution no\b")),
]
# an occurrence of 'constitution' preceded (within 250 characters) by 'propose/proposing/proposal' or 'amend/amending/
# amendment', or the phrase 'constitutional amendment' in the title or opening (first 500 characters), counts unless the U.S. Constitution, Congress or a convention is named next to it
CONST_WORD = re.compile(r"\bconstitution(?:al amendments?)?\b")
CA_LEAD = re.compile(r"\b(?:propos(?:e|es|ing|al)|amend(?:s|ing|ments?)?)\b")
CA_NEG = re.compile(r"united states|\bu\.\s?s\.|\bus constitution|federal|congress|convention")


def squash(s):
    return re.sub(r"\s+", " ", (s or "").lower())


def designator(bill_id):
    d = bill_id.rsplit("-", 1)[-1]
    return re.match(r"[A-Z]*", d).group(0)


# 'approve by concurrent resolution', 'adopt a resolution': a bill describing a resolution, not one
DESCRIBED = re.compile(r"(?:\bby|\badopts?|\badopted|\bapproves?|\bpass(?:es)?|\bunder|\bvia|\bthrough|\bor|\band)\s+(?:a\s+|an\s+)?$")


def text_type(head):
    best = None
    for typ, rx in TYPE_PHRASES:
        for m in rx.finditer(head):
            if typ != "bill" and DESCRIBED.search(head[max(0, m.start() - 14):m.start()]):
                continue
            if best is None or m.start() < best[0]:
                best = (m.start(), typ)
            break
    return best[1] if best else None


def proposes_state_amendment(s):
    for m in CONST_WORD.finditer(s):
        if m.group(0).startswith("constitutional amend"):
            if m.start() > 500:        # deep in a text, the phrase is usually a mention ('this rule does not apply to a constitutional amendment')
                continue
        elif not CA_LEAD.search(s[max(0, m.start() - 250):m.start()]):
            continue
        if not CA_NEG.search(s[max(0, m.start() - 80):m.end() + 80]):
            return True
    return False


def classify(state, bill_id, title, text, legiscan_type):
    p = designator(bill_id)
    title_s, head, long_head = squash(title), squash(text[:600]), squash(text[:1200])
    # FL's archive (1995-2009) numbers House resolutions as HB 9001 and up (as in archive_passed.florida)
    if legiscan_type is not None:
        typ, basis = LEGISCAN_TYPES.get(legiscan_type), "legiscan"
        if typ is None:
            return "unknown", f"legiscan {legiscan_type}"
        if typ == "bill":     # Pennsylvania and others file joint resolutions as HB/SB
            t = text_type(title_s + " || " + head)
            if t in ("joint_resolution", "concurrent_resolution") or (state in TEXT_SIMPLE_STATES and t and t != "bill"):
                typ, basis = t, "legiscan B + text"
    elif (state, p) in STATE_PREFIXES:
        typ, basis = STATE_PREFIXES[(state, p)], "designator"
    elif p in CA_PREFIXES or (state == "NE" and bill_id.endswith("CA")):
        return "constitutional_amendment", "designator"
    elif p in MEMORIAL_PREFIXES:
        typ, basis = "memorial", "designator"
    elif "JR" in p:
        typ, basis = "joint_resolution", "designator"
    elif "CR" in p:
        typ, basis = "concurrent_resolution", "designator"
    elif p in SIMPLE_PREFIXES:
        typ, basis = "simple_resolution", "designator"
    elif p in BILL_PREFIXES:
        num = re.search(r"(\d+)", bill_id.rsplit("-", 1)[-1])
        if state == "FL" and p in ("HB", "H") and num and int(num.group(1)) >= 9000:
            typ, basis = "simple_resolution", "designator (FL House resolutions 9001 on)"
        else:
            t = text_type(title_s + " || " + head)
            typ, basis = (t, "text") if t and t != "bill" else ("bill", "designator")
    else:
        return "unknown", f"designator {p}"
    # constitutional amendments among joint and concurrent resolutions (and LegiScan bills whose text is one)
    if typ in ("joint_resolution", "concurrent_resolution") and proposes_state_amendment(title_s + " || " + long_head):
        return "constitutional_amendment", basis + " + amendment"
    if typ == "bill" and (title_s.startswith("constitutional amendment") or "(constitutional amendment)" in title_s):
        return "constitutional_amendment", basis + " + amendment (title)"
    return typ, basis


def main():
    ls_type = {}
    with open(LEGISCAN, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            ls_type[r["BillId"]] = r["BillType"]
    out, seen = [], set()
    with open(T4, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            b = r["bill_id"]
            if b in seen:
                continue
            seen.add(b)
            st = b.split("-", 1)[0]
            typ, basis = classify(st, b, r["bill_name"], r["bill_text"], ls_type.get(b))
            out.append((b, st, designator(b), typ, basis))
    with open(OUT, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["bill_id", "state", "designator", "measure_type", "basis"])
        w.writerows(sorted(out))
    c = collections.Counter(t for _, _, _, t, _ in out)
    print(f"Wrote {OUT}: {len(out):,} measures")
    for t, n in c.most_common():
        print(f"  {t:26s} {n:7,}")
    print("  by basis:", dict(collections.Counter(bs for *_, bs in out).most_common()))


if __name__ == "__main__":
    main()
