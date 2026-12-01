#!/usr/bin/env python3
"""
Whether each state-archive bill in Table 4 passed (for Table 6's `passed` column), from files the archive scripts
already saved (no new downloads). LegiScan bills are handled by legiscan_passed.py.

Rule, matching Table 7 and legiscan_passed.py: a measure passed if it became law (signed, chaptered, became law without
signature, veto overridden) or, for a measure that never goes to the governor, if every chamber it needs adopted it
(simple resolutions: their chamber; concurrent and joint resolutions, memorials, constitutional amendments: both).

Each source is read by its own function below, which says what it reads. Passed is
  Yes      the saved record shows passage
  No       the saved record is a complete history (or final status) and shows no passage
  Unknown  nothing saved records the outcome (listed in NOT_AVAILABLE; would need new downloads)

Output: archive_bill_passed.csv (BillId = Table 4 bill_id, Passed, Evidence, Source).

USAGE (from the repo root):  python3 replication/scripts/state/archive_passed.py
"""

import collections
import csv
import glob
import os
import re
import sys
import zipfile

csv.field_size_limit(sys.maxsize)
T4 = "datasets/csv/table4_state_bill_text.csv"
OUT = "archive_bill_passed.csv"


def table4():
    """Table 4 archive rows: bill_id -> (state, text_source, text_version)."""
    out = {}
    with open(T4, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["text_source"] != "LegiScan":
                out[r["bill_id"]] = (r["state"], r["text_source"], r["text_version"])
    return out


def plain(path):
    t = open(path, "rb").read().decode("utf-8", "replace")
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t).replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", t)


# ---------------------------------------------------------------------------------------------- California
def california(want):
    """1999-2012: pubinfo BILL_TBL.MEASURE_STATE (Chaptered = law, or a concurrent/joint resolution or constitutional
    amendment filed; a Senate resolution is 'Enrolled' once adopted; any other final state = not passed, e.g. a bill
    left 'Enrolled' was vetoed) and, for Assembly resolutions (HR), whose state never changes, BILL_HISTORY_TBL
    ('Read and adopted.'). 1989-1997 pubinfo holds only chaptered measures; 1993-98 bills not in it are checked against
    the saved leginfo listing (which lists a 'Chaptered' version when there is one)."""
    out = {}
    chaptered_old = set()
    for z in sorted(glob.glob("ca_pubinfo_cache/pubinfo_*.zip")):
        year = os.path.basename(z)[8:12]
        if not year.isdigit():
            continue
        zf = zipfile.ZipFile(z)
        names = {n.upper().split("/")[-1]: n for n in zf.namelist()}
        bills = {}
        for line in zf.open(names["BILL_TBL.DAT"]):
            c = [x.strip("`") for x in line.decode("utf-8", "replace").rstrip("\r\n").split("\t")]
            if len(c) < 6:
                continue
            bid = f"CA-{c[1][:4]}-{c[3]}{c[4]}" + (f"X{c[2]}" if c[2] != "0" else "")
            bills[c[0]] = (bid, c[3], c[5])
        if int(year) <= 1997:                                  # chaptered-only years
            chaptered_old |= {v[0] for v in bills.values() if v[2] == "Chaptered"}
            continue
        adopted = set()
        if "BILL_HISTORY_TBL.DAT" in names:
            for line in zf.open(names["BILL_HISTORY_TBL.DAT"]):
                c = line.decode("utf-8", "replace").split("\t")
                if len(c) > 3 and c[0].strip("`") in bills and bills[c[0].strip("`")][1] == "HR" \
                        and re.search(r"\badopted\b", c[3], re.I) and not re.search(r"committee|amendment", c[3], re.I):
                    adopted.add(c[0].strip("`"))
        for key, (bid, typ, state) in bills.items():
            if bid not in want:
                continue
            if state == "Chaptered":
                out[bid] = ("Yes", "measure state: Chaptered")
            elif typ == "SR" and state == "Enrolled":
                out[bid] = ("Yes", "Senate resolution enrolled (adopted)")
            elif typ == "HR":
                out[bid] = ("Yes", "history: Read and adopted") if key in adopted else ("No", "history: no adoption")
            else:
                out[bid] = ("No", f"final measure state: {state}")
    for bid in want:
        if bid in out or not bid.startswith("CA-"):
            continue
        if bid in chaptered_old:
            out[bid] = ("Yes", "in the chaptered measures table")
            continue
        year = int(bid.split("-")[1])
        if 1993 <= year <= 1998:
            m = re.match(r"([A-Z]+)(\d+)(?:X(\d+))?$", bid.split("-")[2])
            sess = {1993: "93-94", 1995: "95-96", 1997: "97-98"}[year - (year % 2 == 0)]
            path = f"ca_leginfo_cache/{sess}/listing/{m.group(1).lower()}" + \
                (f"x{m.group(3)}" if m.group(3) else "") + f"_{m.group(2)}.html"      # special session: abx1_14.html
            if not os.path.exists(path):
                hits = glob.glob(f"ca_leginfo_cache/{sess}/listing/{m.group(1).lower()}_{m.group(2)}*.html")
                path = hits[0] if len(hits) == 1 else path
            if os.path.exists(path):
                chap = re.search(r"\bChaptered\s*-\s*\d", plain(path))
                out[bid] = ("Yes", "listing: Chaptered version") if chap else ("No", "listing: no chaptered version")
    return out


# ---------------------------------------------------------------------------------------------- Pennsylvania
def lines_of(path):
    t = open(path, "rb").read().decode("utf-8", "replace")
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", "\n", t).replace("&nbsp;", " ").replace("&#160;", " ").replace("&amp;", "&")
    return [re.sub(r"\s+", " ", l).strip() for l in t.split("\n") if l.strip()]


def pennsylvania(want):
    """palegis.us bill pages (pa_palegis_cache/bills/<session>_<bill>.html) carry the full history: a law shows
    'Approved by the Governor' or 'Act No. ...' (or 'became law without the Governor's signature' / veto overridden);
    a resolution shows 'Adopted' / 'Resolution is adopted'; a joint resolution (constitutional amendment, which does not
    go to the Governor) passed once both chambers gave it final passage. Anything else = not passed."""
    out = {}
    for f in os.listdir("pa_palegis_cache/bills"):
        m = re.match(r"(\d{4})_([A-Z]+\d+)\.html$", f)
        if not m or f"PA-{m.group(1)}-{m.group(2)}" not in want:
            continue
        bid = f"PA-{m.group(1)}-{m.group(2)}"
        L = lines_of(os.path.join("pa_palegis_cache/bills", f))
        text = " | ".join(L)
        if any(re.match(r"(Approved by the Governor|Act No\.\s*\d)", l) for l in L) or \
                re.search(r"without (the )?(Governor's )?signature|veto (was )?overridden|over the Governor's veto", text, re.I):
            out[bid] = ("Yes", "history: approved by the Governor / Act No.")
            continue
        if re.match(r"[HS]R\d", m.group(2)):
            adopted = [i for i, l in enumerate(L) if re.match(r"(Resolution is adopted|Adopted)\b", l)]
            concurrent = re.search(r"\bconcurrent resolution\b", text, re.I)
            if adopted and (not concurrent or len(adopted) >= 2):
                out[bid] = ("Yes", "history: resolution adopted")
            else:
                out[bid] = ("No", "history: resolution not adopted" + (" by both chambers" if adopted else ""))
            continue
        if re.search(r"\bA Joint Resolution\b", text):
            fp = [l for l in L if re.match(r"(Third consideration and )?final passage", l, re.I)]
            if len(fp) >= 2:
                out[bid] = ("Yes", "joint resolution: final passage in both chambers")
                continue
        out[bid] = ("No", "history: not approved by the Governor")
    return out


# ---------------------------------------------------------------------------------------------- New Jersey
def new_jersey(want):
    """The Legislature's bill-tracking databases (nj_legdb_cache/<9697|9899|2000..2010>/DBASE.ZIP). MAINBILL.CHAPTERLAW is
    filled for every bill or joint resolution that became law (approved, or enacted after a conditional or line-item
    veto, or without approval); BILLHIST action codes record adoption of resolutions: PA = passed the Assembly, PS =
    passed the Senate, PBH = passed both houses, FSS = filed with the Secretary of State. Simple resolutions (AR, SR)
    need their own house; concurrent resolutions (ACR, SCR, including constitutional amendments) need both."""
    import sys as _sys
    _sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import nj_legdb_bills as L
    out = {}
    for code, year in [("9697", 1996), ("9899", 1998)] + [(str(y), y) for y in range(2000, 2011, 2)]:
        path = os.path.join("nj_legdb_cache", code, "DBASE.ZIP")
        if not os.path.exists(path):
            continue
        z = zipfile.ZipFile(path)
        tab = lambda t: L.dbf_rows(z.read(next(n for n in z.namelist() if n.upper() == f"{t}.DBF")))
        main = {}
        for r in tab("MAINBILL"):
            bid = f"NJ-{year}-{r['BILLTYPE']}{L.num(r['BILLNUMBER'])}"
            if bid in want:
                main[bid] = r
        codes = collections.defaultdict(set)
        for r in tab("BILLHIST"):
            bid = f"NJ-{year}-{r['BILLTYPE']}{L.num(r['BILLNUMBER'])}"
            if bid in main:
                codes[bid] |= set(r["ACTION"].split())
        for bid, r in main.items():
            ty, c = r["BILLTYPE"], codes[bid]
            if (r.get("CHAPTERLAW") or "").strip():
                out[bid] = ("Yes", f"chapter law {(r.get('PAMPHLETLA') or '').split('.')[0]} c.{r['CHAPTERLAW'].split('.')[0]}")
            elif ty == "AR":
                out[bid] = ("Yes", "history: passed Assembly") if c & {"PA", "FSS"} else ("No", "history: not adopted")
            elif ty == "SR":
                out[bid] = ("Yes", "history: passed Senate") if c & {"PS", "FSS"} else ("No", "history: not adopted")
            elif ty in ("ACR", "SCR"):
                both = "PBH" in c or "FSS" in c or {"PA", "PS"} <= c
                out[bid] = ("Yes", "history: passed both houses") if both else ("No", "history: not passed by both houses")
            else:
                out[bid] = ("No", f"no chapter law (governor action: {r.get('GOVERNORAC') or 'none'})")
    return out


# ---------------------------------------------------------------------------------------------- Florida
FL_OTHER_BILL = re.compile(r"(?:Iden\.?/Sim\.?/Compare|Link/Iden/Sim/Compare|companion bill\(s\)|See also|"
                           r"refer to|see\s+(?:CS/)*[HS])[^;]*", re.I)
FL_LAW = re.compile(r"Approved by Governor|Became Law without Governor|Chapter No\.|Location: Became Law|"
                    r"filed with Secretary of State|veto overridden|Became Law", re.I)


def fl_decide(typ, actions):
    """actions: the bill's own history text, with clauses about other (identical or companion) bills removed."""
    a = FL_OTHER_BILL.sub(" ", actions)
    if re.search(r"Veto Message|Vetoed", a, re.I) and not re.search(r"veto overridden", a, re.I):
        return "No", "vetoed"
    if FL_LAW.search(a):
        return "Yes", "became law / filed with Secretary of State"
    if typ in ("HR", "SR") and re.search(r"\bAdopted\b", a):
        return "Yes", "resolution adopted"
    if re.search(r"Laid on Table|Substituted", a, re.I) and FL_OTHER_BILL.search(actions):
        return "No", "laid on table: an identical/companion bill passed instead"
    return "No", "died / not passed"


def florida(want):
    """1998-2012: the Senate site's session bill lists (fl_senate_cache/lists/<session>_<house|senate>_<page>.html) give
    each measure's full 'Last Action'. 1995-1997: Online Sunshine bill pages kept by the Internet Archive
    (fl_wayback_cache/pages/<year>/<H123>.html, earliest capture; passage_cache/FL/<year>_<H123>.html, latest capture
    for bills the earliest left Unknown) give the dated history. Yes = approved by the Governor, became law
    without signature, chapter number, or (resolutions, memorials) 'Signed by Officers and filed with Secretary of
    State'; simple resolutions (HR, SR) also when 'Adopted'. A bill laid on the table because an identical or companion
    bill passed instead did not itself pass. Clauses naming the other bill ('refer to SB 48 (Ch. 99-413)', 'See also
    SR 84 (Adopted)') are removed before matching. A blank archived page = Unknown."""
    out = {}
    for f in sorted(glob.glob("fl_senate_cache/lists/*.html")):
        code = os.path.basename(f).split("_")[0]
        t = open(f, "rb").read().decode("utf-8", "replace")
        for m in re.finditer(r">\s*(?:CS/)*([HS][A-Z]*)\s+(\d+[A-Z]?)\s*</a>(.*?)Last Action:\s*(.*?)(?=</)", t, re.S):
            bid = f"FL-{code}-{m.group(1)}{m.group(2)}"          # special sessions: 'HB 55B' -> FL-2001B-HB55B
            if bid in want and bid not in out:
                a = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(4))).replace("&amp;", "&").replace("&#39;", "'")
                out[bid] = fl_decide(m.group(1), a)
    # earliest captures (fl_wayback_bills.py), then the latest captures (passage_fetch.py) for bills still Unknown
    pages = [(f, f.split("/")[-2], os.path.basename(f)) for f in glob.glob("fl_wayback_cache/pages/*/*.html")]
    pages += [(f, os.path.basename(f)[:4], os.path.basename(f)[5:]) for f in sorted(glob.glob("passage_cache/FL/*.html"))]
    for f, year, name in pages:
        m = re.match(r"([HS])(\d+)\.html$", name)
        bid = f"FL-{year}-{m.group(1)}B{m.group(2)}" if m else ""
        if bid not in want or (bid in out and out[bid][0] != "Unknown") or not os.path.getsize(f):
            continue
        entries = []                                  # dated entries, with their wrapped continuation lines
        for l in lines_of(f):
            if re.match(r"\d\d/\d\d/\d\d\s", l):
                entries.append(l)
            elif entries and not re.match(r"(BILL TEXT|STATUTE CITATIONS|SUBJECT INDEX|Bill Text|Statute Citations)", l):
                entries[-1] += " " + l
            elif entries:
                break
        if not entries:
            out[bid] = ("Unknown", "archived page has no history")
            continue
        typ = "HR" if m.group(1) == "H" and int(m.group(2)) >= 9000 else m.group(1) + "B"   # House resolutions: 9001 on
        res = fl_decide(typ, " ; ".join(entries))
        if res[0] == "No" and res[1] == "died / not passed" and not re.search(
                r"(?i)died|withdrawn|indefinitely postponed|laid on table|carried over", entries[-1]):
            res = ("Unknown", "archived copy taken before the session ended")
        out[bid] = res
    return out


# ---------------------------------------------------------------------------------------------- Texas
def texas(want):
    """FTP author reports (tx_ftp_cache/authors/<session>_<code>.htm) give each measure's last action with the body that
    took it ('Last Action: 06/09/1993 E Effective on 9/1/93'). E (executive) actions mean law ('Effective ...', 'Signed by
    the Governor') or, for concurrent and joint resolutions, 'Signed by the Governor' / 'Filed with the Secretary of
    State', except 'Vetoed by the Governor'. Simple resolutions (HR, SR) end with 'Adopted' or 'Reported enrolled'
    after adoption. Anything else = not passed."""
    out = {}
    for f in glob.glob("tx_ftp_cache/authors/*.htm"):
        code = os.path.basename(f).split("_")[0]
        s = plain(f)
        for m in re.finditer(r"\b([HS][A-Z]*) (\d+) Author:.*?Last Action:\s*(\d\d/\d\d/\d{4})\s+([A-Z])\s+(.*?)\s+Caption:", s):
            bid = f"TX-{code}-{m.group(1)}{m.group(2)}"
            if bid not in want or bid in out:
                continue
            ty, who, act = m.group(1), m.group(4), m.group(5)
            if who == "E":
                out[bid] = ("No", "vetoed by the Governor") if "Vetoed" in act else ("Yes", f"last action: {act[:40]}")
            elif ty in ("HR", "SR") and re.match(r"(Adopted|Reported enrolled)", act):
                out[bid] = ("Yes", "resolution adopted")
            else:
                out[bid] = ("No", f"last action: {act[:40]}")
    return out


# ---------------------------------------------------------------------------------------------- batch: one-page sources
def louisiana(want):
    """BillInfo pages (la_legis_cache/info/<i>.html) give 'Current Status': 'Signed by the Governor - Act 445', 'Became
    Act without signature' = law; 'Sent to the Secretary of State' / 'Enrolled' + adopted = resolution adopted; 'Pending
    ...', 'Withdrawn ...', 'Subject to call ...', 'Vetoed ...' = not passed. Each page's bill and session come from the
    saved search lists (la_legis_cache/lists|search/<session>_*.html), since the page header shows the current session."""
    key = {}
    for f in glob.glob("la_legis_cache/lists/*.html") + glob.glob("la_legis_cache/search/*.html"):
        sess = os.path.basename(f).split("_")[0]
        for i, b in re.findall(r'BillInfo\.aspx\?i=(\d+)"[^>]*>\s*([A-Z]+\d+)\s*<', open(f, errors="replace").read()):
            key.setdefault(i, f"LA-{sess}-{b}")
    out = {}
    for f in glob.glob("la_legis_cache/info/*.html"):
        bid = key.get(os.path.basename(f)[:-5])
        if bid not in want or bid in out:
            continue
        m = re.search(r"Current Status:\s*(.{0,80}?)\s+(?:Text|Digests|Amendments|Authors|Votes)\b", plain(f))
        st = (m.group(1) if m else "").strip()
        if not st:
            out[bid] = ("Unknown", "no current status on the saved page")
        elif re.search(r"Signed by the Governor|Act\s*\d+|without (the Governor's )?signature|Sent to the Secretary of State|"
                       r"veto overridden", st, re.I):
            out[bid] = ("Yes", f"current status: {st[:50]}")
        else:
            out[bid] = ("No", f"current status: {st[:50]}")
    return out


def mississippi(want):
    """Author pages (ms_billstatus_cache/author_pages/<session>_<name>.htm, and from 2008 .xml with <MSRGROUP><MEASURE>
    <ACTION>) list each measure with its last action: 'Approved by Governor' (law), 'Enrolled Bill Signed' (concurrent
    resolution adopted by both houses), 'Adopted' / 'Immediate Release' (simple resolution adopted), 'Veto Overridden';
    'Died ...', 'Vetoed', 'Veto Sustained', 'Failed' = not passed."""
    def decide(ty, st):
        if re.match(r"(Approved by Governor|Enrolled Bill Signed|Veto Overridden|Partially Vetoed)", st):   # line-item veto: rest is law
            return "Yes", st[:50]
        if re.match(r"(Adopted|Immediate Release)", st) and ty in ("HR", "SR"):   # concurrent: 'Enrolled Bill Signed'
            return "Yes", f"resolution: {st[:40]}"
        return "No", st[:50]
    MEAS = re.compile(r"\b(HB|SB|HR|SR|HC|SC|HCR|SCR|HJR|SJR|HCA|SCA)\s?(\d{1,4})\b")
    out = {}
    for f in glob.glob("ms_billstatus_cache/author_pages/*"):
        sess = os.path.basename(f).split("_")[0]
        raw = open(f, "rb").read().decode("latin-1")
        if "<MSRGROUP>" in raw:
            pairs = [(m.group(1), re.search(r"<ACTION>(.*?)</ACTION>", m.group(2), re.S))
                     for m in re.finditer(r"<MEASURE>\s*([A-Z]+\s?\d+)\s*</MEASURE>(.*?)</MSRGROUP>", raw, re.S)]
            items = [(mm.group(1), mm.group(2), a.group(1) if a else "") for mm, a in
                     ((MEAS.match(x), a) for x, a in pairs) if mm]
        else:
            s = plain(f).split(" KEY:")[0]
            ms = list(MEAS.finditer(s))
            items = []
            for k, m in enumerate(ms):
                seg = s[m.end(): ms[k + 1].start() if k + 1 < len(ms) else len(s)]
                acts = list(re.finditer(r"\b\d\d/\d\d\s", seg))
                items.append((m.group(1), m.group(2), seg[acts[-1].start():] if acts else ""))
        for ty, num, act in items:
            bid = f"MS-{sess}-{ty}{int(num):04d}"              # pages print 'SC 508'; Table 4 ids pad: SC0508
            if bid not in want or bid in out:
                continue
            st = re.sub(r"^\s*\d\d/\d\d\s+(?:\([HS]\)\s+)?", "", re.sub(r"\s+", " ", act)).strip()
            if st:
                out[bid] = decide(ty, st)
    return out


def maryland(want):
    """Sponsor pages (md_mga_cache/sponsors/<year>_<key>.htm) give 'Status as of <date>: Became Law - Chapter 621' /
    'Became Law - Joint Resolution 2' / 'Became Law - Overridden Veto' (passed), or 'Vetoed by the Governor ...' / 'Bill is
    in the House - Unfavorable ...' (not passed)."""
    out = {}
    for f in glob.glob("md_mga_cache/sponsors/*.htm"):
        year = os.path.basename(f)[:4]
        for m in re.finditer(r"\b(HB|SB|HJ|SJ)\s*(\d+)\s+Status as of [A-Za-z]+ \d+, \d{4}:\s*(.*?)\s+Sponsored By", plain(f)):
            bid = f"MD-{year}-{m.group(1)}{m.group(2)}"
            if bid in want and bid not in out:
                st = m.group(3)
                out[bid] = ("Yes", st[:50]) if st.startswith("Became Law") else ("No", st[:50])
    return out


def west_virginia(want):
    """Bill history pages (wv_legislature_cache/history/<year>_RS_<num>.html): 'LAST ACTION: H Chapter 99, Acts 1996' =
    law; anything else (committee referral, 'Vetoed by Governor', ...) = not passed. No last action on the page = Unknown."""
    out = {}
    for f in glob.glob("wv_legislature_cache/history/*.html"):
        m0 = re.match(r"(\d{4})_RS_(\d+)\.html$", os.path.basename(f))
        s = plain(f)
        h = re.search(r"\b(House|Senate) Bill (\d+)\b", s)
        if not m0 or not h:
            continue
        bid = f"WV-{m0.group(1)}-{h.group(1)[0]}B{h.group(2)}"
        if bid not in want or bid in out:
            continue
        m = re.search(r"LAST ACTION:\s*(.{0,60}?)\s\d\d/\d\d/\d\d", s)
        if not m:
            out[bid] = ("Unknown", "no last action on the saved page")
        else:
            out[bid] = ("Yes", m.group(1)) if re.search(r"Chapter \d+|Acts \d{4}", m.group(1)) else ("No", m.group(1))
    return out


def alaska(want):
    """BASIS prime-sponsorship tables (ak_akleg_cache/sponsorship/<legislature>_<code>.html): Current Status 'CHAPTER 72
    SLA 01' = law, 'LEGIS RESOLVE 12' = resolution adopted by both houses; a committee ('(H) FIN') or 'FAILED' = not passed."""
    out = {}
    for f in glob.glob("ak_akleg_cache/sponsorship/*.html"):
        leg = os.path.basename(f).split("_")[0]
        for m in re.finditer(r"\b([HS][A-Z]*) (\d+) (.*?)(?:REPRESENTATIVES?|SENATORS?) [A-Z ,.'-]+? "
                             r"((?:\([HS]\) \w+)|[A-Z][A-Z ]*?\d+(?: [A-Z]+ \d+)?|[A-Z][A-Z ]+) (\d\d/\d\d/\d{4})", plain(f)):
            bid = f"AK-{leg}-{m.group(1)}{m.group(2)}"
            if bid in want and bid not in out:
                st = m.group(4)
                out[bid] = ("Yes", st) if re.match(r"(CHAPTER|LEGIS RESOLVE|PERMANENTLY FILED)", st) else ("No", st)
    return out


def south_dakota(want):
    """Action logs from the Legislature's API (passage_cache/SD/<year>_<bill>.json, passage_fetch.py). Bills and joint
    resolutions: 'Signed by (the) Governor' = law. Concurrent resolutions: the House's 'Concur In resolution' (passed) after
    the Senate adopted it ('Adopt Resolution', or a log that starts in the House). Commemorations (SC) are not voted on,
    only filed: Unknown."""
    import json
    out = {}
    for f in glob.glob("passage_cache/SD/*.json"):
        yr, num = os.path.basename(f)[:-5].split("_", 1)
        bid = f"SD-{yr}-{num}"
        if bid not in want:
            continue
        acts = sorted(json.load(open(f)), key=lambda a: a["ActionDate"])
        body = lambda a: (a.get("ActionCommittee") or {}).get("Body")
        text = lambda a: (a.get("StatusText") or a.get("Description") or "").strip()
        ty = re.match(r"[A-Z]+", num).group(0)
        if ty == "SC":
            out[bid] = ("Unknown", "commemoration: filed, not voted on")
        elif any(re.match(r"(?i)signed by (the )?governor", text(a)) for a in acts):
            out[bid] = ("Yes", "signed by the Governor")
        elif ty in ("SCR", "HCR"):
            own, other = ty[0], "H" if ty[0] == "S" else "S"
            adopted = any(body(a) == own and re.match(r"(?i)adopt resolution", text(a)) and a["Result"] == "P" for a in acts) \
                or (acts and body(acts[0]) == other)
            concur = any(body(a) == other and re.match(r"(?i)concur", text(a)) and a["Result"] == "P" for a in acts)
            out[bid] = ("Yes", "adopted by both houses") if adopted and concur else ("No", "not adopted by both houses")
        elif any(a["Result"] == "F" or re.search(r"(?i)deferred to (the )?\d+|tabled|killed|failed|vetoed", text(a))
                 for a in acts):
            out[bid] = ("No", f"last action: {text(acts[-1])[:40]}")
        else:                                         # no final action logged (1997 special session SB 1): incomplete log
            out[bid] = ("Unknown", "action log ends without a final action")
    return out


def missouri(want):
    """Missouri bill pages with a 'Last Action' line: House 1996-1999 end-of-session pages saved by mo_house_bills.py
    (mo_house_cache/raw/bills<yy>_bills<yy>_<bill>.htm, last updated Aug-Nov of the session year), and pages from
    passage_fetch.py: Senate passage_cache/MO/senate/<session>_<bill>.html, House 2000-2009 passage_cache/MO/house/ (the
    House archive's BillActions.aspx: every dated activity; enacted bills end 'Delivered to Secretary of State (G)').
    Law: approved/signed by the Governor, became law without signature, veto overridden. Joint resolutions (constitutional
    amendments, to the ballot) and concurrent resolutions: truly agreed to and finally passed. Simple resolutions: adopted."""
    pages = {}
    for f in glob.glob("mo_house_cache/raw/bills9*_bills9*_*.htm"):
        yy, num = re.search(r"bills(\d\d)_bills\d\d_(\w+)\.htm", f).groups()
        pages[f"MO-19{yy}-{num}"] = f
    for f in glob.glob("passage_cache/MO/*/*.html"):
        sess, num = os.path.basename(f)[:-5].split("_", 1)
        pages[f"MO-{sess}-{num}"] = f
    out = {}
    for bid, f in pages.items():
        if bid not in want:
            continue
        if not os.path.getsize(f):
            out[bid] = ("Unknown", "site has no page for this bill")
            continue
        s = plain(f)
        if "Last Action" not in s and "Actions" not in s:
            out[bid] = ("Unknown", "no actions on the page")
            continue
        ty = re.match(r"[A-Z]+", bid.split("-")[2]).group(0)
        law = re.search(r"(?i)approved by (the )?governor|signed by (the )?governor|became law without|veto overridden|"
                        r"overrode (the )?veto", s) and not re.search(r"(?i)veto override failed", s)
        tafp = re.search(r"(?i)truly agreed to and finally passed|truly agreed", s)
        delivered = re.search(r"(?i)Last Action:\s*\S+\s*-\s*Delivered to Secretary of State", s)
        if delivered and ty in ("HB", "SB"):
            law = True                                  # the step after the Governor signs (vetoed bills stay with the House)
        if delivered and ty in ("HJR", "SJR", "HCR", "SCR"):
            tafp = True                                 # sent on (to the ballot) once truly agreed to and finally passed
        if law:
            out[bid] = ("Yes", "approved by the Governor / law")
        elif ty in ("HJR", "SJR", "HCR", "SCR") and tafp:
            out[bid] = ("Yes", "truly agreed to and finally passed")
        elif ty in ("HR", "SR") and re.search(r"(?i)\badopted\b(?! (?:as amended )?by committee)", s):
            out[bid] = ("Yes", "resolution adopted")
        else:
            m = re.search(r"Last Action:\s*(.{0,60})", s)
            if not m:                                   # House BillActions pages: a dated list of activities, no label
                acts = re.findall(r"\b\d{1,2}/\d\d/\d{4}\s+(?:[HS] \d+(?: - \d+)?\s+)?(.{0,60}?)(?=\s+\d{1,2}/\d\d/\d{4}\s|"
                                  r"\s+The activity can be|$)", s)
                m = re.match(r"(.*)", acts[-1]) if acts else None
            why = f"last action: {m.group(1).strip()}" if m else "not enacted"
            if m and re.search(r"(?i)bill combined", m.group(1)):
                why = "combined into another bill (counted as not passed, like a companion bill)"
            out[bid] = ("No", why)
    return out


def arkansas(want):
    """Each session's Acts with their bill numbers (passage_cache/AR/<1995R>_<start>.html, the Acts 'search by range' list,
    passage_fetch.py). A bill (HB, SB) with an Act = law; without one = not passed, if the session's list was read to its
    end (a page listing no Acts, or one repeating the first page: past the last Act the site starts the list over).
    Resolutions are not Acts: they stay Unknown."""
    acts, complete, first = collections.defaultdict(set), set(), {}
    for f in sorted(glob.glob("passage_cache/AR/*.html")):
        sess = os.path.basename(f).split("_")[0]
        if sess in complete:
            continue
        raw = open(f, errors="replace").read()
        found = re.findall(r'aria-label="Bill Number ([A-Z]+\d+)"', raw)
        if not found or (sess in first and found == first[sess]):
            complete.add(sess)
            continue
        first.setdefault(sess, found)
        acts[sess] |= set(found)
    out = {}
    for bid in want:
        sess, num = bid.split("-")[1], bid.split("-")[2]
        if not re.match(r"(HB|SB)\d", num):
            continue
        if num in acts[sess]:
            out[bid] = ("Yes", "in the session's Acts")
        elif sess in complete:
            out[bid] = ("No", "no Act")
    return out


def nebraska(want):
    """Slip laws, one per enacted bill (passage_cache/NE/slip/<legislature>_<LB123>.pdf, passage_fetch.py; an empty file =
    the site has none = not enacted). Checked against the bill histories of the 100th-101st Legislatures (2007-2010,
    passage_cache/NE/<leg>_<bill>.html): slip law <=> 'Approved by Governor' for all 135 bills."""
    import pdfplumber
    out = {}
    for f in glob.glob("passage_cache/NE/slip/*.pdf"):
        leg, num = os.path.basename(f)[:-4].split("_", 1)
        bid = f"NE-{leg}-{num}"
        if bid not in want:
            continue
        if not os.path.getsize(f):
            out[bid] = ("No", "no slip law")
            continue
        with pdfplumber.open(f) as pdf:
            t = (pdf.pages[0].extract_text() or "") if pdf.pages else ""
        ok = re.search(r"(?i)approved by the governor|without (the )?(governor's )?signature|notwithstanding|override", t)
        out[bid] = ("Yes", "slip law") if ok else ("Unknown", "slip law without an approval line")
    return out


def north_dakota(want):
    """Bill versions pages (nd_legis_cache/versions/<assembly>/bi<n>.html) carry the measure's status label: '55th Legislative
    Assembly (1997-99) HB 1259 Passed Measure' (all with an ENROLLMENT version) or 'Failed Measure'."""
    years = {os.path.basename(d).split("-")[0]: os.path.basename(d) for d in glob.glob("nd_legis_cache/versions/*")}
    out = {}
    for bid in want:
        a, num = bid.split("-")[1], bid.split("-")[2]
        n = re.search(r"\d+", num).group(0)
        f = f"nd_legis_cache/versions/{years.get(a, '')}/bi{n}.html"
        if not os.path.exists(f):
            continue
        m = re.search(r"\(\d{4}-\d\d\) [A-Z]+ \d+ (\w+) Measure Icon", plain(f))
        if m:
            out[bid] = ("Yes" if m.group(1) == "Passed" else "No", f"status label: {m.group(1)}")
    return out


def idaho(want):
    """Year-end mini-data status lists (id_legislature_cache/lists/<year>.html): '(+) indicates ADOPTED or LAW';
    'LAW+' / 'ADOPTED+' = passed, anything else = not passed."""
    out = {}
    for f in glob.glob("id_legislature_cache/lists/*.html"):
        year = os.path.basename(f)[:4]
        s = plain(f)
        for m in re.finditer(r"\b([HS](?:JR|CR|JM|R|M)?)0*(\d+)a*\b [^.]{2,60}?\.{3,}\s*(.{1,40}?)(?=\s+[HS](?:JR|CR|JM|R|M)?\d{3,4}a*\b|$)", s):
            bid = f"ID-{year}-{m.group(1)}{m.group(2)}"
            if bid in want and bid not in out:
                st = m.group(3).strip()
                out[bid] = ("Yes", st) if re.search(r"\b(LAW|ADOPTED)\b", st) else ("No", st)
    return out


def kentucky(want):
    """Legislative Record pages (ky_record_cache/items/<session>_<bill>.html) carry each measure's history: 'signed by
    Governor', 'became law without Governor's signature', 'filed ... Secretary of State', 'Acts ch.' = passed; simple
    resolutions (HR, SR) also when 'adopted'. Otherwise not passed."""
    out = {}
    for f in glob.glob("ky_record_cache/items/*.html"):
        m0 = re.match(r"(\d\d[a-z]{2})_([A-Z]+\d+)\.html$", os.path.basename(f))
        bid = f"KY-{m0.group(1).upper()}-{m0.group(2)}" if m0 else ""
        if bid not in want:
            continue
        s = plain(f)
        if re.search(r"signed by (the )?Governor|became law without|Secretary of State|Acts,? ch\.|veto overridden", s, re.I) \
                and not re.search(r"vetoed(?!.*overrid)", s, re.I):
            out[bid] = ("Yes", "history: signed / filed")
        elif re.match(r"[HS]R\d", m0.group(2)) and re.search(r"\badopted\b", s, re.I):
            out[bid] = ("Yes", "resolution adopted")
        else:
            out[bid] = ("No", "history: not signed or adopted")
    return out


def new_mexico(want):
    """Legislation pages (nm_nmlegis_cache/bills/<session>_<bill>.html): a chapter number ('Ch. 59', 'SGND BY GOV ... Ch.')
    = law; memorials and resolutions passed by their house(s) ('PASSED/H') count as adopted. Otherwise not passed."""
    out = {}
    for f in glob.glob("nm_nmlegis_cache/bills/*.html"):
        m0 = re.match(r"(\w+?)_([A-Z]+\d+)\.html$", os.path.basename(f))
        bid = f"NM-{m0.group(1)}-{m0.group(2)}" if m0 else ""
        if bid not in want:
            continue
        s = plain(f)
        if re.search(r"\bCh\.\s?\d+|SGND BY GOV", s):
            out[bid] = ("Yes", "chaptered / signed by the Governor")
        elif re.match(r"[HS](M|R)\d", m0.group(2)) and "PASSED/" in s:
            out[bid] = ("Yes", "memorial/resolution passed")
        else:
            out[bid] = ("No", "no chapter")
    return out


def ohio(want):
    """SOLAR version lists (oh_solar_cache/versions/general_assembly_<ga>_<bill>.json): a governor's signing date or
    effective date on any version = law; a simple resolution with an 'As Adopted' version, or a concurrent/joint
    resolution with an 'As Enrolled' version, was adopted. No saved version list = Unknown."""
    import json
    out = {}
    for f in glob.glob("oh_solar_cache/versions/general_assembly_*.json"):
        m0 = re.match(r"general_assembly_(\d+)_([a-z]+)(\d+)\.json$", os.path.basename(f))
        if not m0:
            continue
        bid = f"OH-GA{m0.group(1)}-{m0.group(2).upper()}{m0.group(3)}"
        if bid not in want:
            continue
        try:
            v = json.load(open(f))
        except Exception:
            continue
        names = {x.get("version") or "" for x in v}
        if any(x.get("governor_signed_date") or x.get("effective_date") for x in v):
            out[bid] = ("Yes", "signed by the Governor")
        elif m0.group(2) in ("hr", "sr") and "As Adopted" in names:
            out[bid] = ("Yes", "resolution adopted")
        elif m0.group(2) in ("hcr", "scr", "hjr", "sjr") and "As Enrolled" in names:
            out[bid] = ("Yes", "resolution adopted by both houses")
        else:
            out[bid] = ("No", "last version: " + sorted(names)[-1] if names else "no versions")
    return out


def connecticut(want):
    """2001-2009: the Connecticut General Assembly's bill_info.csv (ct_cga_cache/ftp/<year>bill_info.csv) gives the public
    or special act number (pasa_num) of every bill that became law. 1993-2000 bills: no saved status (Unknown)."""
    out = {}
    for f in glob.glob("ct_cga_cache/ftp/*bill_info.csv"):
        year = os.path.basename(f)[:4]
        for r in csv.DictReader(open(f, newline="", encoding="utf-8", errors="replace")):
            m = re.match(r"([A-Z]+)0*(\d+)$", (r.get("bill_num") or "").strip())
            if not m:
                continue
            for bid in (f"CT-{year}-{m.group(1)}{int(m.group(2)):05d}", f"CT-{year}-{m.group(1)}{m.group(2)}"):
                if bid in want and bid not in out:
                    pa = (r.get("pasa_num") or "").strip()
                    out[bid] = ("Yes", f"{(r.get('pasa_type') or '').strip()} act {pa}") if pa not in ("", "0", "NULL") else ("No", "no act number")
    return out


def illinois(want):
    """Bill-status pages (il_ilga_cache/status/<GA>_<bill>.html for the 90th-92nd General Assemblies, .xml for the
    93rd-96th) carry the full action history. Law: 'Public Act ...', 'Governor Approved', 'Becomes Law' / veto override.
    Simple resolutions (HR, SR): adopted by their chamber ('Resolution Adopted', 'H ADOPTED'); joint resolutions (HJR,
    SJR, and constitutional amendments HJRCA, SJRCA, which do not go to the Governor): adopted by both ('Adopted Both
    Houses', or adoption recorded in each chamber). Committee recommendations ('Be Adopted') and amendment adoptions do not
    count. Otherwise not passed."""
    out = {}
    for f in glob.glob("il_ilga_cache/status/*.*"):
        m0 = re.match(r"(\d+)_([A-Z]+\d+)\.(html|xml)$", os.path.basename(f))
        bid = f"IL-GA{m0.group(1)}-{m0.group(2)}" if m0 else ""
        if bid not in want:
            continue
        s = plain(f)
        ty = re.sub(r"\d", "", m0.group(2))
        if re.search(r"PUBLIC ACT\s*\.|Public Act\s*\.|GOVERNOR APPROVED|Governor Approved|BECOMES LAW|Becomes Law|"
                     r"VETO OVERRIDE|Veto Override|Override Total Veto", s):
            out[bid] = ("Yes", "history: Public Act / Governor approved")
            continue
        adopted = set()
        for m in re.finditer(r"\b(House|Senate|H|S)\s+(?:RESOLUTION |Resolution )?(ADOPTED|Adopted)\b(?!\s+(?:by|BY)\s+(?:Committee|COMMITTEE))", s):
            prev = s[max(0, m.start() - 25): m.start()]
            if not re.search(r"(?i)amendment|be\s*$", prev):
                adopted.add(m.group(1)[0])
        if ty in ("HR", "SR"):
            out[bid] = ("Yes", "resolution adopted") if adopted else ("No", "history: not adopted")
        elif ty in ("HJR", "SJR", "HJRCA", "SJRCA"):
            both = re.search(r"Adopted Both Houses|ADOPTED BOTH HOUSES", s) or adopted >= {"H", "S"}
            out[bid] = ("Yes", "joint resolution adopted by both houses") if both else ("No", "history: not adopted by both houses")
        else:
            out[bid] = ("No", "history: no Public Act")
    return out


def minnesota(want):
    """Revisor bill-status pages (mn_revisor_cache/status/<legislature>_<bill>.html; bills only) carry the full actions:
    'Governor's action Approval', 'Governor approval', 'Secretary of State Ch. 131' / 'Chapter number' = law; a veto
    ('Governor's action Veto') or no Governor's action = not passed."""
    out = {}
    for f in glob.glob("mn_revisor_cache/status/*.html"):
        m0 = re.match(r"(\d+)_([A-Z]+\d+)\.html$", os.path.basename(f))
        bid = f"MN-{m0.group(1)}-{m0.group(2)}" if m0 else ""
        if bid not in want:
            continue
        s = plain(f)
        if re.search(r"Governor's action\s+Approval|Governor approval|Secretary of State,?\s+(Ch\.|Chapter|Filed)|Chapter number\s+\d|"
                     r"veto overridden|without (the )?Governor's signature", s, re.I):
            out[bid] = ("Yes", "Governor approval / chapter")
        else:
            out[bid] = ("No", "no Governor's approval")
    return out


def washington(want):
    """Bills-by-sponsor reports (wa_leg_cache/reports/<biennium>_<house|senate>_<id>.html) give each measure's current
    status: 'C 123 L 93' (chapter law, also after a partial veto) = law; resolutions 'Adopted'; joint memorials,
    resolutions and concurrent resolutions passed by both houses are 'Filed Sec/State'. 'Gov vetoed' or a committee =
    not passed."""
    out = {}
    for f in glob.glob("wa_leg_cache/reports/*.html"):
        bien = os.path.basename(f)[:4]
        s = open(f, "rb").read().decode("utf-8", "replace")
        for m in re.finditer(r'data-leg-type="(\w+)"[^>]*data-bill-number="(\d+)".*?</tr>', s, re.S):
            bid = f"WA-{bien}-{m.group(1)}{m.group(2)}"
            if bid not in want or bid in out:
                continue
            cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", m.group(0), re.S)]
            st = cells[5] if len(cells) > 5 else ""
            if re.match(r"C \d+ L \d+", st):
                out[bid] = ("Yes", f"chapter law {st}")
            elif m.group(1) in ("HR", "SR") and "Adopted" in st:
                out[bid] = ("Yes", "resolution adopted")
            elif re.search(r"Filed Sec|Sec(retary)? of St", st):
                out[bid] = ("Yes", "filed with the Secretary of State")
            else:
                out[bid] = ("No", f"status: {st[:30]}")
    return out


def south_carolina(want):
    """Bill pages (sc_statehouse_cache/bills/<session>_<number>.htm) carry 'Type of Legislation', 'Date Bill Passed both
    Bodies' and the full history. Bills and joint resolutions (which go to the Governor): 'Signed by Governor', 'Became law
    without signature', 'Act No. ...' or a veto override = law; 'Vetoed' otherwise = not passed. Concurrent resolutions:
    a 'Date Bill Passed both Bodies'. Simple resolutions: 'adopted'. The 1985-1990 rows are enacted acts (pages exist only
    for ratified acts), so passed."""
    out = {}
    by_num = collections.defaultdict(list)                  # (session, number) -> ids: 'SC-109-SCR1241', 'SC-109-H3316'
    for bid in want:
        sess, rest = bid.split("-")[1], bid.split("-")[2]
        by_num[(sess, re.sub(r"^[A-Z]+", "", rest))].append(bid)
    for f in glob.glob("sc_statehouse_cache/bills/*.htm"):
        m0 = re.match(r"(\d+)_(\d+)\.htm$", os.path.basename(f))
        if not m0:
            continue
        cands = by_num.get((m0.group(1), m0.group(2)), [])
        if not cands:
            continue
        s = plain(f)
        hist = s[s.find("History"):] if "History" in s else s
        both_date = re.search(r"Passed both Bodies:\s*(\d|[A-Z][a-z]{2} \d)", s)
        for b in cands:
            ty = re.match(r"[A-Z]+", b.split("-")[2]).group(0)           # type from the id: H, S, HR, SR, HCR, SCR, HJR, SJR
            if ty in ("HCR", "SCR"):
                res = ("Yes", "passed both bodies") if both_date else ("No", "not passed by both bodies")
            elif ty in ("HR", "SR"):
                res = ("Yes", "resolution adopted") if re.search(r"\badopted\b", hist, re.I) or both_date else ("No", "not adopted")
            elif re.search(r"(?i)signed by governor|became law without|\bAct No\.?\s*\d|veto.{0,20}overridden", s) \
                    or re.search(r"Governor's Action:\s*[A-Za-z]+ \d+, \d{4},\s*Signed", s):
                res = ("Yes", "signed / Act number")
            elif re.search(r"(?i)vetoed", s):
                res = ("No", "vetoed")
            else:
                res = ("No", "not enacted")
            out[b] = res
    for b in want:
        if b not in out and int(b.split("-")[1]) <= 108:
            out[b] = ("Yes", "ratified act (1985-1990 pages exist only for enacted acts)")
    return out


def georgia(want):
    """1995-2000 bill pages kept by the Internet Archive (ga_wayback_cache/pages/<session>/leg_fulltext_<bill>.htm) show a
    'Status Summary' with the last action ('LA: 05/01/00 Signed by Governor'). An archived copy may predate the end of the
    session, so only final outcomes are read: 'Signed by Governor' / an Act number = law, 'Passed/Adopted' on a simple
    resolution = adopted, a veto = not passed; any other last action = Unknown. 2001-2008 pages hold only the text."""
    out = {}
    for f in glob.glob("ga_wayback_cache/pages/*/leg_fulltext_*.htm"):
        sess = f.split("/")[-2][:4]
        m0 = re.match(r"leg_fulltext_([a-z]+)(\d+)\.htm$", os.path.basename(f))
        bid = f"GA-{sess}-{m0.group(1).upper()}{m0.group(2)}" if m0 else ""
        if bid not in want:
            continue
        m = re.search(r"\bLA:\s*(?:\d\d/\d\d/\d\d)?\s*(.{0,40}?)\s+(?:First Reader|Summary|Page Numbers)", plain(f))
        la = (m.group(1) if m else "").strip()
        if re.search(r"Signed by Governor|Act \d+|Effective", la):
            out[bid] = ("Yes", f"last action: {la}")
        elif m0.group(1) in ("hr", "sr") and "Passed/Adopted" in la:
            out[bid] = ("Yes", "resolution adopted")
        elif re.search(r"(?i)veto", la):
            out[bid] = ("No", f"last action: {la}")
        else:
            out[bid] = ("Unknown", f"archived copy's last action is not final: {la[:30]}")
    return out


def oregon(want):
    """1997-2005: the session-end Measure Histories (or_wayback_cache/histories/<yy>reg_<hsemh|senmh>*.html|txt, archived
    years after each session, so complete): 'Governor signed. Chapter 73, (2005 Laws)', 'Chapter ...', 'Filed with
    Secretary of State' (resolutions, memorials) or 'became law without Governor's signature' = passed; simple
    resolutions (HR, SR) 'Adopted'; 'Governor vetoed' without override or no final action = not passed. 2007-2009: the
    Legislature's OData Measures table (or_olis_cache/odata/Measures_<session>_*.json): a ChapterNumber, or CurrentLocation
    'Chapter Number Assigned' / 'Filed with Secretary of State' / '... Chapter Number Assignment' = passed."""
    import json
    out = {}
    for f in glob.glob("or_wayback_cache/histories/*"):
        yy = os.path.basename(f)[:2]
        sess = ("19" if yy > "50" else "20") + yy + "R1"
        s = plain(f)
        heads = list(re.finditer(r"\b(HB|SB|HJR|SJR|HCR|SCR|HJM|SJM|HR|SR) (\d+) By\b", s))
        for k, m in enumerate(heads):
            bid = f"OR-{sess}-{m.group(1)}{m.group(2)}"
            if bid not in want or bid in out:
                continue
            seg = s[m.end(): heads[k + 1].start() if k + 1 < len(heads) else len(s)]
            if re.search(r"Governor signed|Chapter \d+,? \(\d{4} Laws\)|Filed with Secretary of State|without Governor's signature|"
                         r"veto overridden|Governor's veto overridden", seg, re.I):
                out[bid] = ("Yes", "measure history: signed / chapter / filed")
            elif m.group(1) in ("HR", "SR") and re.search(r"\bAdopted\b", seg):
                out[bid] = ("Yes", "resolution adopted")
            else:
                out[bid] = ("No", "measure history: " + ("vetoed" if "vetoed" in seg.lower() else "not passed"))
    for f in glob.glob("or_olis_cache/odata/Measures_*.json"):
        d = json.load(open(f))
        for x in (d.get("value", d) if isinstance(d, dict) else d):
            bid = f"OR-{x.get('SessionKey')}-{x.get('MeasurePrefix')}{x.get('MeasureNumber')}"
            if bid not in want or bid in out:
                continue
            loc = x.get("CurrentLocation") or ""
            if x.get("Vetoed"):
                out[bid] = ("No", "vetoed")
            elif x.get("ChapterNumber") or re.search(r"Chapter Number|Filed with Secretary of State", loc):
                out[bid] = ("Yes", f"location: {loc[:40]}")
            else:
                out[bid] = ("No", f"location: {loc[:40]}")
    return out


# ---------------------------------------------------------------------------------------------- downloaded status pages
def fetched(state):
    """passage_cache/<state>/<session>_<bill>.html saved by passage_fetch.py -> {bill_id: plain text}; empty = no page."""
    out = {}
    for f in glob.glob(f"passage_cache/{state}/*.html"):
        sess, num = os.path.basename(f)[:-5].split("_", 1)
        out[f"{state}-{sess}-{num}"] = plain(f) if os.path.getsize(f) else ""
    return out


def from_pages(want, state, decide):
    out = {}
    for bid, s in fetched(state).items():
        if bid in want:
            out[bid] = decide(bid, s) if s else ("Unknown", "site has no page for this bill")
    return out


def ny_decide(bid, s):
    a = s[s.find("Actions:"):] if "Actions:" in s else ""
    if not re.search(r"\d\d/\d\d/\d{4}", a):
        return "Unknown", "no actions on the Assembly page"
    if re.search(r"(?i)signed chap", a):                # the site prints actions in upper or lower case
        return "Yes", "signed (chapter)"
    return "No", "vetoed" if re.search(r"(?i)vetoed|pocket veto", a) else "not signed"


def va_decide(bid, s, after=0):
    h = s[s.find("HISTORY"):] if "HISTORY" in s else ""
    if not h:
        return "Unknown", "no history on the LIS page"
    ty = re.match(r"[A-Z]+", bid.split("-")[2]).group(0)
    if re.search(r"Approved by Governor|Acts of Assembly Chapter|Governor: Acts of Assembly|Chapter \d+|veto overridden|"
                 r"[Oo]verr(ode|idden)", h) and not re.search(r"Vetoed by Governor(?!.{0,200}overr)", h):
        return "Yes", "approved by the Governor / chapter"
    own = r":\s*Agreed to by "                          # the chamber's own vote, not 'Senate amendment agreed to by House'
    if ty in ("HR", "SR") and re.search(own + r"(House|Senate)", h, re.I):
        return "Yes", "resolution agreed to"
    if ty in ("HJ", "SJ") and re.search(own + "House", h, re.I) and re.search(own + "Senate", h, re.I):
        return "Yes", "joint resolution agreed to by both houses"
    yr = max(map(int, re.findall(r"Continued to (\d{4})", h)), default=0)
    if yr > after and "Vetoed by Governor" not in h:   # carried over: the next session's page repeats the whole history
        nxt = f"passage_cache/VA/continued/{yr % 100:02d}1_{bid.split('-')[2]}.html"
        if os.path.exists(nxt) and os.path.getsize(nxt):
            p, ev = va_decide(bid, plain(nxt), yr)
            return p, f"continued to {yr}: {ev}"
        return "Unknown", f"continued to {yr}; next session's page not saved"
    return "No", "vetoed" if "Vetoed by Governor" in h else "not enacted"


def mi_enrolled(bid, s):
    """Pages before 1997 have no history; their documents include the enrolled bill if it passed, printed as the act
    ('Act No. 159 / Public Acts of 1991 / Approved by the Governor'). No enrolled bill = did not pass both houses."""
    import pdfplumber
    page = f"passage_cache/MI/{bid.split('-')[1]}_{bid.split('-')[2]}.html"
    links = sorted(set(re.findall(r'/documents/[^"<>]*billenrolled/[^"<>]*\.pdf', open(page, errors="replace").read())))
    if not links:                                     # file named by the year enacted (1996-HNB-5569 for a 1995-96 bill)
        n = int(re.search(r"\d+", bid.split("-")[2]).group(0))
        if re.search(rf"-(?:SFA|HLA)-{n:04d}-E\.", open(page, errors="replace").read()):
            return "Unknown", "analysis of the enrolled bill, but no enrolled copy on the site"   # 1995 SB 707 passed so
        return "No", "no enrolled bill among the Library of Michigan documents (sessions before 1997)"
    f = f"passage_cache/MI/enrolled/{os.path.basename(links[0])}"
    if not os.path.exists(f):
        return "Unknown", "enrolled bill not downloaded"
    if not os.path.getsize(f):
        return "Unknown", "enrolled bill listed but not on the site"
    with pdfplumber.open(f) as pdf:
        t = (pdf.pages[0].extract_text() or "") if pdf.pages else ""
    if re.search(r"Act\s*No\.\s*\d+", t) and re.search(r"(?i)approved by the governor|public acts? of|filed (?:with|by) the secretary of state", t):
        return "Yes", "enrolled copy printed as a Public Act"
    return "Unknown", "enrolled bill without an Act number (vetoed?)"


def mi_decide(bid, s):
    h = s[s.find("Date Journal Action"):s.find("Acceptable Use Policy")] if "Date Journal Action" in s else ""
    if not re.search(r"\d+/\d+/\d{4}", h):           # before 1997: the Library of Michigan's enrolled copy is the act
        return mi_enrolled(bid, s)
    if re.search(r"(?i)approved by the governor|assigned PA \d+|filed with (the )?secretary of state|veto overridden", h):
        return "Yes", "approved by the Governor / Public Act"
    ty = re.match(r"[A-Z]+", bid.split("-")[2]).group(0)
    if ty in ("HR", "SR") and re.search(r"(?i)\badopted\b", h):
        return "Yes", "resolution adopted"
    return "No", "vetoed" if re.search(r"(?i)vetoed", h) else "not enacted"


def nc_decide(bid, s):
    m = re.search(r"Last Action:\s*(.{0,80})", s)
    if not m:
        return "Unknown", "no last action on the page"
    la = m.group(1)
    if re.search(r"(?i)ratified|Ch\.\s*(SL|Res)\b|chaptered|became law|veto overridden", la):
        return "Yes", f"last action: {la[:40]}"
    if re.search(r"(?:House|Senate) Resolution \d", s) and re.match(r"(?i)adopted on", la):   # simple resolution
        return "Yes", f"last action: {la[:40]}"
    return "No", f"last action: {la[:40]}"


def wi_decide(bid, s):
    """History lines read 'Asm. Adopted', 'Sen. Concurred in', 'Asm. Report approved by the Governor ...'; the menu on every
    page also says 'Enrolled Bills' and 'Veto Messages', so only history-line wording counts."""
    if "Important Actions" not in s and "History" not in s:
        return "Unknown", "no actions on the page"
    ty = re.match(r"[A-Z]+", bid.split("-")[2]).group(0)
    if re.search(r"\d{4} Wisconsin Act \d+|Report approved by the Governor|(?i:objections of the governor overridden|"
                 r"passed notwithstanding the objections)", s):
        return "Yes", "Wisconsin Act / approved by the Governor"
    line = r"\b(?:Asm|Sen)\. (?:Adopted|Concurred in)\b"
    if ty in ("AR", "SR") and re.search(line, s):
        return "Yes", "resolution adopted"
    if ty in ("AJR", "SJR") and re.search(r"\bAsm\. (?:Adopted|Concurred in)\b", s) and re.search(r"\bSen\. (?:Adopted|Concurred in)\b", s):
        return "Yes", "joint resolution adopted by both houses"
    return "No", "vetoed" if re.search(r"Report vetoed by the Governor|Veto Sustained", s) else "not enacted"


def ia_decide(bid, s):
    if not re.search(r"\d+/\d+/\d{4}|[A-Z][a-z]+ \d+, \d{4}", s):
        return "Unknown", "no history on the page"
    ty = re.match(r"[A-Z]+", bid.split("-")[2]).group(0)
    if re.search(r"Signed by Governor|Chapter \d+|veto overridden|Filed with Secretary of State", s, re.I):
        return "Yes", "signed / chapter"
    if ty in ("HR", "SR") and re.search(r"(?i)resolution adopted", s):     # not 'Amendment S-3200 adopted'
        return "Yes", "resolution adopted"
    return "No", "vetoed" if re.search(r"(?i)vetoed", s) else "not enacted"


def hawaii(want):
    """Bills: data.capitol.hawaii.gov lists every Act of each session (passage_cache/HI/<year>_Acts_index.html, files named
    Act<n>_<bill>.htm, or the acts_list_bybill table; 2008: the Session Laws PDFs in passage_cache/HI/slh2008/). A bill
    introduced in an odd year carries over to the next year's session, so its Acts lists of both years are checked; no Act =
    not passed. Resolutions: the end-of-session measure history of their own year (passage_cache/HI/status/<year>_<measure>.html;
    resolution numbers restart each year, so the next year's HCR28 is a different measure)."""
    acts = collections.defaultdict(set)
    for f in glob.glob("passage_cache/HI/*_Acts_index.html"):
        y = os.path.basename(f)[:4]
        raw = open(f, errors="replace").read()
        found = {b.upper() for b in re.findall(r"Act\d+[A-Za-z]?_([a-z]+\d+)", raw, re.I)}          # Acts/ directory
        found |= {f"{m.group(1)}{m.group(2)}" for m in re.finditer(r"\b(HB|SB)(\d+)\b", re.sub(r"<[^>]+>", " ", raw))
                  if "acts_list" in raw or "Act No" in raw or "RELATING TO" in raw}                       # acts_list_bybill
        if found:                                     # an empty or missing listing says nothing about that year
            acts[y] |= found
    slh = sorted(glob.glob("passage_cache/HI/slh2008/SLH2008_Act*.pdf"))
    if slh:                                           # 2008: Session Laws PDFs, first page 'ACT 10 S.B. NO. 45'
        import pdfplumber
        unread = []
        for f in slh:
            with pdfplumber.open(f) as pdf:
                t = (pdf.pages[0].extract_text() or "") if pdf.pages else ""
            m = re.search(r"\b([HS])\s*\.\s*B\s*\.\s*N[O0]\s*\.?\s*(\d+)", t)
            if m:
                acts["2008"].add(f"{m.group(1)}B{m.group(2)}")
            else:
                unread.append(os.path.basename(f))
        if unread:
            print(f"  HI 2008: no bill number on {len(unread)} Act PDFs: {' '.join(unread[:10])}")
    out = {}
    for bid in want:
        y, num = bid.split("-")[1], bid.split("-")[2]
        if re.match(r"(HB|SB)", num):
            years = [y, str(int(y) + 1)] if int(y) % 2 == 1 else [y]
            if any(x not in acts for x in years) and not any(num in acts.get(x, set()) for x in years):
                continue                              # a needed year's Acts list is missing: leave Unknown
            out[bid] = ("Yes", "in the session's Acts") if any(num in acts.get(x, set()) for x in years) else ("No", "no Act")
        elif re.match(r"(HR|SR|HCR|SCR)\d", num):
            pages = [f"passage_cache/HI/status/{y}_{num}.html"]     # resolution numbers restart each year: no carry-over
            texts = [plain(p) for p in pages if os.path.exists(p) and os.path.getsize(p)]
            if not texts:
                continue
            s = " ".join(texts)
            # a chamber's adoption: 'H Adopted ...', 'H Offered and adopted', 'S Report and Resolution Adopted', 'S Resolution
            # Adopted'; a committee's 'H Report adopted; referred ...' does not count
            chambers = {m.group(1).upper() for m in re.finditer(
                r"\b([HS])\s+(?:Offered and adopted|(?:Report and )?Resolution adopted|Adopted)\b", s, re.I)}
            if re.search(r"(?i)received notice of adoption \(Senate\)", s):
                chambers.add("S")
            if re.search(r"(?i)received notice of adoption \(House\)", s):
                chambers.add("H")
            final = re.search(r"(?i)adopted in final form", s)
            if num.startswith(("HR", "SR")):
                ok = num[0] in chambers or final
            else:                                     # concurrent: adopted by both houses
                ok = {"H", "S"} <= chambers or final
            out[bid] = ("Yes", "resolution adopted") if ok else ("No", "measure history: not adopted")
    return out


def by_version(want, versions_yes, versions_no, note):
    """Sources whose single saved text is the bill's final state (New Hampshire's archived files are 'FINAL VERSION' when
    the bill passed, the introduced or amended text when it died; Colorado's Session Laws hold only enacted acts)."""
    return {b: ("Yes", note) if v in versions_yes else ("No", note) for b, v in want.items() if v in versions_yes | versions_no}


EXTRACTORS = [("CA", california), ("PA", pennsylvania), ("NJ", new_jersey), ("FL", florida), ("TX", texas), ("LA", louisiana), ("MS", mississippi), ("MD", maryland), ("WV", west_virginia),
              ("AK", alaska), ("ID", idaho), ("KY", kentucky), ("NM", new_mexico), ("OH", ohio), ("CT", connecticut), ("IL", illinois), ("MN", minnesota), ("WA", washington), ("SC", south_carolina), ("GA", georgia), ("OR", oregon), ("ND", north_dakota), ("SD", south_dakota), ("MO", missouri), ("AR", arkansas), ("NE", nebraska)]

NOT_AVAILABLE = {      # sources with no saved or downloaded outcome (Unknown); NY, VA, MI, NC, WI, IA, HI, NE, SD, MO, FL 1995-97,
                       # AR: passage_fetch.py pages
    "Tennessee, Arizona, Massachusetts, Oklahoma (Internet Archive)": "bill texts only",
    "Georgia 2001-2008 and non-final 1995-2000 copies": "texts only / archived copy taken before the session ended",
    "Rhode Island, Wyoming, Nevada": "sponsor lists, versions and texts only",
    "Arkansas resolutions": "the Acts list covers bills only",
    "South Dakota commemorations and an incomplete 1997 log": "commemorations are not adopted by vote; action log ends early",
    "Connecticut 1993-2000": "texts only",
    "Florida 1995-1997 (a few)": "latest archived copy predates the session's end",
    "Michigan before 1997 (a few)": "enrolled-bill analysis but no enrolled copy, or an enrolled copy without an Act number",
}


def main():
    t4 = table4()
    want = set(t4)
    res = {}
    for st, fn in EXTRACTORS:
        got = fn({b for b in want if t4[b][0] == st})
        res.update({b: v + (t4[b][1],) for b, v in got.items()})
    for st, fn in (("NY", ny_decide), ("VA", va_decide), ("MI", mi_decide), ("NC", nc_decide), ("WI", wi_decide), ("IA", ia_decide)):
        got = from_pages({b for b in want if t4[b][0] == st}, st, fn)
        res.update({b: v + (t4[b][1],) for b, v in got.items()})
    got = hawaii({b for b in want if t4[b][0] == "HI"})
    res.update({b: v + (t4[b][1],) for b, v in got.items()})
    nh = {b: t4[b][2] for b in want if t4[b][0] == "NH"}
    co = {b: t4[b][2] for b in want if t4[b][1] == "Colorado General Assembly (Internet Archive)"}
    for got in (by_version(nh, {"Enrolled"}, {"Introduced", "Amended"}, "final archived file: enrolled (passed) or not"),
                by_version(co, {"Chaptered"}, set(), "Session Laws chapter")):
        res.update({b: v + (t4[b][1],) for b, v in got.items()})
    rows, tally = [], collections.Counter()
    for b in sorted(want):
        passed, ev, src = res.get(b, ("Unknown", "no saved record of the outcome", t4[b][1]))
        rows.append([b, passed, ev, src])
        tally[(t4[b][0], passed)] += 1
    with open(OUT, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g, lineterminator="\n")
        w.writerow(["BillId", "Passed", "Evidence", "Source"])
        w.writerows(rows)
    by = collections.defaultdict(dict)
    for (st, p), n in tally.items():
        by[st][p] = n
    print(f"Wrote {OUT}: {len(rows):,} archive bills; " +
          ", ".join(f"{p} {sum(v.get(p, 0) for v in by.values()):,}" for p in ("Yes", "No", "Unknown")))
    for st in sorted(by, key=lambda s: -sum(by[s].values())):
        print(f"  {st}: " + ", ".join(f"{p} {by[st].get(p, 0):,}" for p in ("Yes", "No", "Unknown")))


if __name__ == "__main__":
    main()
