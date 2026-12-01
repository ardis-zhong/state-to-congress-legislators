#!/usr/bin/env python3
"""
Downloads the bill-status pages needed to tell whether state-archive bills passed (Table 6 `passed`), for the bills that
archive_passed.py leaves Unknown because the original crawls saved no outcome. Pages are saved raw and read by
archive_passed.py; nothing is parsed here.

  NY  nyassembly.gov/leg/?bn=<A05091>&term=<1999>&Summary=Y&Actions=Y              1 s between requests
  VA  legacylis.virginia.gov/cgi-bin/legp604.exe?<001>+sum+<SB186>  (bill history; 'Continued to <yr>' bills: the next
      session's page too)  3 s
  MI  www.legislature.mi.gov/Bills/Bill?ObjectName=<2009>-<SB>-<0028>  (history; 4-digit numbers); before 1997 the
      enrolled bill PDF linked from the page (printed as the act)                      2 s (site policy: at most 1/s)
  NC  www.ncleg.gov/BillLookUp/<1995>/<H1012>  (last action)                        2 s (robots Crawl-delay 2)
  WI  docs.legis.wisconsin.gov/<1995>/proposals/<ab121>  (actions)                   2 s
  IA  www.legis.iowa.gov/legislation/billTracking/billHistory?billName=<SF123>&ga=<76>   2 s
  NE  nebraskalegislature.gov/FloorDocs/<96>/PDF/Slip/<LB123>.pdf (enacted bills); from the 100th Legislature (2007) the
      bill page via the search form                                                    3 s (robots Crawl-delay 3)
  SD  sdlegislature.gov/api/Bills/ActionLog/<api bill id>  (public API; action log)                           2 s
  MO  www.senate.mo.gov/<96>info/bills/<SB523>.htm (1996-2004) or 09info/BTS_Web/Bill.aspx (2009)               2 s
  MOH archive.house.mo.gov/BillActions.aspx?bill=<HB1650>&year=<2000>&code=R (webmaster-approved slow capture)     120 s
  FL  web.archive.org copies of www.leg.state.fl.us/session/<1995>/house/bills/billinfo/html/h0123.html (latest capture) 5 s
  AR  arkleg.state.ar.us/Acts/SearchByRange?start=<n>&... (each session's Acts with bill numbers)                2 s
  HI  data.capitol.hawaii.gov/sessions/session<yr>/Acts/ (1999-2001), Lists/acts_list_bybill.htm (2002-2007) or
      slh/Years/SLH2008/SLH2008_Act<n>.pdf (2008): every Act; Status/<HR12>{_his_.htm,.asp,.htm}: each resolution's
      end-of-session measure history (1999-2007; own year only)                                                         2 s
Each site runs in its own thread, so one site's pace never slows another. Already-saved pages are skipped (resumable).

Cache: passage_cache/<state>/... (symlink to the T9 drive). Log: passage_fetch.log.

USAGE (from the repo root, after archive_passed.py):
  python3 replication/scripts/state/passage_fetch.py                # all sites
  python3 replication/scripts/state/passage_fetch.py NY VA          # some sites
  python3 replication/scripts/state/passage_fetch.py --dry-run      # count what would be fetched
"""

import csv
import glob
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "state-to-congress-legislators/1.0 (research dataset)"
CACHE = "passage_cache"
LOG = "passage_fetch.log"
DELAY = {"NY": 1.0, "VA": 3.0, "MI": 2.0, "NC": 2.0, "WI": 2.0, "IA": 2.0, "HI": 2.0, "NE": 3.0, "SD": 2.0, "MO": 2.0, "MOH": 120.0, "FL": 5.0, "AR": 2.0}
lock = threading.Lock()


def log(msg):
    with lock:
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        print(msg, flush=True)


def get(url, path, delay):
    """Fetch url into path unless saved already. Returns 'saved', 'cached', 'missing' (404) or 'failed'."""
    if os.path.exists(path):
        return "cached"
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
            time.sleep(delay)
            return "saved"
        except urllib.error.HTTPError as e:
            if e.code == 404:
                open(path, "wb").close()          # empty file = the site has no such page
                time.sleep(delay)
                return "missing"
            time.sleep(delay * (attempt + 2) * 5)
        except Exception:
            time.sleep(delay * (attempt + 2) * 5)
    return "failed"


def unknown_bills():
    with open("archive_bill_passed.csv", newline="", encoding="utf-8") as f:
        return [r["BillId"] for r in csv.DictReader(f) if r["Passed"] == "Unknown"]


def jobs_for(state, bills):
    """(url, cache path) pairs for one site."""
    out = []
    for b in bills:
        st, sess, num = b.split("-", 2)
        if st != state:
            continue
        if st == "NY":
            out.append((f"https://nyassembly.gov/leg/?default_fld=&leg_video=&bn={num}&term={sess}&Summary=Y&Actions=Y",
                        f"{CACHE}/NY/{sess}_{num}.html"))
        elif st == "VA":
            out.append((f"https://legacylis.virginia.gov/cgi-bin/legp604.exe?{sess}+sum+{num}", f"{CACHE}/VA/{sess}_{num}.html"))
        elif st == "MI":
            m = re.match(r"([A-Z]+)(\d+)$", num)
            out.append((f"https://www.legislature.mi.gov/Bills/Bill?ObjectName={sess}-{m.group(1)}-{int(m.group(2)):04d}",
                        f"{CACHE}/MI/{sess}_{num}.html"))
        elif st == "NC":
            out.append((f"https://www.ncleg.gov/BillLookUp/{sess}/{num}", f"{CACHE}/NC/{sess}_{num}.html"))
        elif st == "WI":
            out.append((f"https://docs.legis.wisconsin.gov/{sess}/proposals/{num.lower()}", f"{CACHE}/WI/{sess}_{num}.html"))
        elif st == "IA":
            out.append((f"https://www.legis.iowa.gov/legislation/billTracking/billHistory?billName={num}&ga={sess[2:]}",
                        f"{CACHE}/IA/{sess}_{num}.html"))
    return out


def ne_jobs(bills):
    """Nebraska: every enacted bill has a slip law, FloorDocs/<legislature>/PDF/Slip/LB<n>.pdf ('Approved by the Governor
    <date>'; 404 = no slip law). Bill pages (history) exist only from the 100th Legislature (2007) and only through the
    search form (POST with the form's csrf token): passage_cache/NE/<leg>_<bill>.html. robots Crawl-delay 3."""
    jobs = []
    for b in bills:
        st, leg, num = b.split("-", 2)
        if st == "NE":
            jobs.append((f"https://nebraskalegislature.gov/FloorDocs/{leg}/PDF/Slip/{num}.pdf", f"{CACHE}/NE/slip/{leg}_{num}.pdf"))
            if int(leg) >= 100:
                jobs.append((("POST", leg, num), f"{CACHE}/NE/{leg}_{num}.html"))
    return jobs


def sd_jobs(bills):
    """South Dakota: the Legislature's public API action log, sdlegislature.gov/api/Bills/ActionLog/<api bill id>; the API
    bill id comes from the session-member bill lists saved by sd_legis_bills.py (sd_legis_cache/member_bills/<smid>.json,
    session years in replication/data/reference/sd_session_members_1997_2008.csv)."""
    import json
    ids = {}
    with open("replication/data/reference/sd_session_members_1997_2008.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            mb = f"sd_legis_cache/member_bills/{r['session_member_id']}.json"
            if os.path.exists(mb):
                for x in json.load(open(mb))["Bills"]:
                    ids[f"SD-{r['year']}-{x['Bill']['BillType']}{x['Bill']['BillNumberOnly']}"] = x["Bill"]["BillId"]
    jobs = []
    for b in bills:
        if b.startswith("SD-"):
            if b not in ids:
                print(f"  SD: no API bill id for {b}")
                continue
            jobs.append((f"https://sdlegislature.gov/api/Bills/ActionLog/{ids[b]}", f"{CACHE}/SD/{b[3:].replace('-', '_', 1)}.json"))
    return jobs


def ne_post(leg, num, path):
    """The bill-search form: GET the form for a csrf token and cookie, then POST the bill number."""
    import http.cookiejar
    if os.path.exists(path):
        return "cached"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [("User-Agent", UA)]
    try:
        form = opener.open("https://nebraskalegislature.gov/bills/", timeout=90).read().decode("utf-8", "replace")
        time.sleep(DELAY["NE"])
        tok = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
        m = re.match(r"([A-Z]+)(\d+)", num)
        data = urllib.parse.urlencode({"Prefix": m.group(1), "Number": m.group(2), "Suffix": "", "Legislature": leg,
                                       "csrf_token": tok}).encode()
        with opener.open("https://nebraskalegislature.gov/bills/search_by_number.php", data, timeout=90) as r:
            page = r.read()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(page)
        time.sleep(DELAY["NE"])
        return "saved"
    except Exception:
        time.sleep(DELAY["NE"] * 5)
        return "failed"


def mi_enrolled_jobs():
    """Michigan before 1997: bill pages carry no history, but the Library of Michigan documents on them include the enrolled
    bill if it passed, printed as the act ('Act No. 159 / Public Acts of 1991 / Approved by the Governor'). Saved as
    passage_cache/MI/enrolled/<file>.pdf (1989-1996 pages; 1995-96 also have histories, a check on the rule)."""
    jobs = []
    for f in glob.glob(f"{CACHE}/MI/19[89]*.html"):
        if os.path.basename(f)[:4] > "1996" or not os.path.getsize(f):
            continue
        for u in sorted(set(re.findall(r'/documents/[^"<>]*billenrolled/[^"<>]*\.pdf', open(f, errors="replace").read()))):
            jobs.append((f"https://www.legislature.mi.gov{u}", f"{CACHE}/MI/enrolled/{os.path.basename(u)}"))
    return jobs


def mo_jobs(bills, house):
    """Missouri. Senate (www.senate.mo.gov, robots allows): 1996-2004 /<yy>info/bills/<SB523>.htm, 2009
    /09info/BTS_Web/Bill.aspx?SessionType=R&BillID=<id> (ids from mo_senate_cache/lists/<year>.html); 'Last Action'.
    House 2000-2009 (house=True): archive.house.mo.gov/BillActions.aspx?bill=<HB1650>&year=<2000>&code=R, whose robots.txt
    disallows crawling but whose webmaster allowed a slow, targeted capture (one request per 120 s; see mo_house_bills.py).
    House 1996-1999 bill pages were saved by mo_house_bills.py (mo_house_cache/raw/)."""
    jobs = []
    for b in bills:
        st, sess, num = b.split("-", 2)
        if st != "MO":
            continue
        year = int(sess[:4])
        if house and num.startswith("H") and sess.endswith("R"):
            jobs.append((f"https://archive.house.mo.gov/BillActions.aspx?bill={num}&year={year}&code=R", f"{CACHE}/MO/house/{sess}_{num}.html"))
        elif not house and num.startswith("S") and year <= 2004:
            ty, n = re.match(r"([A-Z]+)(\d+)", num).groups()      # page names are zero-padded (1997, 1999: SB057.htm)
            jobs.append((f"https://www.senate.mo.gov/{year % 100:02d}info/bills/{ty}{int(n):03d}.htm", f"{CACHE}/MO/senate/{sess}_{num}.html"))
        elif not house and num.startswith("S"):
            lst = f"mo_senate_cache/lists/{year}.html"
            ids = {re.sub(r"\s+", "", m.group(2)): m.group(1) for m in re.finditer(
                r'BillID=(\d+)"><b><font[^>]*>([A-Z]+ \d+)<', open(lst, errors="replace").read())} if os.path.exists(lst) else {}
            if num in ids:
                jobs.append((f"https://www.senate.mo.gov/{year % 100:02d}info/BTS_Web/Bill.aspx?SessionType=R&BillID={ids[num]}",
                             f"{CACHE}/MO/senate/{sess}_{num}.html"))
            else:
                print(f"  MO: no Senate BillID for {b}")
    return jobs


def fl_jobs(bills):
    """Florida 1995-1997: Online Sunshine bill pages kept by the Internet Archive. fl_wayback_bills.py read each page's
    EARLIEST capture (for the filer); the outcome needs the LATEST, taken after the session: from the capture index it saved
    (fl_wayback_cache/cdx/<year>.txt), web.archive.org/web/<ts>id_/<url> -> passage_cache/FL/<year>_<H123>.html."""
    info = re.compile(r"/session/(\d{4})/(senate|house)/bills/billinfo/html/(sb|hb|s|h)(\d+)\.html$", re.I)
    latest = {}
    for y in (1995, 1996, 1997):
        f = f"fl_wayback_cache/cdx/{y}.txt"
        if not os.path.exists(f):
            continue
        for line in open(f):
            p = line.split()
            m = info.search(p[1]) if len(p) == 2 else None
            if m:
                key = (m.group(1), m.group(3)[0].upper(), int(m.group(4)))
                if key not in latest or p[0] > latest[key][0]:
                    latest[key] = (p[0], p[1])
    jobs = []
    for b in bills:
        st, y, num = b.split("-", 2)
        m = re.match(r"([HS])[A-Z]*?(\d+)$", num)
        if st != "FL" or y not in ("1995", "1996", "1997") or not m:
            continue
        key = (y, m.group(1), int(m.group(2)))
        if key in latest:
            ts, orig = latest[key]
            jobs.append((f"https://web.archive.org/web/{ts}id_/{orig}", f"{CACHE}/FL/{y}_{m.group(1)}{int(m.group(2))}.html"))
        else:
            print(f"  FL: no archived bill page for {b}")
    return jobs


def va_continued_jobs():
    """Virginia bills 'Continued to <year>' carry over (same number) to the next regular session, whose LIS page holds the
    whole history: passage_cache/VA/continued/<next session code>_<bill>.html. Follows chains (continued again)."""
    jobs, seen = [], set()
    todo = glob.glob(f"{CACHE}/VA/*.html")
    while todo:
        f = todo.pop()
        if not os.path.getsize(f):
            continue
        m = re.search(r"Continued to (\d{4})", open(f, errors="replace").read())
        if not m:
            continue
        num = os.path.basename(f)[:-5].split("_", 1)[1]
        code = f"{int(m.group(1)) % 100:02d}1"
        path = f"{CACHE}/VA/continued/{code}_{num}.html"
        if path in seen:
            continue
        seen.add(path)
        jobs.append((f"https://legacylis.virginia.gov/cgi-bin/legp604.exe?{code}+sum+{num}", path))
        if os.path.exists(path):
            todo.append(path)
    return jobs


def hawaii_jobs(bills):
    """Every Act of each session: the Acts/ directory listing (1999-2001; files Act<n>_<bill>.htm), Lists/acts_list_bybill.htm
    (2002-2007), or for 2008 (no lists, no status pages) the Session Laws of Hawaii PDFs, one per Act, whose first page names
    the bill (slh/Years/SLH2008/SLH2008_Act<n>.pdf). Resolutions: the session's end-of-session measure history,
    Status/<HR12>_his_.htm (1999-2000), Status/<HR12>.asp (2001-2006) or Status/<HR12>.htm (2007); resolution
    numbers restart each year, so only the resolution's own year."""
    jobs = [(f"https://data.capitol.hawaii.gov/sessions/session{y}/Acts/", f"{CACHE}/HI/{y}_Acts_index.html") for y in (1999, 2000, 2001)]
    jobs += [(f"https://data.capitol.hawaii.gov/sessions/session{y}/Lists/acts_list_bybill.htm", f"{CACHE}/HI/{y}_Acts_index.html")
             for y in range(2002, 2008)]
    idx = f"{CACHE}/HI/slh2008_index.html"
    get("https://data.capitol.hawaii.gov/slh/Years/SLH2008/", idx, DELAY["HI"])
    for name in sorted(set(re.findall(r"SLH2008_Act\w+\.pdf", open(idx, errors="replace").read()))):
        jobs.append((f"https://data.capitol.hawaii.gov/slh/Years/SLH2008/{name}", f"{CACHE}/HI/slh2008/{name}"))
    suffix = {1999: "_his_.htm", 2000: "_his_.htm", 2007: ".htm"}
    for b in bills:
        st, y, num = b.split("-", 2)
        if st != "HI" or not re.match(r"(HR|SR|HCR|SCR)\d", num):
            continue
        yy = int(y)                                   # resolution numbers restart each year: own year only
        if yy <= 2007:
            jobs.append((f"https://data.capitol.hawaii.gov/sessions/session{yy}/Status/{num}{suffix.get(yy, '.asp')}",
                         f"{CACHE}/HI/status/{yy}_{num}.html"))
    return jobs


def ar_run(bills):
    """Arkansas: every Act of each session with its bill number, from the Acts 'search by range' list (20 Acts a page):
    arkleg.state.ar.us/Acts/SearchByRange?start=<n>&startAct=1&endAct=9999&ddBienniumSession=<1995/R> ->
    passage_cache/AR/<1995R>_<start>.html, until a page lists no Acts or repeats the first page (past the last Act the site
    starts the list over; that repeated page is kept as the end marker). robots allows all but ChatGPT."""
    sessions = sorted({b.split("-")[1] for b in bills if b.startswith("AR-")})
    counts = {}
    for sess in sessions:
        code = urllib.parse.quote(f"{sess[:4]}/{sess[4:]}", safe="")
        start, first = 0, None
        while True:
            path = f"{CACHE}/AR/{sess}_{start:05d}.html"
            res = get(f"https://arkleg.state.ar.us/Acts/SearchByRange?start={start}&startAct=1&endAct=9999&ddBienniumSession={code}",
                      path, DELAY["AR"])
            counts[res] = counts.get(res, 0) + 1
            if res == "failed":
                break
            found = re.findall(r'aria-label="Bill Number ([^"]+)"', open(path, errors="replace").read())
            if not found or (start and found == first):
                break
            first = first or found
            start += 20
        log(f"AR: {sess} {start // 20} pages {counts}")


def run(state, jobs):
    counts = {}
    for i, (url, path) in enumerate(jobs, 1):
        res = ne_post(*url[1:], path) if isinstance(url, tuple) else get(url, path, DELAY[state])
        counts[res] = counts.get(res, 0) + 1
        if i % 200 == 0 or i == len(jobs) or (state == "MOH" and i % 10 == 0):
            log(f"{state}: {i}/{len(jobs)} {counts}")
    return counts


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    states = [s.upper() for s in args] or list(DELAY)
    if not os.path.isdir(CACHE):
        sys.exit(f"{CACHE}/ missing: create it (on the T9 drive, with a symlink) before running")
    bills = unknown_bills()
    threads = []
    for st in states:
        if st == "AR":
            print("AR: each session's Acts list, page by page (~70 pages a session)")
            if dry:
                continue
            t = threading.Thread(target=ar_run, args=(bills,))
        else:
            jobs = hawaii_jobs(bills) if st == "HI" else ne_jobs(bills) if st == "NE" else sd_jobs(bills) if st == "SD" \
                else mo_jobs(bills, st == "MOH") if st in ("MO", "MOH") else fl_jobs(bills) if st == "FL" \
                else jobs_for(st, bills)
            if st == "VA":
                jobs += va_continued_jobs()
            if st == "MI":
                jobs += mi_enrolled_jobs()
            todo = sum(1 for _, p in jobs if not os.path.exists(p))
            print(f"{st}: {len(jobs)} pages ({todo} to fetch, ~{todo * (DELAY[st] + 1.5) / 3600:.1f} h)")
            if dry:
                continue
            t = threading.Thread(target=run, args=(st, jobs))
        threads.append(t)
        t.start()
    for t in threads:
        t.join()
    if not dry:
        log("done")


if __name__ == "__main__":
    main()
