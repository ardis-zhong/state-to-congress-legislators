#!/usr/bin/env python3
"""
Professional background before (or alongside) office, for Table 2's occupation column.

SOURCE: the member biographies extract_veterans.py already reads: every Congressional Directory
edition 1979-2026, plus the 2005 Biographical Directory for everyone who is in it.

METHOD (Ardis, 2026-12-29) -- keyword rules only, no model in the loop:
  1. Keep the biography itself (cut at the office listing) and split it into clauses at ";".
  2. Drop clauses that are not about the person's own work: education, family, religion, awards,
     memberships, board seats, caucuses, legislative committees, elections and offices held; and
     anything that began after the person entered Congress.
  3. A clause that names an occupation puts the person in that category. People can have several.
     A degree alone is not an occupation; admission to the bar or practising law counts as law.
  4. Reviewed corrections are in replication/data/reference/occupation_review.csv.

CATEGORIES: Law; Business; Education; Health; Agriculture; Journalism; Law enforcement/military
(a career: police, sheriff, firefighter, career or retired officer -- wartime or reserve service is in
the veteran column); Labor/trades; Science/engineering; Other (clergy, social work, nonprofit and
government staff, arts, sports). Business includes finance, insurance, real estate and consulting.
Economists and planners are in Science/engineering; lobbyists and pilots in Other.
"None stated" = biographies found, but they name no occupation. "Not found" = no biography.

OUTPUT: replication/data/processed/occupations_by_bioguide.csv
    bioguide_id, occupation (categories joined with "; "), editions_found, evidence
USAGE (from the repo root): python3 replication/scripts/population/extract_occupations.py
"""

import csv
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor

import biographical_directory
import extract_veterans as ev

OUT = "replication/data/processed/occupations_by_bioguide.csv"
BIODIR = "BIODIR-2005"
REVIEW = "replication/data/reference/occupation_review.csv"

# Where a biography stops: the office listing, the district description of the 1979-1995 editions, or
# (when two biographies ran together in the scan) the next district heading.
LISTING = re.compile(r"Office Listings|Congressional Office\b|https?://|\bChief of Staff\s?[.\u2014-]\s?[.\u2014-]|"
                     r"Administrative Assistant\s?[.\u2014-]\s?[.\u2014-]|Legislative Director\s?[.\u2014-]\s?[.\u2014-]|"
                     r"\b(?:FIRST|SECOND|THIRD|[A-Z]+(?:TH|ST|ND|RD)|AT LARGE)\s+(?:CONGRESSIONAL\s+)?DISTRICT\b|"
                     r"\bPopulation \((?:19|20)\d\d\)|\bZIP Codes?\b|\bCount(?:y|ies):\s")
TO_CONGRESS = re.compile(r"^(?:was |subsequently )?(?:elected|appointed)\b[^;]*\b(?:Congress|United States (?:Senate|House))", re.I)
NEVER_ELECTED = re.compile(r"unsuccessful|was not|candidate|nominat", re.I)
# Labels that open a run of clauses about something other than work, until the next label.
SKIP_RUN = re.compile(r"^\s*(religion|awards?\b[^:]{0,30}|honou?rs|organizations?|memberships?|members?|(sub)?committees?\b[^:]{0,20}|"
                      r"caucus(es)?|commissions?,? ?(and )?(caucuses)?|task ?forces?|married|spouse|family|child(ren)?|grandchildren|"
                      r"daughters?|sons?|honorary degrees|election history|elected|military (service|awards)[^:]{0,20}|"
                      r"(past|former) memberships?|publications?|community service|civic[^:]{0,20}|leadership|affiliations?|"
                      r"boards?[^:]{0,20})\s*:", re.I)
LABEL = re.compile(r"^\s*[a-z][a-z /&,']{2,40}:", re.I)
WORK_LABEL = re.compile(r"^\s*(professional( history| experience| background| career)?|professions?|employment|previous occupations?|"
                        r"occupations?|careers?|business|public service|work experience)\s*:\s*", re.I)
# Clauses that are not about the person's own paid work.
NOT_WORK = re.compile(
    r"\b(married|spouse|wife|husband|widow(er)?|son of|daughter of|daughters|parents?|father|mother|brother|grew up|"
    r"children|awards?|awarded|recipient|honou?r(ed|ary|s|ee)?|medal|citation|hall of fame|named one|named to|"
    r"(legislator|man|woman|person|citizen|teacher|farmer|lawyer|nurse|broker) of the year|"
    r"caucus|elected|reelected|re-elected|election|candidate|nominee|delegate|"
    r"committees?|subcommittees?|task force|ranking member|whip|"
    r"members?hips?|conference of state legislat\w+|legislative exchange|"
    r"alumni|fraternity|sorority|student (body|government|council)|school board|board of (education|directors|trustees|regents|"
    r"governors|visitors|supervisors|commissioners)|trustees?|board members?|advisory (board|council|committee)|jaycees|"
    r"chambers? of commerce|farm bureau|rotary|kiwanis|lions club|elks|masonic|american legion|future farmers|"
    r"volunteer|intern|attended|studied|major(ed)? in|scholarship|"
    # "MA" and "MS" without periods are states, not degrees
    r"b\.\s?[as]\b|b[as](?=,)|m\.\s?[as]\b|ph\.?\s?d|j\.\s?d|ll\.\s?[bdm]|m\.\s?b\.\s?a|m\.\s?p\.\s?[ahp]|m\.\s?ed|ed\.\s?[bdm]|"
    r"bachelor\w*|master'?s|degrees?|diploma|secretary of state|lieutenant governor|state treasurer|state auditor|county executive|"
    r"(bar|teachers'?|education|medical|dental|nurses'?|realtors'?|farmers'?|cattle\w*'?s?|bankers'?|lawyers'?|sheriffs'?|"
    r"press|publishers'?|growers'?|broadcasters'?|manufacturers'?|builders'?|police|engineers'?|contractors'?|dealers'?|"
    r"agents'?|accountants'?|insurance|business|trade|retail\w*) (association|federation|society|institute|council|guild)|"
    r"law (review|quarterly|journal)|corps? of engineers|engineer \w* ?battalion|air force engineers|merchant marine)(?![a-z])", re.I)
# A legislature named in a clause means an office held, unless the clause is about working for one
OFFICE = re.compile(r"\b(state|u\.?\s?s\.?|united states) (senator|representative|senate|house|legislature)|house of representatives", re.I)
STAFF = re.compile(r"\b(assistant|aide|staff\w*|director|advis[eo]r|clerk|analyst|counsel|attorney|manager|worked (for|in|with))\b", re.I)
# "school" clauses about being a pupil, but not about working in one
PUPIL = re.compile(r"\b(graduat(ed|e)|educated|attended)\b", re.I)
WORKED = re.compile(r"\b(taught|teacher|professor|practi[cs]ed|instructor|lecturer|worked)\b", re.I)
MEMBER_OF = re.compile(r"^\s*(and )?(is an? |was an? )?(life |charter |honorary |former |past |active |founding |also )*"
                       r"(members?|trustee|board|chairman of the board of trustees|affiliations?)\b(?! of (the )?(law firm|faculty|firm|bar))"
                       r"(?!\s*(,|of the|of) (faculty|firm|law))", re.I)
BAR = re.compile(r"\badmitted to (the )?[^;]{0,90}?\b(bars?|practice)\b|\bmember of the bar\b|\bpracti[cs]\w*\b[^;]{0,30}\blaw\b", re.I)
RELATIVE = re.compile(r"married|spouse|husband|wife|son of|daughter|association|award|father|mother", re.I)
# Words that look like an occupation but are part of a name.
SCRUB = re.compile(r"Small Business\b(?! (?:owner|man|woman|person))(?: Administration)?|(?:School|College) of (?:Business|Law|Education|Medicine|Nursing)[\w ]*|"
                   r"business (?:administration|management|law|association|school)|Marine Corps|(?:Law Enforcement|Criminal Justice|Peace) (?:Officers?|and)[\w ]*|"
                   r"Farmers? (?:Insurance|Home Administration)|Farmer[ -]Labor|Judge Advocate General'?s? (?:School|Corps)|"
                   r"(?:infantry|headquarters|rifle|tank|artillery) company|company commander|Legal Services (?:Corporation|board)", re.I)
LAW_FIRM = re.compile(r"\blaw\b|\battorneys?\b|\bcounsel\b", re.I)
RESERVE = re.compile(r"reserves?\b|\busar\b|national guard|intelligence corps", re.I)
HEALTH_WORD = re.compile(r"physician|medicine|medical|dentist|optomet|psycholog|veterin|surgeon|obstet|pediatr|nurs|chiropract", re.I)
ORG = (r"(company|companies|co\.|corporation|corp\.?|inc\.?|incorporated|llc|l\.l\.c|ltd|banks?|bancorp|bancshares|enterprises|industries|"
       r"firm|stores?|motors|hotels?|restaurants?|associates|properties|homes|partners|group|realty|systems|technologies|agency|"
       r"insurance|electronics|foods?|oil|steel|motor express|savings (?:&|and) loan|motor company|co(?=,|$)|distributing|advertising|publishing|communications|die cast|supply|merrill lynch|ubs|pricewaterhousecoopers|services|consult\w+)(?=\W|$)")

RULES = {
    "Law": r"\battorneys?\b(?! general of the united)|\blawyers?\b|\bpracti[cs]\w*\b[^;]{0,30}\blaw\b|\blaw (practice|firm|offices?|partner|clerk)\b|"
           r"\b(general|private|solo) (law )?practice\b|\bprosecut(or|ing)\b|\bpublic defender\b|\b(circuit|district|county|municipal|superior|"
           r"probate|juvenile|city|state|family|court|criminal|administrative law|magistrate|appellate|supreme|trial|police|pro tem\w*|associate)[^;]{0,25}\bjudge\b|"
           r"^\s*(former |served as )?judge\b|\bcounsel\b|\bsolicitor\b|\blitigator\b|\bmagistrate\b|\badmitted to [^;]{0,90}\bbars?\b|"
           r"\blegal aid\b|\badmitted to practice\b|\bmember of the bar\b|\bjudge advocate\b|\bparalegal\b",
    "Business": r"\bbusiness ?(man|woman|person|men|people|owner|executive|consultant|manager|career|development|leader|founder)\b|"
                r"\b(self-employed|own(s|ed|er)?|proprietor|partner|operat(or|es|ed)|small|family|private|president|co-?owner|manage[rd]?|engaged|entered|started|founded)\b[^;]{0,60}\bbusiness(es)?\b|"
                r"\b(co-?owner|proprietor|entrepreneur|merchant|industrialist|manufacturer|contractor|retailer|"
                r"home ?builder|builder|real estate|real-estate|realtors?|realty|stockbroker|banker|investor|financier|(certified public )?accountants?|"
                r"insurance (agent|agency|executive|broker|business|sales\w*|underwriter|company|industry|adjuster|consultant)|"
                r"salesman|saleswoman|salesperson|sales (manager|representative|executive|director)|restaurateur|"
                r"auto(mobile|motive)? dealer\w*|funeral director|mortician|financial (advisor|adviser|planner|analyst|consultant)|"
                r"venture capital\w*|public relations|management consultant|grocer|jeweler|florist|auctioneer|underwriter)\b|\bc\.?\s?p\.?\s?a\b|"
                r"^\s*(former |past |independent )*(co-?)?(owner|founder and owner)\b(?![^;]{0,40}\b(farm|ranch|orchard|vineyard|newspaper|independent news|academy|school))|"
                r"\b(investment|stock|customs|mortgage) broker\b|\bbond trader\b|\b(technology|media|industry|retail|bank|insurance|oil) (executive|officer)\b|"
                r"^\s*(former )?(insurance|banking|sales|marketing|business|consultant|consulting|developer|accounting|advertising|broker|businesses|executive|finance)\b\s*(,|$|and )|"
                r"\b(investment|marketing|advertising|banking|telecommunications|corporate|sales|hotel|restaurant|purchasing|account|brokerage|real estate) "
                r"(adviser|advisor|banker|banking|manager|management|executive|director|consultant|firm|company|representative|specialist|business|career|operator|owner|coordinator|developer|industry)\b|"
                r"\bconsult(ant|ing)\b|\b(land|property|real estate|commercial|residential) developer\b|"
                r"\b(president|vice[- ]president|ceo|chief executive|chief (financial|operating) officer|partner|manager|supervisor|"
                r"executive|founder|co-?founder|founded|co-?founded|chairman|chairman of the board|treasurer|controller|director of [a-z ]{3,40}|employed|employee|worked (for|at|with|in)|with|operator|operated|operates|"
                r"owner|owned|owns|started|established|opened|associate|analyst|coordinator|representative)\b[^;]{0,60}\b" + ORG,
    "Education": r"\bteachers?\b|\btaught\b|\bteaching\b|\bprofessors?\b|\beducator\b|\binstructor\b|\blecturer\b|\bprincipal\b(?! (author|sponsor|chief|of the firm))|"
                 r"\bsuperintendent of (public )?(schools|education|instruction)\b|\bschool (superintendent|administrator|counselor|psychologist|librarian|nurse)\b|\beducational administrator\b|"
                 r"\bfaculty\b|\b(college|university|community college) (president|administrator|dean|chancellor)\b|\bguidance counselor\b|\bcareer counselor\b|"
                 r"\b(president|dean|provost|chancellor|vice president|administrator|coach|director|assistant director|assistant dean|staff|counselor)\b[^;]{0,60}\b(university|college)\b|\b(football|basketball|wrestling|track|baseball|assistant) coach\b",
    "Health": r"\bphysicians?\b|\bnurses?\b|\bdentist(ry)?\b|\bsurgeon\b|\bpharmacist\b|\bveterinarian\b|\boptometrist\b|\bmedical doctor\b|\bdoctor of medicine\b|"
              r"(?<!school )\bpsychologist\b|\bpsychiatrist\b|\bophthalmolog\w+\b|\bgastroenterologist\b|\boncologist\b|\bveterinary clinic\b|\bobstetrician\b|\bpediatrician\b|\banesthesiologist\b|\bchiropractor\b|\bpracti[cs]\w* [^;]{0,12}medicine\b|\burolog\w+\b|"
              r"\bmedical practice\b|\bmidwife\b|\bparamedic\b|\bhospital administrator\b|\bemergency medical technician\b|"
              r"\bhealth ?care (executive|administrator|professional|worker)\b|\b(speech|physical|respiratory|occupational) therapist\b|\bpharmacy owner\b",
    "Agriculture": r"\bfarmers?\b|\branchers?\b|\bfarming\b|\branching\b|\bcattlem[ae]n\b|\bdairym[ae]n\b|\bengaged in agricultur\w+\b|\bnursery operator\b|\borchardist\b|"
                   r"\b(owns|owned|owner|co-owner|operates?|operated|operator|operating|manage[sd]?|manager|partner|worked on|raised?|engaged in|president)\b[^;]{0,50}\b(farms?|ranch|orchards?|dairy|vineyard|cattle|grove|livestock)\b|"
                   r"\b(citrus|fruit|tobacco|rice|cotton|peanut|wheat|almond|tree|hog|poultry) (grower|farmer|farm|producer)\b|\bagribusiness(man)?\b|\bagricultur(al|e) (business|interests|economist|producer|extension|loan)\b|\bnurserym[ae]n\b|\bviticultur\w+|\bvintner\b|\bgrower\b",
    "Journalism": r"\bjournalists?\b|\b(news|newspaper|television|tv|radio|political|legal) (and \w+ )?(reporter|correspondent)\b|^\s*(former )?(reporter|editor|publisher|broadcaster|columnist)\b|\bnews(paperman|caster|man| anchor| director)\b|"
                  r"\b(newspaper|news|managing|city|associate|sports|magazine) (editor|publisher|columnist|owner|business)\b|\beditor and publisher\b|\bowner and publisher\b|\bpublisher (of|and)\b|\bcolumnist\b|\bbroadcasting stations?\b|\bbroadcaster\b|\bbroadcast (journalist|executive)\b|"
                  r"\b(radio|television|tv|talk)[- ](and (television|radio) )?(show )?(host|announcer|commentator|personality|producer|anchor|journalist|news\w*|broadcaster|station (owner|manager))\b|\bcommentator\b|\breporter,|"
                  r"\b(owner|co-owner|director|manager|president|announcer)\b[^;]{0,60}\b(radio station|television station|broadcasting|newspapers?)\b",
    "Law enforcement/military": r"\bpolice (officer|chief|detective|captain|sergeant|lieutenant)\b|\bpolicem[ae]n\b|\bpatrolman\b|\bchief of police\b|\bdetective\b|^(?!.{0,90}\bassociation).{0,60}\b(deputy )?sheriff('s (deputy|office))?\b|\bstate trooper\b|"
                                r"\bfire ?(fighter|man|chief)\b|\b(special|fbi|secret service|dea) agent\b|\b(cia|central intelligence agency)\b[^;]{0,20}(officer|agent|analyst)?\b|\bcorrection(s|al) officer\b|\bprobation (officer|department)\b|"
                                r"\blaw enforcement\b|\bborder patrol\b|\bcareer (military|army|navy|air force|marine|officer)\b|^\s*military\s*$|"
                                r"\bretired\b[^;]{0,50}\b(army|navy|air force|marine corps|usaf|usn|usa|usmc|commander|colonel|captain)\b|\b(army|navy|air force|marine corps)\b[^;]{0,25}\(?retired\b|\bended career with rank\b|\b9-1-1 dispatcher\b",
    "Labor/trades": r"\bunion (organizer|representative|official|leader|president|business)\b|\blabor (organizer|leader|representative|official)\b|\belectrician\b|\bcarpenter\b|\bplumber\b|\b(iron|steel|auto|factory|mill|assembly|construction|sheet metal|postal|dock|railroad|warehouse|line) ?worker\b|"
                    r"\btruck ?driver\b|\bbus driver\b|\bmachinist\b|\bmechanic\b|\blongshorem[ae]n\b|\bcoal miner\b|\bbricklayer\b|\bpipefitter\b|\bwelder\b|\bbusiness agent\b|\b(house|worked as) ?painter\b|\blogger\b|\btool and die\b|\bletter carrier\b|\blocal \d{2,4}\b|"
                    r"\btelephone operator\b|\bdam tender\b|\bbrotherhood of\b|\b(united|international|american) [^;]{0,30}\b(workers|teamsters|nurses|employees)\b",
    "Science/engineering": r"\bengineers?\b|\bscientist\b|\bchemist\b|\bphysicist\b|\bbiologist\b|\bgeologist\b|\barchitect\b|\bengineering (firm|consultant|company|manager)\b|\b(software|computer) (engineer|programmer|developer|analyst|consultant)\b|\bprogrammer\b|\bsystems analyst\b|\bresearch(er| scientist| chemist| physicist)\b|\bforester\b|\bsurveyor\b|\bmathematician\b|\bstatistician\b|\btechnologist\b|\b(urban|city|regional) planner\b|\bastronaut\b|\beconomist\b",
    "Other": r"\bexecutive director\b|\bexecutive secretary to\b|\b(minister|pastor|clergyman|ordained|priest|rabbi|missionary)\b|\bsocial work(er)?\b|\bcommunity (organizer|activist)\b|\benvironmental activist\b|\bcase ?worker\b|\blobbyist\b|\b(private|professional|citizen) advocate\b|\bgovernment (affairs|relations)\b|"
             r"\b(executive )?director\b[^;]{0,90}\b(foundation|association|coalition|center|council|nonprofit|non-profit|commission|department|office|division|alliance|league|project|program|agency|administration|institute|party|authority|system|conference|ywca|ymca|health care)\b|"
             r"\bnon-?profit\b|\bphilanthropy\b|\bmajor gifts\b|\bdevelopment (director|officer)\b|\b(legislative|congressional|staff|administrative|special|executive|field|policy|research|personal|senior|legal) (assistant|aide|advisor|adviser|analyst|staff)\b|\baide to\b|\bassistant to\b|\bchief of staff\b|"
             r"\bstaff(er)?( member)?,|\bstaff (member|of|for|director)\b|^\s*staff\b|\b(district|legislative|political|campaign|policy|field) (director|representative|manager|staff\w*)\b|\b(city|town|county) (manager|administrator)\b|\b(program|planning|budget|policy|management) (and \w+ )?analyst\b|\bhousing officer\b|\bbureau chief\b|\bassistant commissioner\b|"
             r"^\s*(former )?(author|artist|musician|actor|actress|entertainer|writer|homemaker)\s*(and \w+)?$|\bprofessional (musician|football|basketball|baseball|hockey|athlete|pilot|golfer)\b|\b(airline|commercial) pilot\b|\bcivil servant\b|\bforeign service\b|\bhistorian\b|\bpublic administrator\b|\bpeace corps\b|\bcustomer service\b",
}
RULES = {k: re.compile(v, re.I) for k, v in RULES.items()}
SPECIAL_AG = re.compile(r"assistant (state )?attorney|attorney general|staff attorney|judge advocate|legal advis", re.I)
ENTRY = {}   # bioguide_id -> year first in Congress
WORDS = {}   # every word of the biographies that is not split by a hyphen -> count


def join_hyphens(text):
    """Undo line-end hyphens left by the printed editions ("orchard-ist"), when the joined word exists elsewhere."""
    return re.sub(r"\b([A-Za-z]{2,})- ?([a-z]{2,})\b",
                  lambda m: m.group(1) + m.group(2) if WORDS.get((m.group(1) + m.group(2)).lower(), 0) >= 3 else m.group(0), text)


def clauses(bio, entry=9999, chronological=False):
    """The clauses about the person's own work before Congress."""
    text = re.sub(r"\[\[?Page[^\]]*\]\]?|\b\d+ (Biographical )?Congressional Directory [A-Z ]{4,}|\b[A-Z ]{4,} Biographical(?: \d+)?\b", " ", bio)
    cut = LISTING.search(text, 60)
    text = text.replace("\u2019", "'")
    text = join_hyphens(text[:cut.start()] if cut else text)
    m = re.search(r";", text)
    text = text[m.start() + 1:] if m else text   # the heading and birthplace
    skipping = False
    for raw in re.split(r";|(?<=[a-z]{4})\.\s+(?=[A-Z])", text):
        clause = re.sub(r"\s+", " ", raw).strip(" .,")
        if chronological and TO_CONGRESS.search(clause) and not NEVER_ELECTED.search(clause):
            return   # the 2005 volume tells a life in order: what follows is Congress and after
        if WORK_LABEL.match(clause):
            skipping, clause = False, WORK_LABEL.sub("", clause)
        elif SKIP_RUN.match(clause):
            skipping = True
        elif LABEL.match(clause):
            skipping = False
        if skipping or len(clause) < 4 or MEMBER_OF.match(clause):
            continue
        years = [int(y) for y in re.findall(r"\b(1[89]\d\d|20\d\d)\b", clause)]
        if years and min(years) >= entry:
            continue
        yield clause


def occupations(bio, entry=9999, chronological=False):
    """{category: first clause that names it}."""
    out = {}
    for clause in clauses(bio, entry, chronological):
        text = SCRUB.sub(" ", clause)
        bar = BAR.search(clause) and not RELATIVE.search(clause)
        not_work = NOT_WORK.search(clause) or (OFFICE.search(clause) and not STAFF.search(clause)) or (PUPIL.search(clause) and not WORKED.search(clause))
        for cat, rule in RULES.items():
            if cat in out or (not_work and not (cat == "Law" and bar)) or not rule.search(text):
                continue
            if cat == "Business" and LAW_FIRM.search(text) and not re.search(r"business|real ?estate|insurance|bank", text, re.I):
                continue   # a partner in a law firm is a lawyer
            if cat == "Law" and HEALTH_WORD.search(clause) and not re.search(r"attorney|lawyer|\blaw\b|\bbar\b", text, re.I):
                continue   # a doctor's private practice
            if cat == "Other" and SPECIAL_AG.search(clause):
                continue
            if cat == "Law enforcement/military" and RESERVE.search(clause) and not re.search(r"police|sheriff|agent|fire", clause, re.I):
                continue
            out[cat] = clause[:220]
    return out


def edition_bios(fname):
    people = [p for f in ev.LEGISLATOR_FILES for p in json.load(open(f, encoding="utf-8"))]
    edition = fname.rsplit(".", 1)[0]
    c = ev.congress_of(edition)
    start, end = f"{1787 + 2 * c}-01-03", f"{1789 + 2 * c}-01-03"
    serving = {}
    for p in people:
        for t in p["terms"]:
            if t["start"] < end and t["end"] > start:
                serving.setdefault(t["state"], {})[p["id"]["bioguide"]] = p
    path = os.path.join(ev.CACHE_DIR, fname)
    bios = ev.bios_from_zip(path, serving) if fname.endswith(".zip") else ev.bios_from_txt(path, serving)
    return [(edition, bg, bio) for bg, bio in bios]


def all_bios(population):
    editions = sorted(f for f in os.listdir(ev.CACHE_DIR) if f.startswith("CDIR-") and f.endswith((".txt", ".zip")))
    with ProcessPoolExecutor(3) as pool:
        bios = [b for part in pool.map(edition_bios, editions) for b in part if b[1] in population]
    people = [p for f in ev.LEGISLATOR_FILES for p in json.load(open(f, encoding="utf-8"))]
    bios += [(BIODIR, bg, bio) for bg, bio in
             biographical_directory.match_biographies(people, set(population)).items()]
    return bios


def main():
    with open(ev.PERSON_LEVEL, newline="", encoding="utf-8") as f:
        population = [r["BioguideId"] for r in csv.DictReader(f)]
    review = {}
    if os.path.exists(REVIEW):
        with open(REVIEW, newline="", encoding="utf-8") as f:
            review = {r["bioguide_id"]: r for r in csv.DictReader(f)}
    save(population, all_bios(set(population)), review, OUT)


def save(population, bios, review, out):
    found = {bg: [] for bg in population}
    for edition, bg, bio in bios:
        found[bg].append((edition, bio))
        for word in re.findall(r"(?<![-\w])[A-Za-z]{4,}(?![-\w])", bio):
            WORDS[word.lower()] = WORDS.get(word.lower(), 0) + 1
    for path in ev.LEGISLATOR_FILES:
        for p in json.load(open(path, encoding="utf-8")):
            ENTRY[p["id"]["bioguide"]] = min(int(t["start"][:4]) for t in p["terms"])
    counts = {}
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["bioguide_id", "occupation", "editions_found", "evidence"])
        for bg in population:
            cats = {}
            for edition, bio in found[bg]:
                for cat, clause in occupations(bio, ENTRY[bg], edition == BIODIR).items():
                    cats.setdefault(cat, f"{clause} ({edition})")
            if bg in review:
                for c in filter(None, review[bg]["remove"].split("; ")):
                    if cats.pop(c, None) is None:
                        print("review file removes a category the rules no longer give:", bg, c)
                for c in filter(None, review[bg]["add"].split("; ")):
                    cats[c] = "reviewed: " + review[bg]["reason"]
            names = [c for c in RULES if c in cats]
            value = "; ".join(names) or ("None stated" if found[bg] else "Not found")
            for c in names or [value]:
                counts[c] = counts.get(c, 0) + 1
            w.writerow([bg, value, len(found[bg]), " | ".join(f"{c}: {cats[c]}" for c in names)])
    print(counts)


if __name__ == "__main__":
    main()
