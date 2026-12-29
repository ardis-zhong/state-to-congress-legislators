#!/usr/bin/env python3
"""
Build the 8 final tables in datasets/ from the ingredient files in
replication/data/. This is the ONE script that produces the deliverables;
everything under replication/scripts/ produces ingredients for it.

USAGE (run from the repo root):
    python3 replication/build_tables.py            # build every table that is ready
    python3 replication/build_tables.py 1 2        # build only tables 1 and 2

Each table is written as CSV (datasets/csv/) and as Stata .dta (datasets/dta/).
All are keyed on bioguide_id.
Tables 4 and 5 (full bill text) are too large for GitHub; they are gitignored
here and published on Harvard Dataverse.

A table whose ingredients or design decisions aren't settled yet is reported as
PENDING with the reason, rather than written out partially.
"""

import collections
import csv
import datetime
import json
import os
import re
import sys

DATASETS_DIR = "datasets"
PERSON_LEVEL = "replication/data/population/person_level.csv"
# Official term records from @unitedstates/congress-legislators. Downloaded to the repo
# root (gitignored) by replication/scripts/population/fetch_legislator_party_gender.py.
LEGISLATOR_FILES = ["legislators-current.json", "legislators-historical.json"]

# Column names are snake_case so they work as Stata variable names.
# For state bills, "Congressional Session" is two columns: state_session (the
# state legislature's own session, as LegiScan labels it) and congress (the
# U.S. Congress in session when the bill was introduced).
TABLES = {
    1: ("table1_state_to_federal",
        ["bioguide_id", "name", "state", "state_leg_years", "federal_years", "federal_chamber"]),
    2: ("table2_demographics",
        ["bioguide_id", "name", "gender", "veteran", "party", "race", "occupation"]),
    3: ("table3_effectiveness_scores",  # one row per score; year = first calendar year it covers
        ["bioguide_id", "name", "session", "year", "les", "level", "chamber"]),
    4: ("table4_state_bill_text",
        ["bioguide_id", "name", "bill_id", "bill_name", "state_session", "congress", "year", "state",
         "text_source", "text_version", "first_named", "committees", "bill_text"]),
    5: ("table5_federal_bill_text",
        ["bioguide_id", "name", "bill_id", "bill_name", "congress", "year", "chamber", "text_source", "bill_text"]),
    6: ("table6_state_bill_topics",
        ["bioguide_id", "name", "bill_id", "bill_name", "measure_type", "state_session", "congress", "year", "topic",
         "topic_prob", "topic2", "passed"]),
    7: ("table7_federal_bill_topics",
        ["bioguide_id", "name", "bill_id", "bill_name", "congress", "year", "topic", "passed", "source", "committees"]),
    8: ("table8_legislative_context",  # same rows as Table 3; blank = the source has no usable value
        ["bioguide_id", "name", "session", "year", "level", "chamber", "state", "district",
         "majority_party", "committee_chair", "subcommittee_chair", "seniority", "vote_share",
         "district_population", "district_land_sqmi", "district_density", "district_pct_urban",
         "district_median_income", "district_income_year", "district_pct_bachelors", "district_pct_white",
         "district_pct_black", "district_pct_hispanic"]),
}


class Pending(Exception):
    """Raised by a builder whose inputs or design decisions aren't settled yet."""


def load_person_level():
    with open(PERSON_LEVEL, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_terms():
    """Bioguide ID -> list of terms from the congress-legislators records."""
    terms = {}
    for path in LEGISLATOR_FILES:
        if not os.path.exists(path):
            raise Pending(f"{path} not found; run "
                          "replication/scripts/population/fetch_legislator_party_gender.py first")
        with open(path, encoding="utf-8") as f:
            for p in json.load(f):
                terms[p["id"]["bioguide"]] = p["terms"]
    return terms


def service_spans(terms, today):
    """Merge consecutive terms into year spans, e.g. '1973-1975, 1981-1991'.
    Terms less than 60 days apart count as continuous service; a term that
    hasn't ended yet is shown as '-present'."""
    spans = []
    for t in sorted(terms, key=lambda t: t["start"]):
        start = datetime.date.fromisoformat(t["start"])
        end = datetime.date.fromisoformat(t["end"])
        if spans and (start - spans[-1][1]).days <= 60:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return ", ".join(f"{s.year}-{'present' if e > today else e.year}" for s, e in spans)


def build_table1():
    """One row per person. federal_years comes from the official term records;
    state_leg_years is the hand-researched text (no official source exists)."""
    terms = load_terms()
    today = datetime.date.today()
    rows = []
    for p in load_person_level():
        bg = p["BioguideId"]
        if bg not in terms:
            raise Pending(f"{bg} ({p['Name']}) missing from congress-legislators records")
        by_chamber = {}
        for t in terms[bg]:
            by_chamber.setdefault({"rep": "House", "sen": "Senate"}[t["type"]], []).append(t)
        if len(by_chamber) == 1:
            chamber = next(iter(by_chamber))
            years = service_spans(by_chamber[chamber], today)
        else:
            chamber = "Both"
            order = sorted(by_chamber, key=lambda c: min(t["start"] for t in by_chamber[c]))
            years = "; ".join(f"{service_spans(by_chamber[c], today)} ({c})" for c in order)
        rows.append([bg, p["Name"], p["State"], p["StateLegYears"], years, chamber])
    return rows


DEMOGRAPHICS = "replication/data/processed/legislator_demographics.csv"
RACE = "replication/data/processed/race_by_bioguide.csv"
VETERANS = "replication/data/processed/veterans_by_bioguide.csv"
OCCUPATIONS = "replication/data/processed/occupations_by_bioguide.csv"
GENDER = {"M": "Male", "F": "Female"}


def build_table2():
    """One row per person.
    gender, party: congress-legislators records (party = most recent party in Congress).
    race: Office of the House Historian lists of Black, Hispanic, and Asian and Pacific
          Islander members; anyone on none of them is "Not on House Historian lists".
    veteran: any military service per Congressional Directory biographies
             (Yes / No / Not found -- "Not found" = no biography located).
    occupation: work before Congress per the same biographies; categories joined with "; "."""
    for path in (DEMOGRAPHICS, RACE, VETERANS, OCCUPATIONS):
        if not os.path.exists(path):
            raise Pending(f"{path} missing; see replication/README.md step 1")

    def by_id(path, key):
        with open(path, newline="", encoding="utf-8") as f:
            return {r[key]: r for r in csv.DictReader(f)}

    demo = by_id(DEMOGRAPHICS, "BioguideId")
    race = by_id(RACE, "bioguide_id")
    vets = by_id(VETERANS, "bioguide_id")
    jobs = by_id(OCCUPATIONS, "bioguide_id")
    rows = []
    for p in load_person_level():
        bg = p["BioguideId"]
        if bg not in demo or bg not in vets or bg not in jobs:
            raise Pending(f"{bg} ({p['Name']}) missing from the demographics, veteran or occupation file; rerun step 1")
        rows.append([bg, p["Name"], GENDER[demo[bg]["Gender"]], vets[bg]["veteran"],
                     demo[bg]["MostRecentParty"],
                     race[bg]["race"] if bg in race else "Not on House Historian lists",
                     jobs[bg]["occupation"]])
    return rows


CEL_HOUSE = "cel_cache/CELHouse93to118Reduced-REVISED-06.26.2025.dta"
CEL_SENATE = "cel_cache/CELSenate93to118Reduced.dta"
CEL_STATES = "cel_cache/sles_all_50_states_202609-1.dta"
SLES_MATCHES = "replication/data/processed/sles_matches.csv"


def build_table3():
    """One row per score (decided 2026-10-06/07):
    federal: Center for Effective Lawmaking LES Classic (1.0), 93rd-118th Congress, whole
             career, joined on CEL's bioguide_id; session = Congress number,
             year = first year of the Congress.
    state:   CEL State Legislative Effectiveness Scores through 2025, linked to Bioguide IDs
             by replication/scripts/effectiveness/match_sles.py; session = the state's
             two-year term as CEL labels it (e.g. 2019-2020), year = its first year."""
    for path in (CEL_HOUSE, CEL_SENATE, CEL_STATES, SLES_MATCHES):
        if not os.path.exists(path):
            raise Pending(f"{path} missing; run replication/scripts/effectiveness/ scripts first")
    import pandas as pd

    people = {p["BioguideId"]: p["Name"] for p in load_person_level()}
    rows = []
    for path, chamber in ((CEL_HOUSE, "House"), (CEL_SENATE, "Senate")):
        les = pd.read_stata(path)
        les = les[les.bioguide_id.isin(people)]
        for r in les.itertuples():
            rows.append([r.bioguide_id, people[r.bioguide_id], str(int(r.congress)),
                         1787 + 2 * int(r.congress),  # not CEL's year: its Senate file uses the election year
                         None if pd.isna(r.lesclassic) else round(float(r.lesclassic), 6), "Federal", chamber])

    sles = pd.read_stata(CEL_STATES)
    with open(SLES_MATCHES, newline="", encoding="utf-8") as f:
        matches = [m for m in csv.DictReader(f) if m["status"] == "matched"]
    for m in matches:
        ids = [int(i) for i in m["sles_ids"].split(";")]
        mine = sles[sles.sles_id.isin(ids) & sles.state.isin(m["state"].split(";"))
                    & ~sles.term.isin(m.get("exclude_terms", "").split(";"))]  # CEL errors, see sles_review.csv
        for r in mine.itertuples():
            rows.append([m["bioguide_id"], people[m["bioguide_id"]], r.term.replace("_", "-"),
                         int(r.term[:4]), None if pd.isna(r.sles) else round(float(r.sles), 6), "State",
                         "Upper" if r.chamber == "upper" else "Lower"])
    rows.sort(key=lambda r: (r[0], r[3], r[5], r[6]))
    return rows


DISTRICTS = "replication/data/processed/district_measures.csv"
DISTRICT_MEASURES = ["population", "land_sqmi", "density", "pct_urban", "median_income", "income_year",
                     "pct_bachelors", "pct_white", "pct_black", "pct_hispanic"]


def number(x):
    """A CEL cell as a number; its '.', 'NA' and empty cells as None."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if x != x else x


def seat_in(terms, congress, chamber):
    """(state, district) held in a Congress; the longest-held one if there were two. 0 = at large."""
    start, end = datetime.date(1787 + 2 * congress, 1, 3), datetime.date(1789 + 2 * congress, 1, 3)
    best = None
    for t in terms:
        if t["type"] != {"House": "rep", "Senate": "sen"}[chamber]:
            continue
        days = (min(end, datetime.date.fromisoformat(t["end"]))
                - max(start, datetime.date.fromisoformat(t["start"]))).days
        if days > 0 and (best is None or days > best[0]):
            best = (days, t["state"], t.get("district"))
    return best[1:] if best else (None, None)


# CEL vote shares that contradict the election result: left blank. Boehner 99 (two-party margin implies 68),
# Capito 56 and Cubin 55 (each repeats an earlier election; Cubin won 48.3 percent in 2006)
VOTE_SHARE_WRONG = {("B000589", 112), ("C001047", 112), ("C000962", 110)}


def build_table8():
    """The circumstances of each Table 3 score (decided 2026-12-29); one row per Table 3 row.
    majority_party, committee_chair, seniority (terms served, counting this one): Center for Effective
        Lawmaking (CEL), federal and state files. subcommittee_chair and vote_share (percent of the vote
        in the election that brought the member to this Congress; for senators, their last election):
        CEL's federal files only.
    district_*: U.S. House districts only, 93rd-117th Congress; see build_district_measures.py for
        sources and for why some are blank. State and federal district come from the official term records."""
    for path in (CEL_HOUSE, CEL_SENATE, CEL_STATES, SLES_MATCHES, DISTRICTS):
        if not os.path.exists(path):
            raise Pending(f"{path} missing; run replication/scripts/effectiveness/ and district/ scripts first")
    import pandas as pd

    people = {p["BioguideId"]: p["Name"] for p in load_person_level()}
    terms = load_terms()
    with open(DISTRICTS, newline="", encoding="utf-8") as f:
        districts = {(int(d["congress"]), d["state"], int(d["district"])): d for d in csv.DictReader(f)}
    rows = []
    for path, chamber in ((CEL_HOUSE, "House"), (CEL_SENATE, "Senate")):
        cel = pd.read_stata(path, convert_categoricals=False)
        for r in cel[cel.bioguide_id.isin(people)].itertuples():
            c = int(r.congress)
            state, cd = seat_in(terms[r.bioguide_id], c, chamber)
            d = districts.get((c, state, cd or 1), {}) if chamber == "House" else {}
            d = {k: number(d.get(k)) for k in DISTRICT_MEASURES}
            if d["population"] and d["land_sqmi"]:
                d["density"] = round(d["population"] / d["land_sqmi"], 1)
            rows.append([r.bioguide_id, people[r.bioguide_id], str(c), 1787 + 2 * c, "Federal", chamber, state,
                         "" if chamber == "Senate" else ("At large" if cd == 0 else str(cd)),
                         number(r.majority), number(r.chair), number(r.subchr), number(r.seniority),
                         None if (r.bioguide_id, c) in VOTE_SHARE_WRONG else number(r.votepct)] + [d[k] for k in DISTRICT_MEASURES])

    sles = pd.read_stata(CEL_STATES, convert_categoricals=False)
    with open(SLES_MATCHES, newline="", encoding="utf-8") as f:
        matches = [m for m in csv.DictReader(f) if m["status"] == "matched"]
    for m in matches:
        ids = [int(i) for i in m["sles_ids"].split(";")]
        mine = sles[sles.sles_id.isin(ids) & sles.state.isin(m["state"].split(";"))
                    & ~sles.term.isin(m.get("exclude_terms", "").split(";"))]  # as in Table 3
        for r in mine.itertuples():
            district = str(r.district).strip()
            rows.append([m["bioguide_id"], people[m["bioguide_id"]], r.term.replace("_", "-"), int(r.term[:4]),
                         "State", "Upper" if r.chamber == "upper" else "Lower", r.state,
                         "" if district in (".", "NA", "nan") else district,
                         number(r.in_majority), number(r.comm_chair), None, number(r.seniority), None]
                        + [None] * len(DISTRICT_MEASURES))
    rows.sort(key=lambda r: (r[0], r[3], r[4], r[5]))
    return rows


# Bill texts removed after validation (garbled scans, wrong documents), with reasons.
EXCLUDED_TEXTS = "replication/data/reference/excluded_bill_texts.csv"


def excluded_texts(table):
    with open(EXCLUDED_TEXTS, newline="", encoding="utf-8") as f:
        return {r["bill_id"] for r in csv.DictReader(f) if r["table"] == str(table)}


STATE_SPONSORED = "state_legislation_sponsored.csv"  # local; see replication/README.md step 3
STATE_TEXT_MANIFEST = "bill_text_manifest.csv"       # local; written by legiscan_fetch_bill_text.py
LEGISCAN_ROLELESS = "legiscan_roleless_first_named.csv"  # local; written by legiscan_roleless_check.py
LEGISCAN_ROLELESS_MANIFEST = "bill_text_manifest_roleless.csv"  # local; same
LEGISCAN_ROLELESS_NAMES = "replication/data/reference/legiscan_roleless_names.csv"
# LegiScan documents that are web error pages: the text comes from the legislature's own page (legiscan_error_pages.py)
LEGISCAN_ERROR_PAGES = "replication/data/reference/legiscan_error_pages.csv"
LEGISCAN_MISSING_TEXTS = "replication/data/reference/legiscan_missing_texts.csv"
LEGISCAN_OFFICIAL_TEXTS = os.path.join("legiscan_billtext_cache", "official")
LEGISCAN_SPONSOR_CHECK = "replication/data/reference/legiscan_sponsor_check.csv"  # legiscan_sponsor_check.py
# LegiScan rows credited to the wrong person (reviewed against the bill's own text; final audit 2026-11-14)
LEGISCAN_MISATTRIBUTED = "replication/data/reference/legiscan_misattributed.csv"
# primary sponsors per LegiScan bill, for first_named where the text prints no sponsor line (legiscan_primary_counts.py)
LEGISCAN_PRIMARY_COUNTS = "replication/data/processed/legiscan_primary_counts.csv"


def congress_on(date_str):
    """U.S. Congress in session on a YYYY-MM-DD date (each starts Jan 3 of an odd year)."""
    y, m, d = (int(x) for x in date_str.split("-"))
    if (m, d) < (1, 3):
        y -= 1
    return (y - 1787) // 2


# LegiScan sessions that record no sponsor roles (so only sole-sponsor bills could be kept) where the
# legislature's own record of the primary sponsor is used instead (Ardis 2026-11-04: complete the dataset).
# Archive rows replace LegiScan's for these sessions: {state: {LegiScan session id, ...}}.
LEGISCAN_SESSIONS_REPLACED = {"CA": {"30", "82"}, "SC": {"43", "106"}, "NC": {"41", "40", "126"},
                              "MD": {"34", "113", "924", "409"}, "MI": {"36"}, "MN": {"70"}, "WA": {"59", "103"},
                              "VA": {"16", "23", "115", "817"}, "PA": {"14", "15"},
                              "OH": {"11", "13", "95", "1015"}, "OR": {"38", "102", "954"}, "KY": {"24", "86", "356"},
                              "NJ": {"31"}, "NY": {"27"}, "MS": {"44", "474", "87", "475"}, "TX": {"108", "133"}, "WI": {"72"}, "FL": {"35", "130", "288", "287"}, "IL": {"21"},
                              "NV": {"64"},  # Nevada 2009 is in the archive scan
                              "NH": {"54"}}  # New Hampshire 2010: LegiScan lists Bradley and Hassan only as "Sponsor"
# Michigan's archive step reads bills only, so LegiScan's sole-sponsor resolutions stay for that session.
LEGISCAN_CHAMBERS = "replication/data/reference/legiscan_session_chambers.csv"  # legiscan_session_chambers.py
LEGISCAN_TYPES_KEPT = {"MI": re.compile(r"(HR|SR|HCR|SCR|HJR|SJR)")}


def state_bill_rows():
    """Sponsor rows for state bills (decided 2026-10-09, widened 2026-10-13): 'Primary Sponsor'
    everywhere, 'Sponsor' in states whose LegiScan data never uses 'Primary Sponsor' (CT, MS, SD),
    and, in sessions that record no sponsor roles, bills whose sole listed sponsor is the person.
    CT, MS and SD 'Sponsor' rows are then checked against the legislature's own record of the first
    sponsor (legiscan_sponsor_check.py, decided 2026-10-28): rows where the person is not the first
    sponsor (co-sponsors, joint authors) are dropped."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "state"))
    from legiscan_fetch_bill_text import sponsor_rows_in_scope
    rows, _ = sponsor_rows_in_scope(STATE_SPONSORED)
    with open(LEGISCAN_SPONSOR_CHECK, newline="", encoding="utf-8") as f:
        not_first = {(c["StateAbbr"], c["BioguideId"], c["SessionId"], c["BillNumber"])
                     for c in csv.DictReader(f) if c["Verdict"] == "NotFirst"}
    with open(LEGISCAN_MISATTRIBUTED, newline="", encoding="utf-8") as f:
        not_first |= {(c["StateAbbr"], c["BioguideId"], c["SessionId"], c["BillNumber"]) for c in csv.DictReader(f)}
    # Role-less sessions: bills with several listed sponsors where the bill's own text names the person first
    # (legiscan_roleless_check.py; who is who reviewed in legiscan_roleless_names.csv).
    if os.path.exists(LEGISCAN_ROLELESS):
        with open(LEGISCAN_ROLELESS_NAMES, newline="", encoding="utf-8") as f:
            ok = {(x["StateAbbr"], x["BioguideId"], x["FirstNamed"]) for x in csv.DictReader(f)}
        with open(LEGISCAN_ROLELESS, newline="", encoding="utf-8") as f:
            first = {(x["StateAbbr"], x["BioguideId"], x["SessionId"], x["BillNumber"]) for x in csv.DictReader(f)
                     if (x["StateAbbr"], x["BioguideId"], x["FirstNamed"]) in ok}
        with open(STATE_SPONSORED, newline="", encoding="utf-8") as f:
            rows = rows + [r for r in csv.DictReader(f)
                           if (r["StateAbbr"], r["BioguideId"], r["SessionId"], r["BillNumber"]) in first]
    # Bills that began in the other chamber (a senator who carries a House bill through the Senate, a New
    # Jersey Senate companion's sponsors on the Assembly bill) are dropped, as in the state-archive sources
    # (decided 2026-11-10): the person's chamber per session is in legiscan_session_chambers.csv.
    with open(LEGISCAN_CHAMBERS, newline="", encoding="utf-8") as f:
        chamber = {(c["state"], c["session_id"], c["bioguide_id"]): c["chamber"] for c in csv.DictReader(f)}
    side = {"H": "lower", "A": "lower", "S": "upper"}
    if any(chamber.get((r["StateAbbr"], r["SessionId"], r["BioguideId"])) == "REVIEW" for r in rows):
        sys.exit("legiscan_session_chambers.csv has REVIEW rows: decide them in legiscan_chamber_overrides.csv")
    rows = [r for r in rows if chamber.get((r["StateAbbr"], r["SessionId"], r["BioguideId"]), "any") == "any"
            or side.get(r.get("Body", "")) in (None, chamber[(r["StateAbbr"], r["SessionId"], r["BioguideId"])])]
    return [r for r in rows if (r["StateAbbr"], r["BioguideId"], r["SessionId"], r["BillNumber"]) not in not_first
            and (r["SessionId"] not in LEGISCAN_SESSIONS_REPLACED.get(r["StateAbbr"], ())
                 or (r["StateAbbr"] in LEGISCAN_TYPES_KEPT and LEGISCAN_TYPES_KEPT[r["StateAbbr"]].match(r["BillNumber"])))]


def state_bill_dates(r):
    """(year, congress) from the introduced-text date, else the status date, else the session's
    first year. A date counts only if it is plausible for the bill's session: from two years
    before the session starts (bills prefiled for a two-year legislature and listed again in its
    second session) to one year after it ends. LegiScan records some impossible dates, e.g.
    0000-00-00, or 1969 for 2,396 New York bills from 2013-2014."""
    years = [int(y) for y in re.findall(r"(?:19|20)\d\d", r["SessionTitle"])]
    lo, hi = min(years), max(years)
    for d in (r["IntroducedDocDate"], r["StatusDate"]):
        if re.fullmatch(r"(19|20)\d\d-\d\d-\d\d", d or "") and lo - 2 <= int(d[:4]) <= hi + 1:
            return int(d[:4]), congress_on(d)
    return lo, (lo - 1787) // 2


def build_table4():
    """One row per state bill sponsored by a population member that has text (the version as
    introduced). From LegiScan (bill_id = state-LegiScan session id-bill number) and, for
    California before LegiScan's coverage, from the Legislature's own archives (see
    california_rows)."""
    for path in (STATE_SPONSORED, STATE_TEXT_MANIFEST):
        if not os.path.exists(path):
            raise Pending(f"{path} missing; run the LegiScan steps in replication/README.md")
    text_path = {}
    for manifest in (STATE_TEXT_MANIFEST, LEGISCAN_ROLELESS_MANIFEST):
        if not os.path.exists(manifest):
            continue
        with open(manifest, newline="", encoding="utf-8") as f:
            for m in csv.DictReader(f):
                if int(m["TextLength"] or 0) > 0 and m["TextPath"]:
                    text_path[m["DocId"]] = m["TextPath"]
    people = {p["BioguideId"]: (p["Name"], p["State"]) for p in load_person_level()}
    skip = excluded_texts(4)
    with open(LEGISCAN_ERROR_PAGES, newline="", encoding="utf-8") as f:
        official = {r["bill_id"]: os.path.join(LEGISCAN_OFFICIAL_TEXTS, r["bill_id"] + ".txt") for r in csv.DictReader(f)}
    with open(LEGISCAN_MISSING_TEXTS, newline="", encoding="utf-8") as f:
        no_document = {r["bill_id"]: r["version"] for r in csv.DictReader(f)}
    official.update({b: os.path.join(LEGISCAN_OFFICIAL_TEXTS, b + ".txt") for b in no_document})
    missing = [p for p in official.values() if not os.path.exists(p)]
    if missing:
        raise Pending(f"{len(missing)} replacement texts missing ({missing[0]}); run legiscan_error_pages.py and legiscan_missing_texts.py")
    with open(LEGISCAN_PRIMARY_COUNTS, newline="", encoding="utf-8") as f:
        primaries = {(c["StateAbbr"], c["SessionId"], c["BillNumber"]): int(c["Primaries"]) for c in csv.DictReader(f)}
    out = []
    for r in state_bill_rows():
        if f"{r['StateAbbr']}-{r['SessionId']}-{r['BillNumber']}" in skip:
            continue
        path = official.get(f"{r['StateAbbr']}-{r['SessionId']}-{r['BillNumber']}") or text_path.get(r["IntroducedDocId"])
        if r["BioguideId"] not in people or not path or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as tf:
            text = tf.read()
        year, congress = state_bill_dates(r)
        if r["SponsorType"] == "Primary Sponsor":
            basis = "lead" if primaries.get((r["StateAbbr"], r["SessionId"], r["BillNumber"])) == 1 else "multi"
        else:  # 'Sponsor' rows kept only as sole sponsor, or after a first-sponsor check (CT, MS, SD, role-less sessions)
            basis = "lead"
        out.append([r["BioguideId"], people[r["BioguideId"]][0],
                    f"{r['StateAbbr']}-{r['SessionId']}-{r['BillNumber']}", " ".join(r["Title"].split()),
                    r["SessionTitle"], str(congress), year, r["StateAbbr"], "LegiScan",
                    no_document.get(f"{r['StateAbbr']}-{r['SessionId']}-{r['BillNumber']}") or r["IntroducedDocType"] or "Introduced",
                    text, basis])
    out.extend(archive_rows(people, skip))
    out = clean_pages(out)
    out = drop_carried_over(out)
    out = add_first_named(out)
    coms = state_committees()
    out = [r[:11] + [coms.get(r[2], "")] + [r[11]] for r in out]
    print(f"  committees: {sum(1 for r in out if r[11]):,} of {len(out):,} rows")
    out.sort(key=lambda x: (x[0], x[6], x[2]))
    return out


LEGISCAN_COMMITTEES = "legiscan_bill_committees.csv"   # local; legiscan_committees.py
ARCHIVE_COMMITTEES = "archive_bill_committees.csv"     # local; archive_committees.py
FEDERAL_COMMITTEES = "federal_bill_committees.csv"     # local; fetch_committees.py


def state_committees():
    """Table 4 bill_id -> 'House: Judiciary; Senate: Finance' (committee referrals in order; Ardis 2026-11-18):
    LegiScan's referral data for LegiScan rows, the legislatures' own records for archive rows where saved."""
    out = collections.defaultdict(list)
    if os.path.exists(LEGISCAN_COMMITTEES):
        with open(LEGISCAN_COMMITTEES, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out[f"{r['State']}-{r['SessionId']}-{r['BillNumber']}"].append((int(r["Order"]), r["Chamber"], r["Committee"]))
    if os.path.exists(ARCHIVE_COMMITTEES):
        with open(ARCHIVE_COMMITTEES, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out[r["BillId"]].append((int(r["Order"]), r["Chamber"], r["Committee"]))
    fmt = lambda ch, c: f"{ch}: {c}" if ch else c
    return {k: "; ".join(fmt(ch, c) for _, ch, c in sorted(v)) for k, v in out.items()}


def federal_committees():
    """Table 7 bill_id -> 'House: Judiciary; Senate: Finance' (committees the measure was referred to or acted on, in
    order of their first recorded action; Bill Status bulk data from the 108th Congress, Congress.gov before)."""
    out = collections.defaultdict(list)
    if os.path.exists(FEDERAL_COMMITTEES):
        with open(FEDERAL_COMMITTEES, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                dates = re.findall(r"\d{4}-\d{2}-\d{2}", r["Activities"])
                name = re.sub(r"\s+Committee$", "", r["Committee"].strip())
                out[f"{r['Congress']}-{r['Type'].upper()}-{r['Number']}"].append((min(dates) if dates else "9999", r["Chamber"], name))
    return {k: "; ".join(f"{ch}: {n}" if ch else n for _, ch, n in sorted(v)) for k, v in out.items()}


def clean_pages(rows):
    """Website navigation printed after the bill text (West Virginia, Minnesota, Florida 1995-1997, Idaho) and the ends
    of HTML comments ('-->') left in Minnesota titles and South Dakota texts are removed (page_furniture.py, 2026-12-19)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "state"))
    from page_furniture import cut_footer
    cut, titles = collections.Counter(), 0
    for r in rows:
        text = cut_footer(r[7], r[10])
        if text != r[10]:
            cut[r[7]] += 1
            r[10] = text
        if r[3].startswith("-->"):
            titles += 1
            r[3] = r[3][3:].strip()
    print(f"  website footers removed: {dict(cut)}; titles cleaned: {titles}")
    return rows


def add_first_named(rows):
    """Table 4's first_named column (Ardis, 2026-11-14): Yes when the bill's printed sponsor line names the
    person first, No when it names another member or a committee first, and where the text prints no sponsor
    line, Yes if the source records the person as the bill's only lead sponsor, else Unknown
    (replication/scripts/state/first_named.py; one regular expression per state)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "state"))
    import first_named
    out = []
    for r in rows:
        num = r[2].split("-", 2)[2] if r[2].count("-") >= 2 else r[2]
        out.append(r[:10] + [first_named.value(r[7], num, r[10], r[1], r[11]), r[10]])
    print("  first_named: " + ", ".join(f"{k} {sum(1 for r in out if r[10] == k)}" for k in ("Yes", "No", "Unknown")))
    return out


def drop_carried_over(rows):
    """A bill carried over into the next session of the same legislature (Virginia's continued bills,
    the second year of Hawaii's, Oklahoma's, New Hampshire's and West Virginia's two-year legislatures)
    keeps its number and its text, and LegiScan and some archives list it again under the later session.
    Keep only the earliest copy: same person, state, bill type letter and number, and the same text
    (letters and digits only). Bills reintroduced under a new number are kept. Final audit 2026-11-14."""
    import hashlib

    def key(r):
        num = r[2].split("-", 2)[2] if r[2].count("-") >= 2 else r[2]
        m = re.match(r"([A-Z]+)0*(\d+)", num)
        norm = re.sub(r"[^a-z0-9]+", "", r[10].lower())
        return (r[0], r[7], (m.group(1)[0], int(m.group(2))) if m else num, hashlib.md5(norm.encode()).hexdigest())

    groups = collections.defaultdict(list)
    for i, r in enumerate(rows):
        groups[key(r)].append(i)
    drop = set()
    for idx in groups.values():
        if len(idx) < 2:
            continue
        idx.sort(key=lambda i: (rows[i][6], rows[i][2]))
        y0 = int(rows[idx[0]][6]) if str(rows[idx[0]][6]).isdigit() else None
        for i in idx[1:]:
            y = int(rows[i][6]) if str(rows[i][6]).isdigit() else None
            if y0 is not None and y is not None and y - y0 <= 2:  # the next session, not a later legislature
                drop.add(i)
    print(f"  carried-over copies dropped: {len(drop)}")
    return [r for i, r in enumerate(rows) if i not in drop]


# State bills from before LegiScan's coverage, from the legislatures' own archives (state-text
# pilots, decided by Ardis 2026-10-17/18). California: 1989-1992 and 1999-2008 from the
# Legislature's database downloads, 1993-1998 from its older website. Florida: 1998-2009 from
# flsenate.gov, which hosts both chambers' bills. Virginia: 1994-2009 from the legacy Legislative
# Information System (members' chief-patron lists). Ohio: 1997-2008 from the Ohio Legislature's
# public legislation data service (primary sponsors). Illinois: 1997-2008 from the General Assembly's
# legacy Legisnet archive and file repository (chief sponsors who introduced the bill). Michigan:
# 1989-2008 from legislature.mi.gov (primary sponsors named first in the introduced text). West
# Virginia: 1993-2009 from the Legislature's bill status archive (lead sponsors). Maryland: 1996-2008
# from the General Assembly's archived session pages (first-named sponsors). Pennsylvania: 1969-2008
# from palegis.us (prime sponsors; the lowest printer's number is the bill as introduced). Washington:
# 1991-2008 from the Legislature's Bills by sponsor report and document archive (primary sponsors).
# North Carolina: 1989-2008 from ncleg.gov (first-named primary sponsor in the introduced text).
# Wisconsin: 1995-2010 from docs.legis.wisconsin.gov (first-named author in the introduced text).
# New Jersey: 2000-2009 from njleg.state.nj.us (first prime sponsor, checked against the introduced
# text); 1996-1999 from the Legislature's published bill-tracking databases (FIRSTPRIME) and bill texts.
# Minnesota: 1995-2008 from the Revisor's bill status (chief authors; texts print no authors).
# Texas: 1993-2009 from the Legislature's FTP site (first author in the author reports, checked against the
# introduced text's "By:" line).
# Louisiana: 1997-2009 from legis.la.gov (primary author, checked against the original version's "BY ..." line).
# South Carolina: 1985-2008 from scstatehouse.gov (primary sponsors; earliest version online, checked against
# its "Introduced by" line where printed; 1985-1990 ratified acts only).
# Missouri: 1996-2009 Senate bills from senate.mo.gov (sponsor in the Senate's bill lists, checked against the
# introduced text's "INTRODUCED BY SENATOR" line where printed). House archive pages are closed to crawlers.
# Hawaii: 1999-2008 from data.capitol.hawaii.gov (first-named introducer in the Legislature's measures-introduced
# lists; Hawaii's introduced texts print no introducer names).
# Kentucky: 1998-2009 from the Legislative Record (apps.legislature.ky.gov/record; first-named sponsor on the
# record's bill page; texts print no sponsor).
# Arkansas: 1991-2000 from arkleg.state.ar.us (primary sponsor on the member's page, checked against the bill's
# "By:" line).
# Iowa: 1995-2002 and 2009-2010 from legis.iowa.gov (bills by sponsor; the Bill Book's jacket PDF up to the first
# amendment, checked against its "BY ..." line).
# Alaska: 1999-2008 from akleg.gov BASIS (first-named prime sponsor; introduced version A as plain text).
# New Mexico: 1997-2000 from nmlegis.gov (Bill Finder by Sponsor; introduced text's "INTRODUCED BY" line).
# Nevada: 1997 session from the Legislature's archive (primary sponsor in the 1997 tracking lists, checked against
# the introduced text's heading; robots.txt closes the other pre-2011 sessions' bill information).
# Oregon: 2007-2009 from the Legislature's OData service and OLIS (first chief sponsor, checked against the
# introduced text's "Sponsored by" line).
# Nevada 1999-2009: every introduced text in the archive read by number (the bill lists are under closed paths),
# kept when the heading's first sponsor is the person. Mississippi: 1999-2009 from the Bill Status System
# (measures by author, checked against the introduced text's "By:" line).
# Wyoming 2003-2007 (Barrasso) and Nebraska 1999-2010: introduced texts read by number, kept when the first sponsor
# ("Sponsored by:" / "Introduced by Smith, 48") is the person.
# South Dakota 1997-2008: the Legislature's API (prime sponsor of a measure from the person's own chamber, checked
# against the introduced text's "Introduced by:" line). North Dakota 1997-2010 (Berg): first-named introducer in the
# House journals' first readings, checked against the introduced text's "Introduced by" line. Rhode Island
# 1997-2002 (Cicilline): texts in the General Assembly's bill text archive whose "Introduced By:" names him first.
ARCHIVE_SOURCES = [
    ("ca_state_legislation_sponsored.csv", "CA", "California Legislature"),          # local; ca_pubinfo_bills.py
    ("ca_leginfo_state_legislation_sponsored.csv", "CA", "California Legislature"),  # local; ca_leginfo_archive.py
    ("fl_state_legislation_sponsored.csv", "FL", "Florida Legislature"),             # local; fl_senate_bills.py
    ("va_state_legislation_sponsored.csv", "VA", "Virginia General Assembly"),       # local; va_lis_bills.py
    ("oh_state_legislation_sponsored.csv", "OH", "Ohio General Assembly"),           # local; oh_solar_bills.py
    ("il_state_legislation_sponsored.csv", "IL", "Illinois General Assembly"),       # local; il_ilga_bills.py
    ("mi_state_legislation_sponsored.csv", "MI", "Michigan Legislature"),            # local; mi_legislature_bills.py
    ("wv_state_legislation_sponsored.csv", "WV", "West Virginia Legislature"),       # local; wv_legislature_bills.py
    ("md_state_legislation_sponsored.csv", "MD", "Maryland General Assembly"),       # local; md_mga_bills.py
    ("pa_state_legislation_sponsored.csv", "PA", "Pennsylvania General Assembly"),   # local; pa_palegis_bills.py
    ("wa_state_legislation_sponsored.csv", "WA", "Washington Legislature"),          # local; wa_leg_bills.py
    ("nc_state_legislation_sponsored.csv", "NC", "North Carolina General Assembly"), # local; nc_ncleg_bills.py
    ("wi_state_legislation_sponsored.csv", "WI", "Wisconsin Legislature"),           # local; wi_legis_bills.py
    ("nj_state_legislation_sponsored.csv", "NJ", "New Jersey Legislature"),          # local; nj_njleg_bills.py
    ("mn_state_legislation_sponsored.csv", "MN", "Minnesota Legislature"),           # local; mn_revisor_bills.py
    ("tx_state_legislation_sponsored.csv", "TX", "Texas Legislature"),               # local; tx_ftp_bills.py
    ("la_state_legislation_sponsored.csv", "LA", "Louisiana Legislature"),           # local; la_legis_bills.py
    ("sc_state_legislation_sponsored.csv", "SC", "South Carolina Legislature"),      # local; sc_statehouse_bills.py
    ("mo_senate_state_legislation_sponsored.csv", "MO", "Missouri Senate"),           # local; mo_senate_bills.py
    ("hi_state_legislation_sponsored.csv", "HI", "Hawaii State Legislature"),        # local; hi_capitol_bills.py
    ("ky_state_legislation_sponsored.csv", "KY", "Kentucky General Assembly"),       # local; ky_record_bills.py
    ("ar_state_legislation_sponsored.csv", "AR", "Arkansas General Assembly"),       # local; ar_arkleg_bills.py
    ("ia_state_legislation_sponsored.csv", "IA", "Iowa General Assembly"),           # local; ia_legis_bills.py
    ("ak_state_legislation_sponsored.csv", "AK", "Alaska Legislature"),              # local; ak_akleg_bills.py
    ("nm_state_legislation_sponsored.csv", "NM", "New Mexico Legislature"),          # local; nm_nmlegis_bills.py
    ("nv_state_legislation_sponsored.csv", "NV", "Nevada Legislature"),              # local; nv_leg_bills.py
    ("or_state_legislation_sponsored.csv", "OR", "Oregon Legislature"),              # local; or_olis_bills.py
    ("nv_scan_state_legislation_sponsored.csv", "NV", "Nevada Legislature"),         # local; nv_leg_bills.py --scan
    ("ms_state_legislation_sponsored.csv", "MS", "Mississippi Legislature"),         # local; ms_billstatus_bills.py
    ("wy_state_legislation_sponsored.csv", "WY", "Wyoming Legislature"),             # local; wy_wyoleg_bills.py
    ("ne_state_legislation_sponsored.csv", "NE", "Nebraska Legislature"),            # local; ne_nebraskalegislature_bills.py
    ("sd_state_legislation_sponsored.csv", "SD", "South Dakota Legislature"),        # local; sd_legis_bills.py
    ("nd_state_legislation_sponsored.csv", "ND", "North Dakota Legislative Assembly"),  # local; nd_legis_bills.py
    ("ri_state_legislation_sponsored.csv", "RI", "Rhode Island General Assembly"),   # local; ri_rilegislature_bills.py
    ("ga_state_legislation_sponsored.csv", "GA", "Georgia General Assembly (Internet Archive)"),  # local; ga_wayback_bills.py
    ("ct_state_legislation_sponsored.csv", "CT", "Connecticut General Assembly"),    # local; ct_cga_bills.py
    ("ny_state_legislation_sponsored.csv", "NY", "New York State Assembly"),         # local; ny_assembly_bills.py
    ("nh_state_legislation_sponsored.csv", "NH", "New Hampshire General Court (Internet Archive)"),  # local; nh_gencourt_bills.py
    ("nh_live_state_legislation_sponsored.csv", "NH", "New Hampshire General Court"),  # local; nh_gencourt_bills.py --live (2009 Senate files the archive lacks)
    ("id_state_legislation_sponsored.csv", "ID", "Idaho Legislature"),               # local; id_legislature_bills.py
    ("ma_state_legislation_sponsored.csv", "MA", "Massachusetts General Court (Internet Archive)"),  # local; ma_wayback_bills.py
    ("tn_state_legislation_sponsored.csv", "TN", "Tennessee General Assembly (Internet Archive)"),  # local; tn_wayback_bills.py
    ("or_wayback_state_legislation_sponsored.csv", "OR", "Oregon Legislature (Internet Archive)"),  # local; or_wayback_bills.py
    ("az_state_legislation_sponsored.csv", "AZ", "Arizona Legislature (Internet Archive)"),  # local; az_wayback_bills.py
    ("co_state_legislation_sponsored.csv", "CO", "Colorado General Assembly (Internet Archive)"),  # local; co_wayback_bills.py
    ("fl_wayback_state_legislation_sponsored.csv", "FL", "Florida Legislature (Internet Archive)"),  # local; fl_wayback_bills.py (1995-1997)
    ("mo_house_state_legislation_sponsored.csv", "MO", "Missouri House of Representatives"),  # local; mo_house_bills.py (1996-1999)
    ("mo_house_archive_state_legislation_sponsored.csv", "MO", "Missouri House of Representatives"),  # local; mo_house_bills.py --archive-* (2000-2009)
    ("ok_wayback_state_legislation_sponsored.csv", "OK", "Oklahoma Legislature (Internet Archive)"),  # local; ok_wayback_bills.py (1999-2004 House)
    ("nj_legdb_state_legislation_sponsored.csv", "NJ", "New Jersey Legislature"),  # local; nj_legdb_bills.py (1996-1999; replaces the nj_wayback_bills.py sample)
    ("ct_ps_state_legislation_sponsored.csv", "CT", "Connecticut General Assembly"),  # local; ct_ps_bills.py (1993-2000)
    ("co_sessionlaws_state_legislation_sponsored.csv", "CO", "Colorado General Assembly (Internet Archive)"),  # local; co_sessionlaws_bills.py (1993-2006 enacted)
]


def archive_rows(people, skip):
    """Table 4 rows for bills from state legislatures' own archives. bill_id =
    <state>-<session>-<type><number>: CA-<session start year>-AB2027 (X<n> marks extraordinary
    sessions), FL-<session code>-HB1705 (e.g. FL-2003A-HB23 for a special session),
    VA-<LIS session code>-HB120 (e.g. VA-941-HB120, 1994 regular session), OH-GA<General
    Assembly>-HB103 (e.g. OH-GA122-HB103, 1997-1998), IL-GA<General Assembly>-SB84 (e.g.
    IL-GA90-SB84, 1997-1998), MI-<session start year>-HB4001 (e.g. MI-1989-HB4001),
    WV-<year>[<special session>]-HB2234 (e.g. WV-1997-HB2234, WV-19951X-SB3), MD-<year>-SB193 (e.g. MD-1999-SB193),
    PA-<session start year>-HB100 (e.g. PA-1969-HB100), WA-<biennium start year>-HB1441 (e.g.
    WA-1991-HB1441), NC-<session year>-H100 (e.g. NC-1995-H100),
    WI-<session year>-AB80 (e.g. WI-1995-AB80), NJ-<session year>-A42 (e.g. NJ-2000-A42),
    MN-<Legislature>-HF11 (e.g. MN-79-HF11, 1995-1996), TX-<session code>-HB1801 (e.g. TX-73R-HB1801,
    TX-781-HB3 for the 78th Legislature's first called session), LA-<session code>-HB70 (e.g. LA-97RS-HB70,
    LA-051ES-SB1 for the 2005 First Extraordinary Session), SC-<session number>-H3651 (e.g. SC-111-H3651,
    1995-1996; resolutions SC-110-SCR106, joint resolutions SC-111-SJR1040), MO-<year>-SB282 (Missouri
    Senate, e.g. MO-1999-SB282), HI-<year>-HB228 (e.g. HI-1999-HB228, HI-2003-SCR4),
    KY-<session code>-SB97 (e.g. KY-03RS-SB97, KY-09SS-HR14), AR-<session code>-SB12 (e.g. AR-1995R-SB12,
    AR-1991S1-SB42), IA-GA<General Assembly>-SF123 (e.g. IA-GA76-SF123, 1995-1996),
    AK-<Legislature>-HB77 (e.g. AK-21-HB77, 1999-2000), NM-<session code>-HB322 (e.g. NM-1997R-HB322,
    NM-2000S2-HB10), NV-69-SB209 (Nevada's 69th Session, 1997), OR-<session key>-HB2871 (e.g.
    OR-2007R1-HB2871), NV-70-SB10 (Nevada's 70th Session, 1999), MS-<session code>-SB2004 (e.g. MS-2005-SB2004,
    MS-20051E-SB2003 for the 2005 First Extraordinary Session), WY-<year>-SF0001 (e.g. WY-2005-SF0001),
    NE-<Legislature>-LB100 (e.g. NE-99-LB100, 2005-2006), SD-<year>-SB111 (e.g. SD-1997-SB111, SD-1997s-SB1
    for a special session), ND-<Legislative Assembly>-HB1263 (e.g. ND-55-HB1263, 1997), RI-<year>-H5205
    (e.g. RI-1997-H5205), GA-<session start year>-HB159 (e.g. GA-1995-HB159, 1995-1996),
    CT-<year>-SB00199 (e.g. CT-2003-SB00199), NY-<term start year>-A00614 (e.g. NY-1999-A00614,
    NY-2003-S06717 for a Senate bill), NH-<session year>-HB1346 (e.g. NH-1994-HB1346),
    ID-<session>-H526 (e.g. ID-2000-H526, ID-2000E-H1 for an extraordinary session), MA-<General Court>-S513
    (e.g. MA-182-S513, 2001-2002), TN-<General Assembly>-SB360 (e.g. TN-100-SB360, 1997-1998; 7000s =
    extraordinary-session bills, as the General Assembly numbered their files); Oregon archive bills use the
    same form as OLIS ones (e.g. OR-1999R1-HB2013); AZ-<Legislature><session>-HB2059 (e.g. AZ-471R-HB2059, the
    47th Legislature's first regular session, 2005; AZ-452S-SB1001 for its second special session), CO-<year>A-HB1011 (e.g.
    CO-2007A-HB1011, the 2007 regular session), FL-<year>-<HB|SB><n> for Florida 1995-1997 (e.g. FL-1995-HB13), MO-<year>-HB<n> for the Missouri House 1996-1999 and
    MO-<year><R|S1|S2>-HB<n> for 2000-2009 (e.g. MO-2003R-HB71, MO-2003S1-HB1; 2000-2003 texts are Internet Archive copies, text_source "Missouri House of Representatives (Internet Archive)", set per row by the file's TextSource column). OK-<year>-HB<n> for the Oklahoma House 1999-2004 (e.g. OK-2001-HB1004). New Jersey 1996-1999 bills use the 2000-on form (NJ-1998-A1128); Connecticut 1993-2000 bills the 2001-on form (CT-1995-HB05005). California
    1989-1992 rows are enacted bills only, in their chaptered version (text_version = Chaptered),
    with the year chaptered as year; South Carolina 1985-1990 rows are likewise enacted bills only
    (ratified acts, text_version = Enrolled), with the year ratified; Colorado 1993-2006 rows (CO-<year>A-HB<n>,
    from the Session Laws) are enacted bills only too (text_version = Chaptered). Without an introduced date, year = the session's first year."""
    out = []
    for path, state, source in ARCHIVE_SOURCES:
        if not os.path.exists(path):
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["BillId"] in skip or r["BioguideId"] not in people or not r["TextPath"] \
                        or not os.path.exists(r["TextPath"]) or r.get("IntroducedByMatch") == "No":
                    continue
                with open(r["TextPath"], encoding="utf-8", errors="replace") as tf:
                    text = tf.read()
                lo = int(re.search(r"(?:19|20)\d\d", r["Session"]).group(0))  # first year named in the session
                d = r["IntroducedDate"]
                if re.fullmatch(r"(19|20)\d\d-\d\d-\d\d", d or "") and lo - 2 <= int(d[:4]) <= lo + 2:
                    year, congress = int(d[:4]), congress_on(d)
                else:
                    year, congress = lo, (lo - 1787) // 2
                # what the source records about the person's place among the bill's sponsors (for first_named)
                if "PrimarySponsors" in r:  # Ohio: every primary sponsor; the check only found the name among them
                    basis = "lead" if r["PrimarySponsors"] == "1" else "multi"
                elif r.get("IntroducedByMatch") == "AuthorsChanged" or "IntroducedByMatch" not in r:
                    basis = "multi"  # Minnesota author changes; California pubinfo (several primary authors possible)
                else:
                    basis = "checked"
                out.append([r["BioguideId"], people[r["BioguideId"]][0], r["BillId"], " ".join(r["Title"].split()),
                            r["Session"], str(congress), year, state, r.get("TextSource") or source,
                            r.get("TextVersion") or "Introduced", text, basis])
    return out


FEDERAL_TEXT_MANIFEST = "federal_bill_text_manifest.csv"  # local; written by fetch_federal_bill_text.py


def build_table5():
    """One row per sponsored bill or resolution that has digital text (the Introduced
    version, or the earliest version Congress.gov has). Same bills as Table 7; Congress.gov
    has almost no digital text before the 101st Congress (1989), so for 1969-1988 the enacted
    measures (laws and concurrent resolutions) have the text printed in the Statutes at Large
    (GovInfo; fetch_statutes_text.py; text_source = "Statutes at Large", decided 2026-11-15 to
    complete coverage). chamber = chamber of origin."""
    for path in (FEDERAL_STATUS, FEDERAL_TEXT_MANIFEST):
        if not os.path.exists(path):
            raise Pending(f"{path} missing; run the federal steps in replication/README.md")
    text_path = {}
    with open(FEDERAL_TEXT_MANIFEST, newline="", encoding="utf-8") as f:
        for m in csv.DictReader(f):
            if int(m["TextLength"] or 0) > 0 and m["TextPath"]:
                text_path[(m["Congress"], m["BillType"].lower(), m["BillNumber"])] = m["TextPath"]
    statute_path = {}
    if os.path.exists(FEDERAL_STATUTES_MANIFEST):
        with open(FEDERAL_STATUTES_MANIFEST, newline="", encoding="utf-8") as f:
            for m in csv.DictReader(f):
                if int(m["TextLength"] or 0) > 0 and m["TextPath"]:
                    statute_path.setdefault((m["Congress"], m["BillType"].lower(), m["BillNumber"]), m["TextPath"])
    people = {p["BioguideId"]: p["Name"] for p in load_person_level()}
    skip = excluded_texts(5)
    rows = []
    for r in federal_items():
        if r["BioguideId"] not in people:
            continue
        if f"{r['Congress']}-{r['Type'].upper()}-{r['Number']}" in skip:
            continue
        key = (r["Congress"], r["Type"].lower(), r["Number"])
        path, source = text_path.get(key), "Congress.gov"
        if not path or not os.path.exists(path):
            path, source = statute_path.get(key), "Statutes at Large"
        if not path or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as tf:
            text = tf.read()
        rows.append([r["BioguideId"], people[r["BioguideId"]],
                     f"{r['Congress']}-{r['Type'].upper()}-{r['Number']}", " ".join(r["Title"].split()),
                     str(r["Congress"]), int(r["Year"]) if r["Year"] else None,
                     "House" if r["Type"].upper().startswith("H") else "Senate", source, text])
    rows.sort(key=lambda r: (r[0], int(r[4]), r[2]))
    return rows


STATE_PASSED = ("legiscan_bill_passed.csv", "archive_bill_passed.csv")   # legiscan_passed.py, archive_passed.py
# Topic labels: ModernBERT-base fine-tuned on the whole text of every federal bill from the 101st Congress (run
# modernbert_full_s1, replication/scripts/topics/finetune_topics_long.py), applied to every state bill (decisions log 70, 73, 74;
# Ardis 2026-12-21 chose it over the 512-token RoBERTa run size_all_s1, which labeled Table 6 until then)
STATE_TOPICS = os.path.join("topic_runs_out", "modernbert_full_s1", "state_predictions.csv.gz")
# bill / constitutional_amendment / joint, concurrent, simple resolution / memorial (Ardis 2026-12-07: keep every measure,
# add a type column); replication/scripts/state/measure_type.py
STATE_MEASURE_TYPES = os.path.join("replication", "data", "processed", "state_measure_types.csv")


def state_passed():
    """{Table 4 bill_id: 'Yes' | 'No' | 'Unknown'} (decisions log 56): became law, or adopted by every chamber needed for
    measures that do not go to the governor; Unknown where no saved or downloadable record gives the outcome."""
    out = {}
    for f in STATE_PASSED:
        if not os.path.exists(f):
            raise Pending(f"{f} missing; run legiscan_passed.py and archive_passed.py (replication/README.md step 3)")
        with open(f, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                out[r["BillId"]] = r["Passed"]
    return out


def build_table6():
    import gzip
    if not os.path.exists(STATE_TOPICS):
        raise Pending(f"{STATE_TOPICS} missing: topic labels come from the fine-tuning runs (replication/README.md step 3b)")
    passed = state_passed()
    if not os.path.exists(STATE_MEASURE_TYPES):
        raise Pending(f"{STATE_MEASURE_TYPES} missing; run replication/scripts/state/measure_type.py")
    with open(STATE_MEASURE_TYPES, newline="", encoding="utf-8") as fh:
        mtype = {r["bill_id"]: r["measure_type"] for r in csv.DictReader(fh)}
    with gzip.open(STATE_TOPICS, "rt", newline="", encoding="utf-8") as fh:
        # topic, the model's probability for it, and its second most likely area (Ardis 2026-12-21: publish both)
        topic = {r["bill_id"]: (r["pred"], float(r["prob"]), r["pred2"]) for r in csv.DictReader(fh)}
    t4 = os.path.join(DATASETS_DIR, "csv", TABLES[4][0] + ".csv")
    if not os.path.exists(t4):
        raise Pending("Table 4 not built yet")
    csv.field_size_limit(sys.maxsize)
    rows, missing = [], collections.Counter()
    with open(t4, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            b = r["bill_id"]
            missing["passed"] += b not in passed
            missing["topic"] += b not in topic
            missing["measure_type"] += b not in mtype
            rows.append([r["bioguide_id"], r["name"], b, r["bill_name"], mtype.get(b, ""), r["state_session"],
                         int(r["congress"]) if r["congress"] else None,      # numeric, as in Table 4's .dta
                         int(r["year"]) if r["year"] else None, *topic.get(b, ("", None, "")),
                         passed.get(b, "Unknown")])
    print(f"  passed: {collections.Counter(r[11] for r in rows)}; rows without a passage record {missing['passed']:,}, "
          f"without a topic {missing['topic']:,}")
    if missing["measure_type"]:
        raise Pending(f"{missing['measure_type']:,} Table 4 rows have no measure type: rerun measure_type.py")
    if missing["topic"]:
        raise Pending(f"{missing['topic']:,} Table 4 rows have no predicted topic in {STATE_TOPICS}: rerun the predictions")
    return rows


FEDERAL_STATUS = "sponsored_legislation_full_status.csv"  # local; see replication/README.md step 2
# 1969-1972 (91st-92nd Congresses), before Congress.gov's sponsored-legislation lists: Congressional Bills
# Project (Adler and Wilkerson), cbp_bills_1969_1972.py (decided 2026-11-15 to complete coverage)
FEDERAL_CBP = "cbp_sponsored_legislation_1969_1972.csv"
FEDERAL_STATUTES_MANIFEST = "federal_statutes_manifest.csv"  # local; fetch_statutes_text.py (enacted texts, 1969-1988)


def federal_items():
    """Every sponsored bill or resolution (no amendments), as dicts with BioguideId, Congress, Type, Number,
    Title, Year, Topic, Passed, Source: Congress.gov from the 93rd Congress, the Congressional Bills Project
    for the 91st-92nd."""
    out = []
    enacted = enacted_measures()
    printed_1989 = statutes_printed_1989()
    res_votes, conflicts = resolution_votes(), []
    with open(FEDERAL_STATUS, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["ItemCategory"] != "Bill/Resolution":
                continue
            passed = federal_passed(r["Type"], r["BillStatus"], r["LatestActionText"])
            key = (r["Congress"], r["Type"].upper(), r["Number"])
            # Statutes metadata from 1989 on is trusted only for a measure that got past committee (GPO's metadata
            # mislabels a few: its 104th H. Con. Res. 19 is an enrollment correction, while the real H. Con. Res. 19
            # died in subcommittee)
            if key in enacted or (key in printed_1989 and r["BillStatus"] not in ("Introduced", "Referred to Committee")):
                passed = "Yes"
            # resolutions: the recorded votes in the full action history decide (fetch_resolution_actions.py)
            if key in res_votes:
                if res_votes[key] != "Yes" and passed == "Yes" and key in (enacted | printed_1989):
                    conflicts.append("-".join(key))
                passed = "Yes" if (res_votes[key] == "Yes" or key in enacted
                                   or (res_votes[key] == "BothVoted" and key in printed_1989)) else "No"
            out.append({"BioguideId": r["BioguideId"], "Congress": r["Congress"], "Type": r["Type"],
                        "Number": r["Number"], "Title": r["Title"],
                        "Year": r["IntroducedDate"][:4] if r["IntroducedDate"] else "",
                        "Topic": r["PolicyArea"], "Passed": passed, "Source": "Congress.gov"})
    if os.path.exists(FEDERAL_CBP):
        with open(FEDERAL_CBP, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out.append({"BioguideId": r["BioguideId"], "Congress": r["Congress"], "Type": r["Type"],
                            "Number": r["Number"], "Title": r["Title"], "Year": r["Year"], "Topic": "",
                            "Passed": "Yes" if r["BecameLaw"] == "Yes" or (r["Congress"], r["Type"].upper(), r["Number"]) in enacted
                            else "No", "Source": "Congressional Bills Project"})
    if conflicts:
        print(f"  resolutions printed in the Statutes but with no recorded adoption on Congress.gov: {len(conflicts)} "
              f"(kept Yes if the Statutes text was read and checked, else No): {', '.join(conflicts[:10])}")
    return out


FEDERAL_LAWS = "federal_laws.csv"  # local; fetch_laws.py (Congress.gov law lists, 93rd Congress on)


def enacted_measures():
    """(congress, TYPE, number) of every measure known to be enacted or adopted apart from its latest action:
    Congress.gov's law lists (bills and joint resolutions that became law), and measures printed in the Statutes
    at Large (laws and concurrent resolutions, 1969-1988), counting only texts found and checked by
    fetch_statutes_text.py. Congress.gov's latest recorded action for older measures is sometimes a procedural
    step after enactment, so the latest action alone misses some (decided 2026-11-15)."""
    out = set()
    if os.path.exists(FEDERAL_LAWS):
        with open(FEDERAL_LAWS, newline="", encoding="utf-8") as f:
            out |= {(r["Congress"], r["BillType"].upper(), r["BillNumber"]) for r in csv.DictReader(f)}
    if os.path.exists(FEDERAL_STATUTES_MANIFEST):
        with open(FEDERAL_STATUTES_MANIFEST, newline="", encoding="utf-8") as f:
            out |= {(r["Congress"], r["BillType"].upper(), r["BillNumber"]) for r in csv.DictReader(f)
                    if r["TextPath"] and int(r["TextLength"] or 0) > 0}
    return out


FEDERAL_RESOLUTION_ACTIONS = "federal_resolution_actions.csv"  # local; fetch_resolution_actions.py


def resolution_votes():
    """(congress, TYPE, number) -> 'Yes' / 'No' for simple and concurrent resolutions whose full action history was
    read: adopted per the Library of Congress action codes (agreed to in the resolution's chamber; for concurrent
    resolutions, in both, with any second-chamber amendment resolved). Decided 2026-11-15: the latest recorded action
    alone (the old rule) marked thousands of adopted resolutions as not passed."""
    out = {}
    if os.path.exists(FEDERAL_RESOLUTION_ACTIONS):
        with open(FEDERAL_RESOLUTION_ACTIONS, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["Adopted"] in ("Yes", "No"):
                    # both chambers voted but the history lacks the step resolving a second-chamber amendment:
                    # 'No' here, unless the Statutes print the resolution (handled in federal_items)
                    both = r["AgreedHouse"] == "True" and r["AgreedSenate"] == "True"
                    out[(r["Congress"], r["Type"].upper(), r["Number"])] = r["Adopted"] if r["Adopted"] == "Yes" or not both \
                        else "BothVoted"
    return out


FEDERAL_STATUTES_ENACTED = "federal_statutes_enacted.csv"  # local; fetch_statutes_enacted.py (Statutes metadata, 1989 on)


def statutes_printed_1989():
    """(congress, TYPE, number) of the measures printed in the Statutes at Large from 1989 on (volumes 103-138), per
    GPO's metadata: laws and adopted concurrent resolutions. A measure counts only if its Congress is the volume's
    (volume 103 = 101st Congress, 1st session); GPO's metadata names H.R. 2913 of the 110th Congress for a 2009 law."""
    out = set()
    if os.path.exists(FEDERAL_STATUTES_ENACTED):
        with open(FEDERAL_STATUTES_ENACTED, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["Congress"].isdigit() and int(r["Congress"]) == 101 + (int(r["Volume"]) - 103) // 2:
                    out.add((r["Congress"], r["BillType"].upper(), r["BillNumber"]))
    return out


LAW_STATUSES = {"Became Law", "Became Law (Veto Overridden)"}


def federal_passed(bill_type, status, latest_action):
    """'Yes' if the measure became law or, for resolutions that never go to the President,
    was adopted (decided 2026-10-07). Simple resolutions need one chamber; concurrent
    resolutions need both, so an 'agreed to' must be the second chamber's vote."""
    t = bill_type.upper()
    if t in ("HR", "S", "HJRES", "SJRES"):
        return "Yes" if status in LAW_STATUSES else "No"
    if t in ("HRES", "SRES"):
        return "Yes" if status == "Agreed To (Resolution)" else "No"
    if t in ("HCONRES", "SCONRES"):
        origin, other = ("House", "Senate") if t == "HCONRES" else ("Senate", "House")
        adopted = (status == "Agreed To (Resolution)" and re.search(
            rf"agreed to in (the )?{other}|{other} agreed to|message on {other} action", latest_action, re.I)) or \
            re.match(rf"\s*(measure )?passed {other}\b(?!,? amended)", latest_action, re.I)   # older wording of the second vote
        return "Yes" if adopted else "No"
    return "No"


def build_table7():
    """One row per sponsored bill or resolution (amendments excluded: Congress.gov gives
    them no title or policy area). topic = Congress.gov policy area (blank if none; always blank
    for 1969-1972, whose bills come from the Congressional Bills Project, source column);
    passed = became law / adopted; year = year introduced; congress = Congress number."""
    if not os.path.exists(FEDERAL_STATUS):
        raise Pending(f"{FEDERAL_STATUS} missing; run the federal steps in replication/README.md")
    people = {p["BioguideId"]: p["Name"] for p in load_person_level()}
    coms = federal_committees()
    rows = []
    for r in federal_items():
        if r["BioguideId"] not in people:
            continue
        bid = f"{r['Congress']}-{r['Type'].upper()}-{r['Number']}"
        rows.append([r["BioguideId"], people[r["BioguideId"]], bid, " ".join(r["Title"].split()),
                     str(r["Congress"]), int(r["Year"]) if r["Year"] else None, r["Topic"], r["Passed"], r["Source"],
                     coms.get(bid, "")])
    print(f"  committees: {sum(1 for r in rows if r[9]):,} of {len(rows):,} rows")
    rows.sort(key=lambda r: (r[0], int(r[4]), r[2]))
    return rows


BUILDERS = {1: build_table1, 2: build_table2, 3: build_table3, 4: build_table4,
            5: build_table5, 6: build_table6, 7: build_table7, 8: build_table8}


# Windows-1252 punctuation that some sources deliver as C1 control characters.
C1_TO_CP1252 = {i: bytes([i]).decode("cp1252", errors="ignore") or " " for i in range(0x80, 0xA0)}
CONTROL_TO_SPACE = {i: " " for i in list(range(0x0B, 0x0D)) + [0x0E, 0x0F] + list(range(0x10, 0x20)) + [0x7F]}
CONTROL_TO_SPACE.update({i: "" for i in (0x00, 0x08)})
CONTROL_TO_SPACE.update({i: " " for i in range(0x01, 0x08)})


def clean_text(text):
    """Remove bytes that are not text: NUL (breaks CSV readers), other control characters (page
    feeds, Alaska's formatting marks), and restore Windows-1252 punctuation read as C1 controls."""
    return text.translate(C1_TO_CP1252).translate(CONTROL_TO_SPACE)


def write(num, rows):
    import pandas as pd
    fname, cols = TABLES[num]
    df = pd.DataFrame(rows, columns=cols)
    if "bill_text" in df.columns:
        df["bill_text"] = df["bill_text"].map(clean_text)
    for fmt in ("csv", "dta"):
        os.makedirs(os.path.join(DATASETS_DIR, fmt), exist_ok=True)
    df.to_csv(os.path.join(DATASETS_DIR, "csv", fname + ".csv"), index=False)
    # Long text (e.g. bill titles) as Stata strL; fixed-width str columns would pad every row
    # to the longest value. Fixed timestamp so rebuilding unchanged data gives identical files.
    long_text = [c for c in df.columns if df[c].dtype == object and df[c].astype(str).str.len().max() > 244]
    df.to_stata(os.path.join(DATASETS_DIR, "dta", fname + ".dta"), write_index=False, version=118,
                convert_strl=long_text, time_stamp=datetime.datetime(2026, 1, 1))
    return len(df)


def main():
    nums = [int(a) for a in sys.argv[1:]] or sorted(TABLES)
    for n in nums:
        fname = TABLES[n][0]
        try:
            rows = BUILDERS[n]()
        except Pending as e:
            print(f"Table {n} ({fname}): PENDING -- {e}")
            continue
        print(f"Table {n} ({fname}): wrote {write(n, rows)} rows")


if __name__ == "__main__":
    main()
