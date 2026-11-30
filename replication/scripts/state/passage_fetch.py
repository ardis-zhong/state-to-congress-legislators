#!/usr/bin/env python3
"""
Downloads the bill-status pages needed to tell whether state-archive bills passed (Table 6 `passed`), for the bills that
archive_passed.py leaves Unknown because the original crawls saved no outcome. Pages are saved raw and read by
archive_passed.py; nothing is parsed here.

  NY  nyassembly.gov/leg/?bn=<A05091>&term=<1999>&Summary=Y&Actions=Y              1 s between requests
  VA  legacylis.virginia.gov/cgi-bin/legp604.exe?<001>+sum+<SB186>  (bill history)  3 s
  MI  www.legislature.mi.gov/Bills/Bill?ObjectName=<2009>-<HB>-<4728>  (history)    2 s (site policy: at most 1/s)
  NC  www.ncleg.gov/BillLookUp/<1995>/<H1012>  (last action)                        2 s (robots Crawl-delay 2)
  WI  docs.legis.wisconsin.gov/<1995>/proposals/<ab121>  (actions)                   2 s
  IA  www.legis.iowa.gov/legislation/billTracking/billHistory?billName=<SF123>&ga=<76>   2 s
  HI  data.capitol.hawaii.gov/sessions/session<yr>/Acts/ (1999-2001) or Lists/acts_list_bybill.htm (2002-2007): every Act;
      Status/<HR12>.asp: each resolution's measure history (1999-2007)                                  2 s
Each site runs in its own thread, so one site's pace never slows another. Already-saved pages are skipped (resumable).

Cache: passage_cache/<state>/... (symlink to the T9 drive). Log: passage_fetch.log.

USAGE (from the repo root, after archive_passed.py):
  python3 replication/scripts/state/passage_fetch.py                # all sites
  python3 replication/scripts/state/passage_fetch.py NY VA          # some sites
  python3 replication/scripts/state/passage_fetch.py --dry-run      # count what would be fetched
"""

import csv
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
DELAY = {"NY": 1.0, "VA": 3.0, "MI": 2.0, "NC": 2.0, "WI": 2.0, "IA": 2.0, "HI": 2.0}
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
            out.append((f"https://www.legislature.mi.gov/Bills/Bill?ObjectName={sess}-{m.group(1)}-{m.group(2)}",
                        f"{CACHE}/MI/{sess}_{num}.html"))
        elif st == "NC":
            out.append((f"https://www.ncleg.gov/BillLookUp/{sess}/{num}", f"{CACHE}/NC/{sess}_{num}.html"))
        elif st == "WI":
            out.append((f"https://docs.legis.wisconsin.gov/{sess}/proposals/{num.lower()}", f"{CACHE}/WI/{sess}_{num}.html"))
        elif st == "IA":
            out.append((f"https://www.legis.iowa.gov/legislation/billTracking/billHistory?billName={num}&ga={sess[2:]}",
                        f"{CACHE}/IA/{sess}_{num}.html"))
    return out


def hawaii_jobs(bills):
    """Every Act of each session: the Acts/ directory listing (1999-2001; files Act<n>_<bill>.htm) or Lists/acts_list_bybill.htm
    (2002-2007). 2008 has neither (its status search page errors). Resolutions: the session's measure-status page
    Status/<HR12>.asp (1999-2007), and for odd-year resolutions also the next year's page (carried over)."""
    jobs = [(f"https://data.capitol.hawaii.gov/sessions/session{y}/Acts/", f"{CACHE}/HI/{y}_Acts_index.html") for y in (1999, 2000, 2001)]
    jobs += [(f"https://data.capitol.hawaii.gov/sessions/session{y}/Lists/acts_list_bybill.htm", f"{CACHE}/HI/{y}_Acts_index.html")
             for y in range(2002, 2008)]
    for b in bills:
        st, y, num = b.split("-", 2)
        if st != "HI" or not re.match(r"(HR|SR|HCR|SCR)\d", num):
            continue
        for yy in ([int(y), int(y) + 1] if int(y) % 2 == 1 else [int(y)]):
            if yy <= 2007:
                jobs.append((f"https://data.capitol.hawaii.gov/sessions/session{yy}/Status/{num}.asp", f"{CACHE}/HI/status/{yy}_{num}.html"))
    return jobs


def run(state, jobs):
    counts = {}
    for i, (url, path) in enumerate(jobs, 1):
        res = get(url, path, DELAY[state])
        counts[res] = counts.get(res, 0) + 1
        if i % 200 == 0 or i == len(jobs):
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
        if True:
            jobs = hawaii_jobs(bills) if st == "HI" else jobs_for(st, bills)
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
