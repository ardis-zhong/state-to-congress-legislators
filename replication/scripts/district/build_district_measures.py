#!/usr/bin/env python3
"""
House district size and socioeconomic measures by Congress, for Table 8.

CongressData combines several sources whose district columns can't be used as they are
(checked 2026-12-29): Hunt's rows for years ending in 1 describe the NEXT decade's districts,
its 2015 median income is not income, its 1993 and 1995 urban shares are about ten points too low
everywhere, some states' districts don't add up to the state's land area, and no source follows a map redrawn mid-decade.
So each measure comes from the source that passed the checks, and one rule applies throughout:

    A value is used only if it was measured on the same district map the member served under.
    Otherwise the cell is blank.

Maps: a new one after each census (93rd, 98th, 103rd, 108th, 113th, 118th Congress) plus the
mid-decade redraws in replication/data/reference/mid_decade_district_maps.csv.

MEASURES (source, and the Congress whose map it was measured on):
    population    Hunt 93rd-108th (the 1990 census for the whole of the 103rd-107th; the 2005 ACS for the
                  108th); ACS 1-year estimates 109th-117th (Hunt for one-district states)
    land_sqmi, pct_urban    Hunt (one value per decade: 93rd, 99th, 103rd, 109th, 113th maps).
                  land_sqmi is blank for a state and decade whose districts miss the state's land
                  area by more than 4%; pct_urban in the 1990s is the 1997 value.
    median_income (household, dollars of income_year)
                  Foster-Molina 98th-108th; ACS 109th-117th (Foster-Molina for one-district states)
    pct_bachelors (bachelor's degree or higher, adults 25+)
                  Foster-Molina 93rd-113th; Hunt 114th-117th (his 114th values follow the 115th map)
    pct_black     Hunt 93rd-97th; Foster-Molina 98th-108th; ACS 109th-117th
    pct_white (any ethnicity), pct_hispanic    Foster-Molina 98th-108th; ACS 109th-117th
The 117th Congress uses the 2019 values (116th), because the source has no 2021 ACS.
The 1970 census maps of CA, NY and TX were redrawn for the 94th and the sources disagree on which
map they measured, so those states are blank for the 93rd-97th.

INPUT:  congressdata_cache/congressdata_district.csv (extract_congressdata.R)
OUTPUT: replication/data/processed/district_measures.csv
USAGE (from the repo root): python3 replication/scripts/district/build_district_measures.py
"""

import csv
from statistics import median

import pandas as pd

IN = "congressdata_cache/congressdata_district.csv"
MAPS = "replication/data/reference/mid_decade_district_maps.csv"
OUT = "replication/data/processed/district_measures.csv"
DECADE_MAPS = [93, 98, 103, 108, 113, 118]
UNKNOWN_1970S = {"CA", "NY", "TX"}
LAST = 117
MEASURES = ["population", "land_sqmi", "pct_urban", "median_income", "income_year", "pct_bachelors",
            "pct_white", "pct_black", "pct_hispanic"]

with open(MAPS, newline="", encoding="utf-8") as f:
    REDRAWN = {}
    for r in csv.DictReader(f):
        REDRAWN.setdefault(r["state"], []).append(int(r["first_congress"]))


def map_of(state, congress):
    """First Congress that used the district map in force in this Congress."""
    return max(c for c in DECADE_MAPS + REDRAWN.get(state, []) if c <= congress)


def decade_of(congress):
    return max(c for c in DECADE_MAPS if c <= congress)


def year(congress):
    return 1787 + 2 * congress


# Congress whose map each source measured, by decade
# (his 2000s values are the 2005 ACS, on the map used from the 109th: Texas 17 is the Waco district)
HUNT_MAP = {93: 93, 98: 99, 103: 103, 108: 109, 113: 113}


def foster_map(congress):
    return {93: 93, 98: 98 if congress == 98 else 99, 103: 106}.get(decade_of(congress),
                                                                 109 if congress == 108 else congress)


def income_year(congress, source):
    if source == "ACS":
        return year(min(congress, 116))
    # Foster-Molina: the 1980 and 2000 censuses, then ACS years found by matching her values exactly
    return {98: 1979, 103: 1999}.get(decade_of(congress)) or {108: 2006, 109: 2006, 110: 2008, 111: 2010}.get(
        congress, year(congress))


class Source:
    def __init__(self):
        d = pd.read_csv(IN, dtype={"st": str})
        d = d[d.year % 2 == 1].copy()
        d["cd"] = d.district_number.where(d.district_number != 0, 1)  # at-large = 1
        self.v = {}
        for col in d.columns[4:-1]:
            t = d[["st", "cd", "year", col]].dropna()
            t = t[t[col] > 0]
            # several members in one district-year (special elections) carry the same value
            for r in t.groupby(["st", "cd", "year"])[col].median().items():
                self.v[(col, r[0][0], int(r[0][1]), int(r[0][2]))] = r[1]

    def get(self, col, state, cd, congress):
        return self.v.get((col, state, cd, year(congress)))

    def decade(self, col, state, cd, congress, among=None):
        """Hunt's one-value-per-decade columns: the nearest Congress of the same decade. Years ending
        in 1 (the last Congress of a decade) are never read: they describe the next map."""
        first = decade_of(congress)
        for c in sorted(among or range(first, first + 4), key=lambda c: (abs(c - congress), c)):
            x = self.get(col, state, cd, c)
            if x is not None:
                return x


def measures(s, state, cd, congress, one_district):
    out = dict.fromkeys(MEASURES)
    dec = decade_of(congress)
    here = map_of(state, congress)
    unknown = dec == 93 and state in UNKNOWN_1970S
    hunt_ok = one_district or (not unknown and map_of(state, HUNT_MAP[dec]) == here)
    foster_ok = one_district or (not unknown and map_of(state, foster_map(congress)) == here)
    acs = min(congress, 116)
    acs_ok = congress >= 109 and (one_district or map_of(state, acs) == here)

    def hunt(col, at=congress):
        return s.decade(col, state, cd, at) if hunt_ok else None

    def foster(col, last=113):
        return s.get(col, state, cd, congress) if foster_ok and congress <= last else None

    def survey(col, scale=1):
        x = s.get(col, state, cd, acs) if acs_ok else None
        return None if x is None else x * scale

    def census_1990():
        """Hunt's 1993 and 1995 rows are the 1990 census; later rows are scaled by state growth, for some
        districts only. Districts drawn from one census are nearly equal, so a district more than 2% from
        its state's median is an error, and a state where most are is blanked."""
        first = here
        if first > 104:
            return None
        pops = [x for x in (s.get("cd_total_pop", state, d, first) for d in range(1, 60)) if x]
        x = s.get("cd_total_pop", state, cd, first)
        mid = median(pops) if pops else 0
        off = [abs(p / mid - 1) > 0.02 for p in pops]
        return x if x and abs(x / mid - 1) <= 0.02 and sum(off) <= len(off) / 2 else None

    out["land_sqmi"] = hunt("cd_land_area", HUNT_MAP[dec])
    if dec == 103:  # 1993 and 1995 are wrong; the 1997 value counts only where the map was still the 103rd's
        if one_district or (hunt_ok and map_of(state, 105) == here):
            out["pct_urban"] = s.decade("cd_pct_urban", state, cd, 105, among=[105, 106])
    else:
        out["pct_urban"] = hunt("cd_pct_urban", HUNT_MAP[dec])
    if out["pct_urban"] is not None:
        out["pct_urban"] *= 100
    out["population"] = survey("totalpop") if congress >= 109 else hunt("cd_total_pop")
    if dec == 103 and not one_district:
        out["population"] = census_1990()
    if out["population"] is None and one_district:
        out["population"] = hunt("cd_total_pop")
    if congress >= 109:
        out["median_income"] = survey("median_houseincome")
        out["income_year"] = income_year(congress, "ACS")
    if out["median_income"] is None and congress >= 98 and (congress <= 108 or one_district):
        out["median_income"] = foster("medianIncome_foster")
        out["income_year"] = income_year(congress, "Foster")
    if out["median_income"] is None:
        out["income_year"] = None
    out["pct_bachelors"] = foster("prcntBA_foster")
    if congress >= 114:
        # the 114th's values were measured on the 115th's map (FL and NC jump by up to 16 points otherwise)
        ok = acs_ok and (one_district or congress != 114 or map_of(state, 115) == here)
        x = s.get("cd_pct_educ_undergrad", state, cd, acs) if ok else None
        out["pct_bachelors"] = None if x is None else x * 100
    for name, f_col, a_col in (("pct_white", "prcntWhiteAll_foster", "percent_white_pop"),
                               ("pct_black", "prcntBlack_foster", "percent_black_pop"),
                               ("pct_hispanic", "prcntHisp_foster", "percent_hispanic")):
        if congress >= 109:
            out[name] = survey(a_col, 100)
        if out[name] is None and congress >= 98 and (congress <= 108 or one_district):
            out[name] = foster(f_col)
    if dec == 93:
        x = hunt("cd_pct_race_black")
        out["pct_black"] = None if x is None else x * 100
    return out


def check_land(df, size):
    """Districts must add up to the state's land area (the median over decades). One-district states
    get that median; other states with a total more than 4% off are blanked for the decade."""
    dec = df.congress.map(decade_of)
    one = df.assign(dec=dec).dropna(subset=["land_sqmi"]).drop_duplicates(["state", "dec", "district"])
    total = one.groupby(["state", "dec"]).land_sqmi.agg(["sum", "size"]).reset_index()
    total["full"] = [size[(r.state, r.dec)] == r["size"] for _, r in total.iterrows()]
    area = total[total.full].groupby("state")["sum"].median()
    for r in total.itertuples():
        here = (df.state == r.state) & (dec == r.dec)
        if r.state not in area.index:
            print(f"  land total not checkable: {r.state}")
        elif size[(r.state, r.dec)] == 1:
            df.loc[here & df.land_sqmi.notna(), "land_sqmi"] = area[r.state]
        elif (r.full and abs(r.sum / area[r.state] - 1) > 0.04) or r.sum > 1.04 * area[r.state]:
            print(f"  land area blanked: {r.state}, map of Congress {r.dec} ({r.sum / area[r.state]:.0%} of the state)")
            df.loc[here, "land_sqmi"] = None
    return df


def main():
    s = Source()
    districts = {}
    for col, st, cd, y in s.v:
        districts.setdefault((st, (y - 1787) // 2), set()).add(cd)
    # number of districts per state and decade (rows for years ending in 1 belong to the next map)
    size = {}
    for (st, c), cds in districts.items():
        if c != decade_of(c) + 4:
            size[(st, decade_of(c))] = max(size.get((st, decade_of(c)), 0), max(cds))
    rows = []
    for (st, dec), n in sorted(size.items()):
        for c in range(dec, min(dec + 4, LAST) + 1):
            for cd in range(1, n + 1):
                m = measures(s, st, cd, c, n == 1)
                if any(v is not None for v in m.values()):
                    rows.append([c, st, cd] + [m[k] for k in MEASURES])
    df = pd.DataFrame(rows, columns=["congress", "state", "district"] + MEASURES)
    for k, d in (("population", 0), ("median_income", 0), ("land_sqmi", 1), ("income_year", 0)):
        df[k] = df[k].astype(float).round(d)
    for k in ("pct_urban", "pct_bachelors", "pct_white", "pct_black", "pct_hispanic"):
        df[k] = df[k].astype(float).round(1)
    df = check_land(df, size)
    df = df.sort_values(["congress", "state", "district"])
    df.to_csv(OUT, index=False)
    print(len(df), "district-Congresses;", df[MEASURES].notna().sum().to_dict())


if __name__ == "__main__":
    main()
