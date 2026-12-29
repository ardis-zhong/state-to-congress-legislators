#!/usr/bin/env python3
"""
Validate the tables in datasets/ before publishing them.

CHECKS (no network access; reads datasets/, replication/data/, and the
congress-legislators term records at the repo root):
  Every table   columns match the spec; every bioguide_id is in the population;
                no duplicate rows on the table's key; required cells not blank;
                the CSV and .dta versions hold the same rows and values.
  Table 1-2     one row per person; values from the documented sets.
  Table 3       scores >= 0; federal scores only for Congresses the person
                served in (official term records).
  Table 4       bill year inside the person's researched state-legislature
                years (+/- 1; flags possible wrong-person matches); text present.
  Table 5, 7    every bill introduced while its sponsor served in that chamber
                (official term records); year consistent with Congress;
                Table 5's bills are all in Table 7.
  Table 4, 5    the bill text names its own bill number (flags mismatched text);
                the text is not a placeholder page.
  Table 6       the same person-bills as Table 4 (and the same names, sessions,
                years); topic and topic2 two different policy areas of the 33;
                topic_prob between 1/33 and 1; one topic, topic_prob, topic2 and
                passed value per bill; passed Yes / No / Unknown;
                measure_type one of six types.

Also writes a random spot-check sample, with links to the original source
pages, to validation_sample.tsv for checking by hand.

USAGE (from the repo root):
    python3 replication/validate_tables.py            # all tables present
    python3 replication/validate_tables.py 5 7        # just these
"""

import collections
import csv
import datetime
import hashlib
import json
import os
import random
import re
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_tables import TABLES, DATASETS_DIR, PERSON_LEVEL, LEGISLATOR_FILES  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "topics"))
from build_topic_data import CURRENT as POLICY_AREAS  # noqa: E402  the 33 labels the Table 6 model predicts
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "state"))
from page_furniture import ERROR_PAGE, FOOTER_WORDS  # noqa: E402

SAMPLE_OUT = "validation_sample.tsv"
# Rows flagged by a check, looked at by hand, and found correct (with the reason).
REVIEWED = "replication/data/reference/validation_reviewed.csv"
OCR_DIGITS = str.maketrans({"I": "1", "i": "1", "l": "1", "|": "1", "o": "0", "O": "0", "S": "5", "s": "5"})
TYPE_NAMES = {"HR": "house-bill", "S": "senate-bill", "HRES": "house-resolution",
              "SRES": "senate-resolution", "HJRES": "house-joint-resolution",
              "SJRES": "senate-joint-resolution", "HCONRES": "house-concurrent-resolution",
              "SCONRES": "senate-concurrent-resolution"}
TYPE_TEXT = {"HR": r"H\.\s?R\.", "S": r"S\.", "HRES": r"H\.\s?RES\.", "SRES": r"S\.\s?RES\.",
             "HJRES": r"H\.\s?J\.\s?RES\.", "SJRES": r"S\.\s?J\.\s?RES\.",
             "HCONRES": r"H\.\s?CON\.\s?RES\.", "SCONRES": r"S\.\s?CON\.\s?RES\."}
KEYS = {1: ["bioguide_id"], 2: ["bioguide_id"], 3: ["bioguide_id", "session", "level", "chamber"],
        4: ["bioguide_id", "bill_id"], 5: ["bioguide_id", "bill_id"], 6: ["bioguide_id", "bill_id"],
        7: ["bioguide_id", "bill_id"], 8: ["bioguide_id", "session", "level", "chamber"]}
ALLOWED = {
    1: {"federal_chamber": {"House", "Senate", "Both"}},
    2: {"gender": {"Male", "Female"}, "veteran": {"Yes", "No", "Not found"}},
    3: {"level": {"Federal", "State"}, "chamber": {"House", "Senate", "Upper", "Lower"}},
    4: {"text_source": {"LegiScan", "California Legislature", "Florida Legislature", "Virginia General Assembly",
                         "Ohio General Assembly", "Illinois General Assembly", "Michigan Legislature",
                         "West Virginia Legislature", "Maryland General Assembly",
                         "Pennsylvania General Assembly", "Washington Legislature",
                         "North Carolina General Assembly", "Wisconsin Legislature", "New Jersey Legislature",
                         "Minnesota Legislature", "Texas Legislature",
                         "Louisiana Legislature", "South Carolina Legislature",
                         "Missouri Senate", "Hawaii State Legislature", "Kentucky General Assembly",
                         "Arkansas General Assembly", "Iowa General Assembly", "Alaska Legislature",
                         "New Mexico Legislature", "Nevada Legislature", "Oregon Legislature",
                         "Mississippi Legislature", "Wyoming Legislature", "Nebraska Legislature",
                         "South Dakota Legislature", "North Dakota Legislative Assembly",
                         "Rhode Island General Assembly", "Georgia General Assembly (Internet Archive)",
                         "Connecticut General Assembly", "New York State Assembly",
                         "New Hampshire General Court (Internet Archive)", "New Hampshire General Court", "Idaho Legislature",
                         "Massachusetts General Court (Internet Archive)",
                         "Tennessee General Assembly (Internet Archive)",
                         "Oregon Legislature (Internet Archive)", "Arizona Legislature (Internet Archive)",
                         "Colorado General Assembly (Internet Archive)", "Florida Legislature (Internet Archive)",
                         "Missouri House of Representatives", "Missouri House of Representatives (Internet Archive)",
                         "Oklahoma Legislature (Internet Archive)", "New Jersey Legislature (Internet Archive)"},
        "text_version": {"Introduced", "Prefiled", "Draft", "Amended", "Reported", "Engrossed", "Adopted", "Enrolled", "Chaptered"},
        "first_named": {"Yes", "No", "Unknown"}},
    5: {"chamber": {"House", "Senate"}, "text_source": {"Congress.gov", "Statutes at Large"}},
    6: {"passed": {"Yes", "No", "Unknown"},
        "measure_type": {"bill", "constitutional_amendment", "joint_resolution", "concurrent_resolution",
                         "simple_resolution", "memorial"}},
    7: {"passed": {"Yes", "No"}, "source": {"Congress.gov", "Congressional Bills Project"}},
    8: {"level": {"Federal", "State"}, "chamber": {"House", "Senate", "Upper", "Lower"}},
}

problems = []


def report(table, check, failures, total, examples=(), warn_only=False):
    status = "OK  " if not failures else ("WARN" if warn_only else "FAIL")
    print(f"  [{status}] {check}: {failures} of {total}")
    for e in list(examples)[:5]:
        print(f"           e.g. {e}")
    if failures and not warn_only:
        problems.append((table, check, failures))


def load(n, text=True):
    fname, cols = TABLES[n]
    path = os.path.join(DATASETS_DIR, "csv", fname + ".csv")
    if not os.path.exists(path):
        return None, cols
    use = None if text else [c for c in cols if c not in ("bill_text",)]
    return pd.read_csv(path, dtype=str, keep_default_na=False, usecols=use), cols


def service(people_terms):
    """bioguide -> list of (type 'rep'/'sen', start date, end date)."""
    out = {}
    for bg, terms in people_terms.items():
        out[bg] = [(t["type"], datetime.date.fromisoformat(t["start"]),
                    datetime.date.fromisoformat(t["end"])) for t in terms]
    return out


def main():
    nums = [int(a) for a in sys.argv[1:]] or sorted(TABLES)
    population = {}
    with open(PERSON_LEVEL, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            population[r["BioguideId"]] = r
    terms = {}
    for path in LEGISLATOR_FILES:
        with open(path, encoding="utf-8") as f:
            for p in json.load(f):
                terms[p["id"]["bioguide"]] = p["terms"]
    serv = service(terms)
    random.seed(20261011)
    sample = []
    tables = {}

    for n in nums:
        fname, cols = TABLES[n]
        df, _ = load(n)
        if df is None:
            print(f"\nTable {n} ({fname}): not built yet, skipped")
            continue
        tables[n] = df
        print(f"\nTable {n} ({fname}): {len(df):,} rows")
        report(n, "columns match the spec", int(list(df.columns) != cols), 1, [list(df.columns)])
        bad = df[~df.bioguide_id.isin(population)]
        report(n, "bioguide_id in population", len(bad), len(df), bad.bioguide_id.head())
        dup = df[df.duplicated(KEYS[n], keep=False)]
        report(n, f"unique on {'+'.join(KEYS[n])}", len(dup), len(df), dup[KEYS[n]].head().values.tolist())
        required = [c for c in cols if c not in ("topic", "bill_name", "committees")]   # committees blank = no referral record
        if n == 8:   # the other columns are blank where the source has no usable value
            required = cols[:7]
        blank = df[(df[required] == "").any(axis=1)]
        report(n, "no blank required cells", len(blank), len(df),
               [(r.bioguide_id, [c for c in required if r[c] == ""]) for _, r in blank.head().iterrows()])
        for col, ok in ALLOWED.get(n, {}).items():
            bad = df[~df[col].isin(ok)]
            report(n, f"{col} in {sorted(ok)}", len(bad), len(df), bad[col].head().tolist())

        # CSV vs .dta
        dta = os.path.join(DATASETS_DIR, "dta", fname + ".dta")
        if os.path.exists(dta):
            d = pd.read_stata(dta, columns=[c for c in cols if c != "bill_text"])
            same_shape = len(d) == len(df)
            mism = 0
            if same_shape:
                for c in d.columns:
                    if pd.api.types.is_numeric_dtype(d[c]):  # compare numbers as numbers
                        a = pd.to_numeric(df[c], errors="coerce")
                        mism += int((~((a - d[c]).abs() < 1e-6) & ~(a.isna() & d[c].isna())).sum())
                    else:                                     # text exactly
                        mism += int((df[c].values != d[c].fillna("").astype(str).values).sum())
            report(n, ".dta matches the CSV (rows and values)", int(not same_shape) + mism,
                   len(df), [] if same_shape else [f"{len(d)} vs {len(df)} rows"])

        if n == 2:   # occupation: one or more categories, or one of the two "no information" values
            from_rules = {"Law", "Business", "Education", "Health", "Agriculture", "Journalism", "Law enforcement/military",
                          "Labor/trades", "Science/engineering", "Other"}
            bad = [v for v in df.occupation if v not in ("None stated", "Not found")
                   and (not set(v.split("; ")) <= from_rules or len(set(v.split("; "))) != len(v.split("; ")))]
            report(n, "occupation uses the listed categories, each once", len(bad), len(df), bad[:5])
            bad = df[(df.occupation == "Not found") & (df.veteran != "Not found")]
            report(n, "occupation 'Not found' only where no biography exists", len(bad), len(df), bad.bioguide_id.head().tolist())

        if n == 3:
            les = pd.to_numeric(df.les, errors="coerce")
            report(n, "scores are numbers >= 0", int((les.isna() | (les < 0)).sum()), len(df))
            fed = df[df.level == "Federal"]
            bad = []
            first = 1787 + 2 * pd.to_numeric(fed.session)
            off = fed[pd.to_numeric(fed.year) != first]
            report(n, "federal year = first year of the Congress", len(off), len(fed),
                   [f"{r.bioguide_id} {r.session} {r.year}" for r in off.head().itertuples()])
            for r in fed.itertuples():
                c = int(r.session)
                lo, hi = datetime.date(1787 + 2 * c, 1, 3), datetime.date(1789 + 2 * c, 1, 3)
                typ = "rep" if r.chamber == "House" else "sen"
                if not any(t == typ and s < hi and e > lo for t, s, e in serv.get(r.bioguide_id, [])):
                    bad.append((r.bioguide_id, r.name, r.chamber, c))
            report(n, "federal score only for a Congress served in that chamber", len(bad), len(fed), bad)
            for r in df.sample(min(10, len(df))).itertuples():
                sample.append([3, r.bioguide_id, r.name, f"{r.level} {r.chamber} {r.session}", r.les,
                               "https://thelawmakers.org/data-download"])

        if n == 8:
            num = df[cols[8:]].apply(pd.to_numeric, errors="coerce")
            text = ((df[cols[8:]] != "") & num.isna()).any(axis=1)
            report(n, "measures are numbers or blank", int(text.sum()), len(df))
            limits = {"majority_party": (0, 1), "committee_chair": (0, 1), "subcommittee_chair": (0, 1),
                      "seniority": (1, 35), "vote_share": (20, 100), "district_population": (300000, 1200000),
                      "district_land_sqmi": (5, 600000), "district_pct_urban": (0, 100),
                      "district_median_income": (5000, 200000), "district_income_year": (1979, 2019),
                      "district_pct_bachelors": (2, 80), "district_pct_white": (0, 100),
                      "district_pct_black": (0, 100), "district_pct_hispanic": (0, 100)}
            for c, (lo, hi) in limits.items():
                off = num[c].notna() & ~num[c].between(lo, hi)
                report(n, f"{c} between {lo} and {hi}", int(off.sum()), int(num[c].notna().sum()),
                       df[off][["bioguide_id", "session", c]].head().values.tolist())
            for c in ("majority_party", "committee_chair", "subcommittee_chair"):
                off = num[c].notna() & ~num[c].isin([0, 1])
                report(n, f"{c} is 0 or 1", int(off.sum()), len(df))
            fed = df.level == "Federal"
            off = fed & (num[["majority_party", "committee_chair", "seniority"]].isna().any(axis=1))
            report(n, "every federal row has majority, chair and seniority", int(off.sum()), int(fed.sum()))
            off = (df.chamber != "House") & (df[[c for c in cols if c.startswith("district_")]] != "").any(axis=1)
            report(n, "district measures only for U.S. House members", int(off.sum()), len(df))
            t3, _ = load(3)
            if t3 is not None:
                same = (t3[KEYS[3]].values == df[KEYS[8]].values).all() if len(t3) == len(df) else False
                report(n, "rows match Table 3 one to one", int(not same), 1)

        if n in (5, 7):
            bad, badyear = [], []
            for r in df.itertuples():
                c, typ, num = r.bill_id.split("-")
                c = int(c)
                if r.year and not (1787 + 2 * c <= int(r.year) <= 1789 + 2 * c):
                    badyear.append((r.bill_id, r.year))
                chamber = "rep" if typ.startswith("H") else "sen"
                lo, hi = datetime.date(1787 + 2 * c, 1, 1), datetime.date(1789 + 2 * c, 1, 4)
                if not any(t == chamber and s < hi and e > lo for t, s, e in serv.get(r.bioguide_id, [])):
                    bad.append((r.bioguide_id, r.name, r.bill_id))
            report(n, "sponsor served in that chamber during that Congress", len(bad), len(df), bad)
            report(n, "year falls within the bill's Congress", len(badyear), len(df), badyear)

        if n == 5 and 7 in tables or (n == 7 and 5 in tables):
            t5, t7 = tables.get(5), tables.get(7)
            if t5 is not None and t7 is not None:
                k7 = set(zip(t7.bioguide_id, t7.bill_id))
                miss = [k for k in zip(t5.bioguide_id, t5.bill_id) if k not in k7]
                report(5, "every Table 5 bill is in Table 7", len(miss), len(t5), miss)

        if n == 4:
            bad = []
            for r in df.itertuples():
                yrs = [int(y) for y in re.findall(r"(?:19|20)\d\d", population[r.bioguide_id]["StateLegYears"])]
                if re.search(r"\bpresent\b", population[r.bioguide_id]["StateLegYears"], re.I):
                    yrs.append(2026)
                if yrs and not (min(yrs) - 1 <= int(r.year) <= max(yrs) + 1):
                    bad.append((r.bioguide_id, r.name, r.bill_id, r.year,
                                population[r.bioguide_id]["StateLegYears"][:40]))
            report(n, "bill year within researched state-legislature years (+/-1)", len(bad), len(df), bad)

        if n == 6:
            t4 = tables.get(4)
            if t4 is None:
                t4, _ = load(4, text=False)
            if t4 is None:
                print("  [info] Table 4 not built: Table 6's row checks skipped")
            else:
                report(n, "one row per Table 4 row", abs(len(df) - len(t4)), len(t4))
                k4, k6 = set(zip(t4.bioguide_id, t4.bill_id)), set(zip(df.bioguide_id, df.bill_id))
                report(n, "every row is a Table 4 person-bill", len(k6 - k4), len(df), sorted(k6 - k4))
                report(n, "every Table 4 person-bill is here", len(k4 - k6), len(t4), sorted(k4 - k6))
                same = t4.merge(df, on=["bioguide_id", "bill_id"], suffixes=("_4", "_6"))
                diff = same[(same.state_session_4 != same.state_session_6) | (same.congress_4 != same.congress_6) |
                            (same.year_4 != same.year_6) | (same.bill_name_4 != same.bill_name_6)]
                report(n, "bill_name, state_session, congress, year as in Table 4", len(diff), len(same),
                       diff.bill_id.head().tolist())
            bad = df[~df.topic.isin(POLICY_AREAS)]
            report(n, "topic is one of the 33 Congress.gov policy areas", len(bad), len(df), bad.topic.head().tolist())
            bad = df[~df.topic2.isin(POLICY_AREAS) | (df.topic2 == df.topic)]
            report(n, "topic2 is another of the 33 policy areas", len(bad), len(df), bad.bill_id.head().tolist())
            prob = pd.to_numeric(df.topic_prob, errors="coerce")
            # the top area of 33 has probability above 1/33; topic_prob is that probability, so it can't be below 1/33
            bad = df[prob.isna() | (prob < 1 / 33) | (prob > 1)]
            report(n, "topic_prob between 1/33 and 1", len(bad), len(df), bad.bill_id.head().tolist())
            per_bill = df.groupby("bill_id").agg(topics=("topic", "nunique"), passed=("passed", "nunique"),
                                                 probs=("topic_prob", "nunique"), topics2=("topic2", "nunique"))
            bad = per_bill[(per_bill.topics > 1) | (per_bill.passed > 1) | (per_bill.probs > 1) | (per_bill.topics2 > 1)]
            report(n, "one topic, topic_prob, topic2 and passed value per bill", len(bad), len(per_bill), bad.index[:5].tolist())
            t1, _ = load(1, text=False)
            if t1 is not None:
                bad = df[~df.bioguide_id.isin(set(t1.bioguide_id))]
                report(n, "bioguide_id in Table 1", len(bad), len(df), bad.bioguide_id.head().tolist())
            for r in df.sample(min(10, len(df))).itertuples():
                sample.append([6, r.bioguide_id, r.name, r.bill_id,
                               f"{r.state_session}; topic={r.topic}; passed={r.passed}; {r.bill_name[:60]}",
                               "look up in Table 4 (bill_text) and the state's archive"])

        if n in (4, 5):
            # placeholder pages served instead of the document (e.g. Hawaii's "only the PDF
            # version of this document is available")
            # and web error pages (2026-12-19: 41 rows in Table 4); a short text is searched whole
            stub = [(r.bill_id, r.bill_text[:80]) for r in df.itertuples()
                    if ERROR_PAGE.search(r.bill_text[:2000 if len(r.bill_text) < 8000 else 500])]
            report(n, "text is not a placeholder or error page", len(stub), len(df), stub)

            # the site's own footer printed after the bill
            foot = [(r.bill_id, r.bill_text[-80:]) for r in df.itertuples() if FOOTER_WORDS.search(r.bill_text[-600:])]
            report(n, "text does not end with a website footer", len(foot), len(df), foot)

            # one page served for many bills: the same text (letters only, so numbers and dates don't hide it) under
            # three or more bills. Genuine series (budget spot bills, adjournment resolutions) make this a warning.
            same = collections.defaultdict(set)
            for r in df.itertuples():
                same[hashlib.md5(re.sub(r"[^a-z]+", "", r.bill_text.lower()).encode()).hexdigest()].add(r.bill_id)
            same = sorted((v for v in same.values() if len(v) >= 3), key=len, reverse=True)
            report(n, "same text under 3 or more bills (look at any new group)", len(same), len(df),
                   [(len(v), sorted(v)[0]) for v in same], warn_only=True)

            # characters that mean a text was decoded wrongly or carries binary junk
            ctrl = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
            junk = [(r.bill_id, len(ctrl.findall(r.bill_text))) for r in df.itertuples()
                    if ctrl.search(r.bill_text)]
            report(n, "text has no control characters", len(junk), len(df), junk)
            raw_file = [r.bill_id for r in df.itertuples() if r.bill_text.startswith(("%PDF", "{\\rtf", "PK\x03", "<html", "<!DOCTYPE"))]
            report(n, "text is not a raw file or web page", len(raw_file), len(df), raw_file)
            lost = [(r.bill_id, r.bill_text.count("\ufffd")) for r in df.itertuples()
                    if r.bill_text.count("\ufffd") >= 5]
            report(n, "text has fewer than 5 replacement characters", len(lost), len(df), lost, warn_only=True)
            short = [(r.bill_id, r.bill_text[:80]) for r in df.itertuples() if len(r.bill_text) < 200]
            report(n, "text is at least 200 characters", len(short), len(df), short, warn_only=True)

            miss, statutes_caption = [], []
            for r in df.itertuples():
                text = re.sub(r"\s+", " ", r.bill_text.replace("\xa0", " ")).upper()
                if n == 5:
                    c, typ, num = r.bill_id.split("-")
                    ok = re.search(TYPE_TEXT[typ] + r"\s*" + num + r"\b", text[:3000]) is not None
                    if not ok and r.text_source == "Statutes at Large":
                        # scanned margin notes: OCR letters for digits ('[H. R. II334]'), spaces inside the number;
                        # a law's text starts at the heading it was matched on (fetch_statutes_text.py)
                        raw = re.sub(r"\s+", " ", r.bill_text[:3000]).translate(OCR_DIGITS)
                        ok = (re.search(r"(?<!\d)" + r"\s?".join(num) + r"(?!\d)", raw) is not None
                              or re.match(r"[^\n]{0,30}?(PUBLIC|PRIVATE)\s*L", text[:60]) is not None)
                        if not ok:
                            statutes_caption.append((r.bill_id, text[:80]))
                            continue
                else:
                    # California archive IDs end in X<n> for extraordinary sessions (CA-1993-SB2X1)
                    number = re.sub(r"X\d+$", "", r.bill_id.split("-", 2)[2]) if r.text_source != "LegiScan" \
                        else r.bill_id.split("-", 2)[2]
                    digits = re.sub(r"\D", "", number).lstrip("0")
                    if not digits:  # lettered numbers (e.g. Michigan "HJR F") can't be checked
                        continue
                    ok = re.search(r"(?<!\d)0*" + digits + r"(?!\d)", text) is not None
                if not ok:
                    miss.append((r.bill_id, text[:80]))
            with open(REVIEWED, newline="", encoding="utf-8") as f:
                accepted = {r["bill_id"] for r in csv.DictReader(f)
                            if r["table"] == str(n) and r["check"] == "bill_number_in_text"}
            if accepted:
                n_acc = sum(1 for m in miss if m[0] in accepted)
                miss = [m for m in miss if m[0] not in accepted]
                print(f"  [info] {n_acc} flagged row(s) reviewed by hand and accepted ({REVIEWED})")
            # Many states' documents omit the number (Kentucky drafts, Indiana "No. ____",
            # NC/SC/MN layouts), so for state bills this is a warning to look at, not an error.
            report(n, "text names its own bill number", len(miss), len(df), miss, warn_only=(n == 4))
            if n == 5:
                # concurrent resolutions whose bracket is unreadable were identified by their printed caption
                # matching GPO's title (fetch_statutes_text.py); listed for a look, not an error
                report(n, "Statutes text names its bill number (else identified by caption)", len(statutes_caption),
                       len(df), statutes_caption, warn_only=True)

        if n in (4, 5, 7):
            for r in df.sample(min(10, len(df))).itertuples():
                if n == 4 and r.text_source == "Georgia General Assembly (Internet Archive)":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = (f"https://web.archive.org/web/2010/http://www.legis.state.ga.us/legis/"
                           f"{yr}_{(int(yr) + 1) % 100:02d}/")
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Connecticut General Assembly":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = (f"https://www.cga.ct.gov/ps{int(yr) % 100:02d}/tob/{num[0].lower()}/{num[:2].lower()}-{int(num[2:]):04d}.htm"
                           if int(yr) <= 1998 else
                           f"https://www.cga.ct.gov/{'ps99' if yr == '1999' else yr}/TOB/{num[0]}/{yr}{num[:2]}-{num[2:]}-R00-{num[:2]}.htm")
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "New York State Assembly":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://nyassembly.gov/leg/?bn={num}&term={yr}&Summary=Y&Text=Y"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "New Jersey Legislature (Internet Archive)":
                    _, yr, num = r.bill_id.split("-", 2)
                    sess = {"1996": "9697", "1998": "9899"}[yr]
                    url = f"https://web.archive.org/web/2001/http://www.njleg.state.nj.us/{sess}/Bills/"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Colorado General Assembly (Internet Archive)" \
                        and r.text_version == "Chaptered":  # session laws 1993-2006 (co_sessionlaws_bills.py)
                    _, code, num = r.bill_id.split("-", 2)
                    url = f"https://web.archive.org/web/2005/http://www.state.co.us/gov_dir/leg_dir/olls/sl{code[:4]}a/"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Oklahoma Legislature (Internet Archive)":
                    _, yr, num = r.bill_id.split("-", 2)
                    bien = {1999: "1999-00", 2000: "1999-00", 2001: "2001-02", 2002: "2001-02"}.get(int(yr), "2003-04")
                    url = f"https://web.archive.org/web/2006/http://www.lsb.state.ok.us/{bien}HB/{num}_int.rtf"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Arizona Legislature (Internet Archive)":
                    _, code, num = r.bill_id.split("-", 2)
                    leg, sess = code[:2], code[2:].lower()
                    url = f"https://web.archive.org/web/2010/http://www.azleg.gov/legtext/{leg}leg/{sess}/bills/{num.lower()}p.pdf"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "New Hampshire General Court":
                    _, yr, num = r.bill_id.split("-", 2)
                    kind, digits = re.match(r"([A-Z]+)(\d+)$", num).groups()
                    url = f"https://gc.nh.gov/legislation/{yr}/{kind}{int(digits):04d}.html"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "New Hampshire General Court (Internet Archive)":
                    _, yr, num = r.bill_id.split("-", 2)
                    kind, digits = re.match(r"([A-Z]+)(\d+)$", num).groups()
                    url = (f"https://web.archive.org/web/2010/http://www.gencourt.state.nh.us/legislation/{yr}/"
                           f"{kind}{int(digits):04d}.html")
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Massachusetts General Court (Internet Archive)":
                    _, gc, num = r.bill_id.split("-", 2)
                    folder = "house" if num[0] == "H" else "senate"
                    url = f"https://web.archive.org/web/2008/http://www.mass.gov/legis/bills/{folder}/"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Tennessee General Assembly (Internet Archive)":
                    _, ga, num = r.bill_id.split("-", 2)
                    folder = {"100": "100gahtm/100_bill", "101": "101gahtm/101_BILL"}.get(ga, "currentga/BILL")
                    url = f"https://web.archive.org/web/2008/http://www.legislature.state.tn.us/bills/{folder}/"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Idaho Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://legislature.idaho.gov/sessioninfo/{sess.replace('E', 'extra1')}/legislation/"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Wyoming Legislature":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://wyoleg.gov/{yr}/Introduced/{num}.pdf"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Rhode Island General Assembly":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://webserver.rilegislature.gov/BillText{yr[2:]}/HouseText{yr[2:]}/{num}.htm"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "South Dakota Legislature":
                    url = "https://sdlegislature.gov/Session/Archived"
                    detail = f"{r.state_session}; {r.bill_id.split('-', 2)[2]}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "North Dakota Legislative Assembly":
                    _, asm, num = r.bill_id.split("-", 2)
                    url = (f"https://ndlegis.gov/assembly/{asm}-{1997 + 2 * (int(asm) - 55)}/regular/bill-index/"
                           f"bi{re.sub(r'[^0-9]', '', num)}.html")
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Nebraska Legislature":
                    _, leg, num = r.bill_id.split("-", 2)
                    url = f"https://nebraskalegislature.gov/FloorDocs/{leg}/PDF/Intro/{num}.pdf"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Mississippi Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://billstatus.ls.state.ms.us/{sess}/pdf/mainmenu.htm"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Oregon Legislature (Internet Archive)":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://web.archive.org/web/2010/http://www.leg.state.or.us/{sess[2:4]}reg/pubs/"
                    detail = f"{r.state_session}; {num}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Oregon Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://olis.oregonlegislature.gov/liz/{sess}/Measures/Overview/{num}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Nevada Legislature":
                    url = ("https://archive.leg.state.nv.us/Session/69th1997/tracking/tracking.html"
                           if r.bill_id.startswith("NV-69-") else "https://archive.leg.state.nv.us/Session/")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "New Mexico Legislature":
                    url = "https://www.nmlegis.gov/Legislation/BillFinder/Sponsor?SponCode=HPEAR&YearStart=3&YearEnd=12&Type="
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Alaska Legislature":
                    _, leg, num = r.bill_id.split("-", 2)
                    url = f"https://www.akleg.gov/basis/Bill/Detail/{leg}?Root={num}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Iowa General Assembly":
                    _, ga, num = r.bill_id.split("-", 2)
                    url = f"https://www.legis.iowa.gov/legislation/BillBook?ga={ga[2:]}&ba={num}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Arkansas General Assembly":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://arkleg.state.ar.us/Bills/Detail?id={num}&ddBienniumSession={sess[:4]}%2F{sess[4:]}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Kentucky General Assembly":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://apps.legislature.ky.gov/record/{sess.lower()}/record.htm"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Hawaii State Legislature":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://data.capitol.hawaii.gov/sessions/session{yr}/Bills/{num}_.htm"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Missouri Senate":
                    yr = int(r.bill_id.split("-")[1])
                    url = (f"https://www.senate.mo.gov/{yr % 100:02d}info/bil-list.htm" if yr <= 2004 else
                           f"https://www.senate.mo.gov/{yr % 100:02d}info/BTS_Web/BillList.aspx?SessionType=R")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source.startswith("Missouri House of Representatives"):
                    _, code, num = r.bill_id.split("-", 2)
                    yr, sess = int(code[:4]), code[4:] or "R"
                    url = (f"https://documents.house.mo.gov/billtracking/bills{yr % 100:02d}/bills{yr % 100:02d}/{num}.htm"
                           if yr < 2000 else f"https://archive.house.mo.gov/BillContent.aspx?bill={num}&year={yr}&code={sess}")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "South Carolina Legislature":
                    _, sess, bill = r.bill_id.split("-", 2)
                    y0, num = 1993 + 2 * (int(sess) - 110), re.sub(r"\D", "", bill)
                    url = f"https://www.scstatehouse.gov/sess{sess}_{y0}-{y0 + 1}/bills/{num}.htm"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Louisiana Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://legis.la.gov/legis/BillInfo.aspx?s={sess}&b={num}&sbi=y"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Texas Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://capitol.texas.gov/BillLookup/History.aspx?LegSess={sess}&Bill={num}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "New Jersey Legislature":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = (f"https://www.njleg.state.nj.us/bill-search/{yr}/{num}" if int(yr) >= 2000 else
                           f"https://pub.njleg.gov/leg-databases/{ {'1996': '9697', '1998': '9899'}[yr]}data/DBASE.ZIP")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Minnesota Legislature":
                    _, leg, num = r.bill_id.split("-", 2)
                    typ, digits = re.match(r"([A-Z]+)(\d+)", num).groups()
                    url = f"https://www.revisor.mn.gov/bills/{leg}/{r.year}/0/{typ}/{digits}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Wisconsin Legislature":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://docs.legis.wisconsin.gov/{yr}/proposals/{num.lower()}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "North Carolina General Assembly":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://www.ncleg.gov/BillLookUp/{yr}/{num}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Washington Legislature":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://app.leg.wa.gov/billsummary?BillNumber={re.sub(r'[A-Z]', '', num)}&Year={yr}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Pennsylvania General Assembly":
                    _, yr, num = r.bill_id.split("-", 2)
                    url = f"https://www.palegis.us/legislation/bills/{yr}/{num.lower()}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Maryland General Assembly":
                    _, yr, num = r.bill_id.split("-", 2)
                    typ, digits = re.match(r"([A-Z]+)(\d+)", num).groups()
                    url = f"https://mgaleg.maryland.gov/{yr}rs/billfile/{typ.lower()}{int(digits):04d}.htm"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "West Virginia Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    st, digits = sess[4:] or "RS", re.sub(r"\D", "", num)
                    url = (f"https://www.wvlegislature.gov/Bill_Status/Bills_history.cfm?input={digits}"
                           f"&year={sess[:4]}&sessiontype={st}&btype=bill")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Michigan Legislature":
                    _, start, num = r.bill_id.split("-", 2)
                    typ, digits = re.match(r"([A-Z]+)(\d+)", num).groups()
                    url = f"https://www.legislature.mi.gov/Bills/Bill?ObjectName={r.year}-{typ}-{int(digits):04d}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Illinois General Assembly":
                    _, ga, num = r.bill_id.split("-", 2)
                    typ, digits = re.match(r"([A-Z]+)(\d+)", num).groups()
                    url = (f"https://www.ilga.gov/documents/legislation/legisnet{ga[2:]}/summary/{ga[2:]}0{typ}{int(digits):04d}.html"
                           if int(ga[2:]) <= 92 else f"https://ftp.ilga.gov/legislation/{ga[2:]}/BillStatus/XML/0{ga[2:]}00"
                           f"{dict(HJR='HJ', SJR='SJ', HJRCA='HC', SJRCA='SC').get(typ, typ)}{int(digits):04d}.xml")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Ohio General Assembly":
                    _, ga, num = r.bill_id.split("-", 2)
                    url = f"https://www.legislature.ohio.gov/legislation/{ga[2:5]}/{num.lower()}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Virginia General Assembly":
                    _, sess, num = r.bill_id.split("-", 2)
                    url = f"https://legacylis.virginia.gov/cgi-bin/legp604.exe?{sess}+sum+{num}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "Florida Legislature":
                    _, sess, num = r.bill_id.split("-", 2)
                    digits = re.sub(r"\D", "", num)
                    url = f"https://www.flsenate.gov/Session/Bill/{sess}/{digits}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4 and r.text_source == "California Legislature":
                    _, yr, num = r.bill_id.split("-", 2)
                    m = re.match(r"([A-Z]+?)(\d+)(?:X(\d+))?$", num)
                    if int(yr) >= 1999:
                        url = ("https://leginfo.legislature.ca.gov/faces/billNavClient.xhtml?bill_id="
                               f"{yr}{int(yr) + 1}{m.group(3) or 0}{m.group(1)}{m.group(2)}")
                    else:
                        typ = m.group(1).lower() + (f"x{m.group(3)}" if m.group(3) else "")
                        url = (f"https://www.leginfo.ca.gov/cgi-bin/postquery?bill_number={typ}_{m.group(2)}"
                               f"&sess={yr[2:]}{int(yr[2:]) + 1:02d}&house=B&author=")
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                elif n == 4:
                    st, sess, num = r.bill_id.split("-", 2)
                    url = f"https://legiscan.com/{st}/bill/{num}/{r.year}"
                    detail = f"{r.state_session}; {r.bill_name[:60]}"
                else:
                    c, typ, num = r.bill_id.split("-")
                    url = f"https://www.congress.gov/bill/{c}th-congress/{TYPE_NAMES[typ]}/{num}"
                    detail = r.bill_name[:60] + (f"; passed={r.passed}; topic={r.topic}" if n == 7 else "")
                sample.append([n, r.bioguide_id, r.name, r.bill_id, detail, url])

        if n in (1, 2):
            report(n, "one row per person in the population", abs(len(df) - len(population)), len(population))
            for r in df.sample(5).itertuples():
                sample.append([n, r.bioguide_id, r.name, " | ".join(str(x) for x in r[3:]), "",
                               f"https://bioguide.congress.gov/search/bio/{r.bioguide_id}"])

    with open(SAMPLE_OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["table", "bioguide_id", "name", "item", "detail", "check_at"])
        w.writerows(sample)
    print(f"\nWrote {len(sample)} spot-check rows to {SAMPLE_OUT}")
    print("\nSUMMARY:", "all checks passed" if not problems else
          "; ".join(f"Table {t}: {c} ({k})" for t, c, k in problems))


if __name__ == "__main__":
    main()
