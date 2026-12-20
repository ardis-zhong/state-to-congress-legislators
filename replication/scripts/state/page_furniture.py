"""Website navigation that some legislatures' bill pages print after (or inside) the bill text, removed when Table 4 is
built (found 2026-12-19 from a gold-sample bill). Each pattern starts at the first words of the site's own footer and
runs to the end of the text, so nothing printed by the legislature as part of the bill is touched."""

import re

FOOTERS = {
    "WV": re.compile(r"\s*Bill Status\s*\|\s*Bill Tracking\s*\|.*\Z", re.S),
    "MN": re.compile(r"\s*\n\s*About the Legislature\s+Historical Information\s+Employment/Internships.*\Z", re.S),
    "FL": re.compile(r"\s*\n\s*General Help\s+Return to On-?line Sunshine Home Page.*\Z", re.S),   # 1995-1997 copies
    "ID": re.compile(r"\s*(?:-->\s*)?Who.s My Legislator\?.*\Z", re.S),
}
# Menus printed before the bill on the one Minnesota page LegiScan saved whole (MN-1770-HR8), up to the list of line
# numbers that ends them.
MN_HEADER = re.compile(r"\A.{0,200}?Skip to main content.*?Line numbers(?:\s+\d+\.\d+)+\s+(?=[A-Z])", re.S)
# Error pages that a site or LegiScan served in place of a document; validate_tables.py fails on any of them.
ERROR_PAGE = re.compile(
    r"only the pdf version of this document is available|document (?:is )?not (?:yet )?available|text is being revised|"
    r"your query could not be processed|requested document was not found|no (?:text file|resolution) found|"
    r"let us know that the text for|page you (?:requested|are looking for)|skip to (?:main content|navigation|footer)|"
    r"(?:404|403|500)\s+(?:not found|forbidden|internal server error)", re.I)
FOOTER_WORDS = re.compile(r"site map\s*\||webmaster@|terms of use\s*\||privacy statement\s*\||copyright ©|"
                          r"© 20\d\d|Email Updates & RSS", re.I)


def cut_footer(state, text):
    """The text without the site's own menus and footer; texts without them are returned unchanged."""
    if state in FOOTERS:
        text = FOOTERS[state].sub("", text)
    if state == "MN":
        text = MN_HEADER.sub("", text)
    if state == "SD":
        text = text.replace("-->", " ")     # ends of HTML comments left in nine 1997-98 texts
    return text
