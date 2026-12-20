#!/usr/bin/env python3
"""
Introduced texts for bills whose LegiScan document is a web error page (found 2026-12-19).

When LegiScan collected these bills the legislature's site answered with "your query could not be processed"
(Virginia), "the text for Senate Bill 334 is not available" (West Virginia) or "No Text File Found" (Minnesota Senate
resolutions), and LegiScan stored that page as the bill text. The documents themselves are on the legislatures' sites:
replication/data/reference/legiscan_error_pages.csv lists each bill, LegiScan's document id and the official page.

Pages are cached in legiscan_billtext_cache/official/; the text goes to legiscan_billtext_cache/official/<bill_id>.txt,
which build_tables.py uses in place of LegiScan's document. Bills continued from the previous year's session (the same
bill, already in Table 4 under the earlier session) are in excluded_bill_texts.csv instead.

Polite: one request at a time, 6 seconds apart, a User-Agent naming the project.

USAGE (from the repo root):  python3 replication/scripts/state/legiscan_error_pages.py
"""

import csv
import html
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import va_lis_bills  # noqa: E402
import wv_legislature_bills  # noqa: E402
from page_furniture import ERROR_PAGE, cut_footer  # noqa: E402

DOCS = "replication/data/reference/legiscan_error_pages.csv"
OUT = "legiscan_billtext_cache/official"
UA = va_lis_bills.UA


def page(bill_id, url):
    path = os.path.join(OUT, f"{bill_id}.html")
    if not os.path.exists(path):
        time.sleep(6)
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=90) as r:
            raw = r.read()
        with open(path, "wb") as f:
            f.write(raw)
    with open(path, "rb") as f:
        raw = f.read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def text_of(state, src):
    if state == "VA":
        return va_lis_bills.bill_text(src)
    t = wv_legislature_bills.plain(src)
    if state == "WV":
        t = t.split("Introduced Version", 1)[-1]
        m = re.search(r"[HS]\.\s*B\.\s*\d+|(?:Senate|House) Bill No\.\s*\d+", t)
    else:
        m = re.search(r"S\.R\. No\. \d+, as introduced", t)
    return cut_footer(state, t[m.start():]).strip() if m else ""


def main():
    os.makedirs(OUT, exist_ok=True)
    with open(DOCS, newline="", encoding="utf-8") as f:
        docs = list(csv.DictReader(f))
    for d in docs:
        state, _, number = d["bill_id"].split("-", 2)
        text = text_of(state, page(d["bill_id"], d["url"]))
        digits = re.sub(r"\D", "", number)
        if len(text) < 300 or ERROR_PAGE.search(text) or not re.search(rf"(?<!\d){digits}(?!\d)", text[:400]):
            sys.exit(f"{d['bill_id']}: the official page does not hold the bill's text ({text[:120]!r})")
        with open(os.path.join(OUT, f"{d['bill_id']}.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        print(f"{d['bill_id']}: {len(text):,} characters | {' '.join(text.split())[:110]}")
    print(f"{len(docs)} texts in {OUT}")


if __name__ == "__main__":
    main()
