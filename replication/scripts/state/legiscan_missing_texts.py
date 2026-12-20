#!/usr/bin/env python3
"""
Texts of bills that are in LegiScan but have no bill document there (found 2026-12-19): mostly West Virginia 2010, Ohio
House resolutions of 2024 and Nebraska resolutions of 2010, plus two Ohio resolutions whose introduced document is an
unfilled template. Each bill's official page is in replication/data/reference/legiscan_missing_texts.csv, with the
version to use. Bills whose text an archive script already supplies are not listed.

Not available, so not listed: Kansas 2009-10 (9) and Montana 2009 (10), whose sites don't allow automated access;
three Missouri Senate courtesy resolutions and two New Jersey bills (NJ-1960-A5196, NJ-923-S2713) with no text online;
OK-1171-SB9995, a test entry.

Pages are cached in legiscan_billtext_cache/official/ and the text goes to <bill_id>.txt there, which build_tables.py
uses. Every text must name the bill's own number near its start.

Polite: one request at a time per website, 5 seconds apart (10 for Utah, as its robots.txt asks).

USAGE (from the repo root):  python3 replication/scripts/state/legiscan_missing_texts.py
"""

import collections
import csv
import html
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from page_furniture import ERROR_PAGE, cut_footer  # noqa: E402

DOCS = "replication/data/reference/legiscan_missing_texts.csv"
OUT = "legiscan_billtext_cache/official"
UA = "state-to-congress-legislators/1.0 (research dataset; https://github.com/ardis-zhong/state-to-congress-legislators)"
# where the bill itself starts on each site's page
START = {
    "WV": r"[HS]\.\s*B\.\s*\d+|(?:Senate|House) Bill No\.\s*\d+|(?:(?:HOUSE|SENATE) (?:CONCURRENT )?RESOLUTION|[HS]\. ?(?:C\. ?)?R\.) (?:NO\. ?)?\d+",
    "UT": r"[HS]\. ?(?:C\. ?R|B)\. ?\d+", "HI": r"HOUSE OF REPRESENTATIVES", "NH": r"SB 407", "NJ": r"(?:SENATE|ASSEMBLY), No\. \d+",
    "WA": r"SENATE RESOLUTION", "OH": r"As (?:Introduced|Offered|Adopted)", "LA": r"", "NE": r"",
}


def plain(s):
    s = re.sub(r"(?is)<(script|style|head)\b.*?</\1>|<!--.*?-->", "", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", s)
    t = re.sub(r"[ \t]+", " ", html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " "))
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def fetch(url, name, state):
    path = os.path.join(OUT, name)
    if not os.path.exists(path):
        time.sleep(10 if state == "UT" else 5)
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=90) as r:
            raw = r.read()
        with open(path, "wb") as f:
            f.write(raw)
    with open(path, "rb") as f:
        return f.read()


def decode(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def pdf_text(raw):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        return "\n".join(p.extract_text(x_tolerance=1.5) or "" for p in pdf.pages).strip()


def document(d):
    """The bill document's bytes: the page itself, or the version the bill's status page links to."""
    b, url, state = d["bill_id"], d["url"], d["bill_id"][:2]
    if state == "WV":
        page = decode(fetch(url, f"{b}.status.html", state))
        links = re.findall(r'href="(bills_text\.cfm\?billdoc=[^"]*)"', page, flags=re.I)
        link = next((x for k in ("intr", "org") for x in links if re.search(rf"%20{k}\.htm", x, re.I)), None)
        return fetch(urllib.parse.urljoin(url, html.unescape(link)), f"{b}.html", state) if link else b""
    if state == "OH":
        want = ("As Introduced", "As Offered") if d["version"] == "Introduced" else ("As Adopted",)
        v = next(v for v in json.loads(fetch(url, f"{b}.status.json", state)) if v["version"].startswith(want))
        kind = "download_html" if v.get("download_html") else "download"
        return fetch(urllib.parse.urljoin(url, v[kind]), f"{b}.{d['version']}.{'html' if kind.endswith('html') else 'pdf'}", state)
    return fetch(url, f"{b}.{'pdf' if url.endswith('.pdf') else 'html'}", state)


def one(d):
    state, _, number = d["bill_id"].split("-", 2)
    try:
        raw = document(d)
    except Exception as e:  # reported below; a rerun tries the bill again
        return d["bill_id"], "", f"not fetched: {e}"
    text = pdf_text(raw) if raw[:4] == b"%PDF" else plain(decode(raw))
    if state == "WV":
        text = text.split("Introduced Version", 1)[-1].split("Originating Version", 1)[-1]
    m = re.search(START[state], text)
    text = cut_footer(state, text[m.start():]).strip() if m else ""
    digits = re.sub(r"\D", "", number).lstrip("0")
    if len(text) < 250 or "#RESO_TEXT#" in text or ERROR_PAGE.search(text) \
            or not re.search(rf"(?<!\d)0*{digits}(?!\d)", text[:700]):
        return d["bill_id"], "", f"page does not hold the text: {' '.join(text.split())[:150]!r}"
    with open(os.path.join(OUT, f"{d['bill_id']}.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    return d["bill_id"], text, ""


def main():
    os.makedirs(OUT, exist_ok=True)
    sites = collections.defaultdict(list)
    with open(DOCS, newline="", encoding="utf-8") as f:
        for d in csv.DictReader(f):
            sites[urllib.parse.urlsplit(d["url"]).netloc].append(d)
    with ThreadPoolExecutor(len(sites)) as ex:
        done = [r for rs in ex.map(lambda ds: [one(d) for d in ds], sites.values()) for r in rs]
    for b, text, problem in done:
        print(f"{b}: " + (problem or f"{len(text):,} characters | {' '.join(text.split())[:130]}"))
    print(f"{sum(1 for x in done if x[1])} of {len(done)} texts in {OUT}")
    if any(x[2] for x in done):
        sys.exit(1)


if __name__ == "__main__":
    main()
