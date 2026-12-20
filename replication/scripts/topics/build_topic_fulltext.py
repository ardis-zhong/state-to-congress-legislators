#!/usr/bin/env python3
"""
Full-text model inputs for the long-input Table 6 classifier (ModernBERT, finetune_topics_long.py).

build_topic_data.py cuts every body at 4,000 characters, which is enough for RoBERTa (512 tokens). These files hold the
whole bill. The cleaning rules are the same ones (committee references, line numbers, whitespace, and for state bills
the printed header, sponsor list, clerk notes and staff summary before the bill), applied without the length cuts.
The header rules act on the first HEAD characters only, where headers are, so they can't remove anything deep in a bill.

Writes into topics_data/ (T9 drive; gitignored). xz-compressed because they are uploaded to the GPU machine:
  federal_topic_fulltext.csv.xz   bill_id, congress, label, title, body   (only bills with one of the 33 current policy
                                  areas, 101st Congress on: the training, validation and test bills)
  state_topic_fulltext.csv.xz     bill_id, title, body                    (every state bill in Table 4)

The files behind the RoBERTa runs (federal_topic_data.csv.gz, state_topic_data.csv.gz) are not changed.

USAGE (from the repo root, after build_tables.py):
  python3 replication/scripts/topics/build_topic_fulltext.py [--only federal|state]
"""

import csv
import lzma
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_topic_data import (HEADING, LEADNO, LINENO, NH_COMMITTEE, OUT, PAGELINE, STATE_DIGEST, STATE_DROP,  # noqa: E402
                              STATE_ENACT, STATE_START, T4, T5, T7, label_set)

csv.field_size_limit(sys.maxsize)
HEAD = 18000            # characters searched for headers (what build_topic_data.py cleans)
FIRST_CONGRESS = 101

# build_topic_data.REFERRAL without its leading '[^.;\n]*', which is quadratic on long unbroken text; drop_referrals()
# finds the start of the sentence itself.
REFERRAL_AT = re.compile(r"(?:referred|re-referred|rereferred|assigned|recommitted)\s+to\s+(?:the\s+)?"
                         r"(?:joint\s+|standing\s+|select\s+)?(?:committee|com\.)[^.;]{0,2000}[.;]?", re.I)
ANYWHERE = [p for p in STATE_DROP if p.pattern.startswith((r"\(cid:", "(?:Referred|Reference)"))]


def drop_referrals(text):
    out, pos = [], 0
    for m in REFERRAL_AT.finditer(text):
        start = max(text.rfind(c, pos, m.start()) for c in ".;\n") + 1
        out += [text[pos:max(start, pos)], " "]
        pos = m.end()
    return "".join(out) + text[pos:]


def clean_full(text):
    text = text.replace("\r", "")
    m = HEADING.search(text[:6000])
    if m:
        text = text[m.start():]
    text = drop_referrals(text)
    text = LINENO.sub("", text)
    text = LEADNO.sub("", text)
    text = re.sub(r"[_=\-]{5,}", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = NH_COMMITTEE.sub(" ", text[:HEAD]) + text[HEAD:]
    if len(PAGELINE.findall(text[:HEAD])) >= 10:
        text = PAGELINE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_state_full(text):
    t = clean_full(text)
    head, rest = t[:HEAD], t[HEAD:]
    m = STATE_START.search(head)
    if m and m.start() > 0 and len(t) - m.start() >= 200:
        head = head[m.start():]
    for p in STATE_DROP:
        head = p.sub(" ", head)
    for p in ANYWHERE:
        rest = p.sub(" ", rest)
    head = re.sub(r"\s+", " ", head).lstrip()
    t = head + rest
    d = STATE_DIGEST.search(head)
    if d:
        e = STATE_ENACT.search(t, d.end())
        if e:
            t = t[:d.start()] + " " + t[e.start():]
    return re.sub(r"\s+", " ", t).strip()


def write(name, head, rows):
    path = os.path.join(OUT, name)
    n = with_text = chars = 0
    with lzma.open(path + ".part", "wt", newline="", encoding="utf-8", preset=4) as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(head)
        for r in rows:
            w.writerow(r)
            n += 1
            with_text += bool(r[-1])
            chars += len(r[-1])
            if n % 20000 == 0:
                print(f"  {n:,}", flush=True)
    os.replace(path + ".part", path)
    print(f"Wrote {path}: {n:,} bills, {with_text:,} with text, {chars / 1e6:,.0f} million characters, "
          f"{os.path.getsize(path) / 1e6:,.0f} MB", flush=True)


def federal():
    meta = {}
    with open(T7, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["bill_id"] not in meta and label_set(r["topic"]) == "current" and int(r["congress"]) >= FIRST_CONGRESS:
                meta[r["bill_id"]] = (r["congress"], r["topic"], r["bill_name"])
    done = set()
    with open(T5, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            b = r["bill_id"]
            if b in meta and b not in done:
                done.add(b)
                yield [b, *meta[b], clean_full(r["bill_text"])]
    for b, m in meta.items():
        if b not in done:
            yield [b, *m, ""]


def state():
    done = set()
    with open(T4, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["bill_id"] not in done:
                done.add(r["bill_id"])
                yield [r["bill_id"], r["bill_name"], clean_state_full(r["bill_text"])]


if __name__ == "__main__":
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    if only in (None, "state"):
        write("state_topic_fulltext.csv.xz", ["bill_id", "title", "body"], state())
    if only in (None, "federal"):
        write("federal_topic_fulltext.csv.xz", ["bill_id", "congress", "label", "title", "body"], federal())
