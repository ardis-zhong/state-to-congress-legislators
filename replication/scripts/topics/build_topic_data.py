#!/usr/bin/env python3
"""
Model inputs for the Table 6 topic classifier (RoBERTa fine-tuned on Congress.gov policy areas).

Writes two files into topics_data/ (symlink to the T9 drive; gitignored):

  federal_topic_data.csv.gz   one row per federal bill or resolution in Table 7:
      bill_id, congress, year, type, label, label_set, committees, title, body
      label      Table 7's Congress.gov policy area ('' when none)
      label_set  'current'  = one of the 33 current Congress.gov policy areas (training data)
                 'retired'  = Commemorations (used through the 110th Congress, 2008; kept apart: see --label-set in
                              finetune_topics.py)
                 'legacy'   = a 1970s legislative subject term (93rd-95th Congresses), not a policy area: not used
                 'none'     = no policy area (1969-1972 bills, a few recent ones)
  state_topic_data.csv.gz     one row per state bill in Table 4:
      bill_id, state, year, text_source, committees, subjects, title, body
      subjects   the legislature's own subject-index terms as LegiScan carries them ('; '-joined; blank when the state
                 or source has none)

title = the bill's title (Table 7 bill_name / Table 4 bill_name). body = the bill text with the parts that name
committees or sponsors cut away, so the model cannot learn topics from committee names (committees are used to check
its accuracy): the text starts at its enacting heading ('A BILL', 'AN ACT', 'JOINT RESOLUTION', 'An act to amend ...')
when one appears near the top, any sentence saying the measure was referred to a committee is removed, line numbers
are dropped, whitespace is collapsed, and the body is cut at BODY_CHARS characters (RoBERTa reads 512 tokens, about
2,000-2,500 characters, so the cut never binds the model). State bodies are also stripped of the headers, sponsor
lists, clerk notes and staff summaries legislatures print before the bill itself (clean_state_body).

USAGE (from the repo root, after build_tables.py):  python3 replication/scripts/topics/build_topic_data.py
"""

import csv
import glob
import gzip
import json
import os
import re
import sys
import zipfile

csv.field_size_limit(sys.maxsize)

T4 = "datasets/csv/table4_state_bill_text.csv"
T5 = "datasets/csv/table5_federal_bill_text.csv"
T7 = "datasets/csv/table7_federal_bill_topics.csv"
LEGISCAN = "legiscan_dataset_cache"
OUT = "topics_data"
BODY_CHARS = 4000

CURRENT = [
    "Agriculture and Food", "Animals", "Armed Forces and National Security", "Arts, Culture, Religion",
    "Civil Rights and Liberties, Minority Issues", "Commerce", "Congress", "Crime and Law Enforcement",
    "Economics and Public Finance", "Education", "Emergency Management", "Energy", "Environmental Protection",
    "Families", "Finance and Financial Sector", "Foreign Trade and International Finance",
    "Government Operations and Politics", "Health", "Housing and Community Development", "Immigration",
    "International Affairs", "Labor and Employment", "Law", "Native Americans", "Private Legislation",
    "Public Lands and Natural Resources", "Science, Technology, Communications", "Social Sciences and History",
    "Social Welfare", "Sports and Recreation", "Taxation", "Transportation and Public Works",
    "Water Resources Development",
]
RETIRED = ["Commemorations"]

HEADING = re.compile(r"^[ \t]*(A BILL\b|AN ACT\b|An Act\b|An act\b|JOINT RESOLUTION\b|CONCURRENT RESOLUTION\b|"
                     r"(?:HOUSE |SENATE |ASSEMBLY )?(?:JOINT |CONCURRENT )?RESOLUTION\b|A RESOLUTION\b|"
                     r"A JOINT RESOLUTION\b|A CONCURRENT RESOLUTION\b|MEMORIAL\b|A MEMORIAL\b)", re.M)
REFERRAL = re.compile(r"[^.;\n]*(?:referred|re-referred|rereferred|assigned|recommitted)\s+to\s+(?:the\s+)?"
                      r"(?:joint\s+|standing\s+|select\s+)?(?:committee|com\.)[^.;]*[.;]?", re.I)
LINENO = re.compile(r"[ \t]+\d{1,3}[ \t]*$", re.M)          # Ohio/Michigan-style trailing line numbers
LEADNO = re.compile(r"^[ \t]*\d{1,4}[ \t]+(?=\S)", re.M)     # leading line numbers ('1 To amend ...')
PAGELINE = re.compile(r"(?<!\S)\d{1,3}-\d{1,2}(?!\S)")          # Texas page-line numbers ('1-1 AN ACT 1-2 relating')
NH_COMMITTEE = re.compile(r"\bCOMMITTEE\s*:.*?(?=\s(?:AMENDED ANALYSIS|ANALYSIS|AN ACT|A RESOLUTION)\b)")  # NH header line


def clean_body(text, limit=BODY_CHARS):
    text = text[:6000 + 3 * BODY_CHARS].replace("\r", "")     # only the start is kept: don't scan whole bills
    m = HEADING.search(text[:6000])
    if m:
        text = text[m.start():]
    text = REFERRAL.sub(" ", text)
    text = LINENO.sub("", text)
    text = LEADNO.sub("", text)
    text = re.sub(r"[_=\-]{5,}", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = NH_COMMITTEE.sub(" ", text)
    if len(PAGELINE.findall(text)) >= 10:                   # only texts printed with page-line numbers
        text = PAGELINE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# State texts (added 2026-12-03 after the first full run labeled many state bills 'Congress'): legislatures print
# headers before the bill (session, 'LEGISLATIVE ASSEMBLY', sponsor lists, clerk notes, amendment legends) and staff
# summaries ('Bill Summary ... The bill requires', 'Analysis by the Legislative Reference Bureau ... This bill'). The
# federal training texts have neither; the only federal texts with such procedural wording are House rules resolutions,
# labeled Congress. So state bodies start at the bill's own opening, the boilerplate below is removed, and a staff
# summary is dropped when the bill's enacting/resolving words follow it. Federal bodies are unchanged.
STATE_START = re.compile(
    r"\bA BILL\b|\bA Bill\b(?!\s+\d)|\bA bill\b|\bAN ACT\b|\bAn Act\b|\bAn act\b|"
    r"\bA\s?A\s?N\s?CT\b|\bA\sN\sA\sC\sT\b|\bA\sB\sI\sL\sL\b|\b(?:A\s)?R\sE\sS\sO\sL\sU\sT\sI\sO\sN\b|"
    r"\bAN?\s(?:JOINT\s|CONCURRENT\s|HOUSE\s|SENATE\s|ASSEMBLY\s)*RESOLUTION\b|"
    r"\bAN?\s(?:joint\s|concurrent\s|house\s|senate\s)*resolution\b|\bA (?:Joint |Concurrent )?Resolution\b|"
    r"\bJoint resolution\b|\b(?:House|Senate|Assembly) (?:joint |concurrent )?resolution\b|\bConcurrent resolution\b|"
    r"\bResolve,|\bA (?:JOINT )?MEMORIAL\b|\bA (?:joint )?memorial\b|\bLONG TITLE\b|\bWHEREAS\b|\bWhereas,|"
    r"\bRelating to\b|\bBE IT (?:ENACTED|RESOLVED)\b|\bBe [Ii]t (?:[Ee]nacted|[Rr]esolved)\b|\bIt is enacted\b")

STATE_DROP = [re.compile(p, re.S) for p in (
    r"\(Note: This summary applies.{0,400}?\)(?:\s*\))?",                                  # CO
    r"Shading denotes (?:HOUSE|SENATE) amendment\.",                                       # CO legend sentences
    r"Double underlining denotes (?:HOUSE|SENATE) amendment\.",
    r"Capital letters (?:or bold [^.]{0,40}numbers )?indicate new material [^.]{0,60}\.",
    r"Dashes through the words indicate deletions from existing (?:statute|law)\.",
    r"(?:Approved for introduction|Received by the (?:Clerk|Secretary)|\b[A-Z][A-Z.]{1,20}(?: [A-Z][A-Z.]{0,20}){0,3} (?:Clerk|Secretary) Presented by|Presented by (?:Senator|Representative)).{0,1500}?Printed on recycled paper",  # ME
    r"^[−-]?\s*\d{4} LEGISLATURE\b.{0,2500}?(?:Introduced by|INTRODUCED BY).{0,2500}?(?<=[A-Za-z]{2})\.\s+(?=[A-Z])",  # WI header + sponsors
    r"\bLONG TITLE\b",                                                                      # UT form headings
    r"Money Appropriated in this Bill:\s*None\s*",
    r"Other Special Clauses:\s*None\s*",
    r"(?:SUMMARY\s+)?The following summary is not prepared.{0,400}?(?:as introduced|of the measure)\.",  # OR
    r"Reference to the Committee on .{0,1200}?(?=Be it enacted|BE IT ENACTED|WHEREAS|Emergency preamble)",  # ME
    r"PETITION OF:.{0,4000}?(?=In the (?:Year|One Hundred)|Be it enacted|BE IT ENACTED|Resolved|RESOLVED|WHEREAS)",  # MA
    r"SPONSORS:.{0,1500}?(?=COMMITTEE:|AMENDED ANALYSIS|ANALYSIS|Explanation:|AN ACT)",    # NH
    r"Patrons?(?: Prior to Engrossment)?\s*--.{0,1500}?(?=Be it enacted|BE IT ENACTED|WHEREAS|Whereas|RESOLVED|Resolved|That |§|Section 1\b|SECTION 1\b)",  # VA
    r"Introduced By:.{0,1000}?(?=It is enacted|RESOLVED|Resolved|WHEREAS)",                # RI
    r"\(cid:\d+\)",                                                                          # UT pdf glyphs
    r"wen = lairetam derocsrednu eteled = \]lairetam detekcarb\[",                           # NM legend (reversed)
    r"underscored material = new \[bracketed material\] = delete",
    r"Stricken language would be deleted from and underlined language would be added to law as it existed prior to the [^.]{0,40}General Assembly\.",  # AR
    r"(?:Referred|Reference) to:?\s+(?:the\s+)?(?:Committee\s+on\s+)?[A-Z][^.]{0,80}\.",       # leftover referral lines
)]

STATE_DIGEST = re.compile(r"(?:Bill Summary|General Description:|Analysis by the Legislative Reference Bureau|"
                    r"Legislative Counsel.s Digest:?|LEGISLATIVE COUNSEL.S DIGEST|\b(?:ANALYSIS|DIGEST|SYNOPSIS|SUMMARY)\s+(?=[A-Z][a-z]))")
STATE_ENACT = re.compile(r"Be [Ii]t [Ee]nacted|BE IT ENACTED|The people of the state of Wisconsin|THE PEOPLE OF THE STATE OF|"
                   r"The People of the State of|It is enacted|The General Assembly of North Carolina enacts|"
                   r"RESOLVED|Resolved|WHEREAS|Whereas|Section 1\.|SECTION 1\.")


def clean_state_body(text):
    t = clean_body(text, limit=None)
    m = STATE_START.search(t)
    if m and m.start() > 0 and len(t) - m.start() >= 200:
        t = t[m.start():]
    for p in STATE_DROP:
        t = p.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    d = STATE_DIGEST.search(t)
    if d:
        e = STATE_ENACT.search(t, d.end())
        if e:
            t = t[:d.start()] + " " + t[e.start():]
    return re.sub(r"\s+", " ", t).strip()[:BODY_CHARS]


def label_set(t):
    if t in CURRENT:
        return "current"
    if t in RETIRED:
        return "retired"
    return "legacy" if t else "none"


def legiscan_subjects():
    """(session id, bill number) -> '; '-joined subject terms, from the cached LegiScan datasets."""
    want = set()
    with open(T4, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["text_source"] == "LegiScan":
                parts = r["bill_id"].split("-")
                want.add((parts[1], parts[2]))
    sids = {s for s, _ in want}
    out = {}
    for z in sorted(glob.glob(os.path.join(LEGISCAN, "*.zip"))):
        sid = os.path.basename(z).rsplit("_", 1)[-1].replace(".zip", "")
        if sid not in sids:
            continue
        zf = zipfile.ZipFile(z)
        for name in zf.namelist():
            if "/bill/" not in name or not name.endswith(".json"):
                continue
            b = json.loads(zf.read(name))["bill"]
            key = (sid, b.get("bill_number", ""))
            if key in want and b.get("subjects"):
                out[key] = "; ".join(s["subject_name"] for s in b["subjects"] if s.get("subject_name"))
    return out


def federal():
    meta = {}
    with open(T7, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["bill_id"] not in meta:
                meta[r["bill_id"]] = r
    path = os.path.join(OUT, "federal_topic_data.csv.gz")
    done, counts = set(), {}
    with gzip.open(path + ".part", "wt", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["bill_id", "congress", "year", "type", "label", "label_set", "committees", "title", "body"])

        def write(r, body):
            ls = label_set(r["topic"])
            counts[ls] = counts.get(ls, 0) + 1
            w.writerow([r["bill_id"], r["congress"], r["year"], r["bill_id"].split("-")[1], r["topic"], ls,
                        r["committees"], r["bill_name"], body])

        with open(T5, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                b = r["bill_id"]
                if b in done or b not in meta:
                    continue
                done.add(b)
                write(meta[b], clean_body(r["bill_text"]))
        for b, r in meta.items():
            if b not in done:
                write(r, "")
    os.replace(path + ".part", path)
    print(f"Wrote {path}: {len(meta)} measures ({len(done)} with text); label sets {counts}")


def state():
    subj = legiscan_subjects()
    path = os.path.join(OUT, "state_topic_data.csv.gz")
    done, with_subj, with_com = set(), 0, 0
    with gzip.open(path + ".part", "wt", newline="", encoding="utf-8") as g, \
            open(T4, newline="", encoding="utf-8") as f:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["bill_id", "state", "year", "text_source", "committees", "subjects", "title", "body"])
        for r in csv.DictReader(f):
            b = r["bill_id"]
            if b in done:
                continue
            done.add(b)
            s = ""
            if r["text_source"] == "LegiScan":
                parts = b.split("-")
                s = subj.get((parts[1], parts[2]), "")
            with_subj += bool(s)
            with_com += bool(r["committees"])
            w.writerow([b, r["state"], r["year"], r["text_source"], r["committees"], s, r["bill_name"],
                        clean_state_body(r["bill_text"])])
    os.replace(path + ".part", path)
    print(f"Wrote {path}: {len(done)} bills; {with_com} with committees, {with_subj} with LegiScan subject terms")


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None   # --only federal|state
    if only in (None, "federal"):
        federal()
    if only in (None, "state"):
        state()
