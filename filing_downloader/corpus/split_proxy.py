"""
Proxy (DEF 14A) splitting: everything on pay and ownership, and nothing else.

Proxies have no standard item numbers, so sections are found by their bold
headings. A topic is kept in full, never cut to a length. Meeting logistics,
director biographies, most board and committee descriptions and the auditor
vote are dropped.

Headings vary, so the tables that matter most are also recognised by their
column titles. One under a heading we do not know is still kept, and when no
such table is recognised the first file says so in a warning.
"""

import re
from collections import Counter

from .common import write_section, write_whole_filing
from .split_10k import _base_fields

# The files a proxy can produce, and how the index describes each.
SECTION_TITLES = {
    "CDA": "Compensation discussion and analysis",
    "SummaryComp": "Executive pay: tables, agreements, policies, say-on-pay",
    "PayVersusPerformance": "Pay versus performance",
    "DirectorComp": "Director pay",
    "EquityPlans": "Equity plans: proposals, dilution, shares available",
    "Ownership": "Share ownership: holders, insiders, guidelines",
    "RelatedParty": "Related party transactions",
    "PlanText": "Full legal text of appended pay plans",
}
EXEC_PAY = ("CDA", "SummaryComp", "PayVersusPerformance")
ALL_PAY = EXEC_PAY + ("DirectorComp", "EquityPlans")


def _any(*patterns):
    return re.compile("|".join(patterns), re.I)


# Headings that start a topic wherever they appear. First match wins.
MAIN_TOPICS = [
    ("CDA", _any(r"compensation\s+discussion\s+(and|&)\s+analysis")),
    ("PayVersusPerformance", _any(r"pay[\s-]+(versus|vs\.?)[\s-]+performance")),
    ("SummaryComp", _any(r"summary\s+compensation\s+table")),
    ("SummaryComp", _any(r"executive\s+(officers?\s+)?(and|&)\s+directors?\s+compensation",
                         r"directors?\s+(and|&)\s+executive\s+(officers?\s+)?compensation")),
    ("DirectorComp", _any(r"directors?['\u2019]?\s+(compensation|remuneration|fees|pay)\b",
                          r"(compensation|remuneration)\s+of\s+(our\s+|the\s+)?(non-?\s?employee\s+|outside\s+)?directors")),
    ("Ownership", _any(r"(security|securities|share|stock)\s+ownership(?!.*(guideline|requirement|polic|retention))",
                       r"beneficial\s+owner(ship|s\s+(of|and))", r"principal\s+(stock|share)holders",
                       r"ownership\s+of\s+(\w+\s+){0,3}(stock|shares|securities)",
                       r"\b16\s?\(a\)")),
    ("RelatedParty", _any(r"related[\s-]+(party|parties|person|transaction)", r"certain\s+(relationships|transactions)")),
    ("EquityPlans", _any(r"equity\s+compensation\s+plans?\s+information")),
]

# Headings that mention pay or ownership in passing. They start a section only
# outside the pay sections; inside one they are its own subheadings.
MINOR_TOPICS = [
    ("EquityPlans", _any(r"(incentive|equity|stock|option|share|purchase|omnibus|performance)\s+(\w+\s+){0,2}plan\b",
                         r"\bESPP\b", r"plan\s+benefits", r"burn\s+rate")),
    ("Ownership", _any(r"ownership\s+(\w+\s+)?(guideline|requirement|polic)", r"ownership/retention")),
    ("SummaryComp", _any(r"compensation", r"say[\s-]+on[\s-]+(pay|frequency)", r"named\s+executive", r"\bsalary\b",
                         r"severance", r"change\s+(in|of)\s+control", r"clawback", r"hedging", r"pledging",
                         r"insider\s+trading", r"transactions\s+in\s+(the\s+)?company",
                         r"equity\s+(award|grant)", r"employment\s+agreement",
                         r"\bpay\s+ratio")),
]

# Passing mentions that still open a full section, with board subheadings of
# its own. Other passing mentions end at the next board or meeting heading.
FULL_SECTION = _any(r"say[\s-]+on", r"executive\s+(officer\s+)?compensation", r"named\s+executive", r"plan\b")

# Executive pay details. They belong with executive pay even when they follow
# the director or equity plan section (JAKK, LXU).
EXEC_DETAILS = _any(r"employment\s+agreement", r"severance", r"payments\s+upon", r"outstanding\s+equity\s+awards",
                    r"grants\s+of\s+plan", r"option\s+exercises", r"say[\s-]+on[\s-]+pay")

# Headings that end any section, even a pay discussion.
OTHER_TOPIC = _any(
    r"audit\s+committee\s+report", r"report\s+of\s+(the\s+)?audit\s+committee", r"compensation\s+committee\s+report",
    r"report\s+of\s+(the\s+)?compensation\s+committee", r"recommends?\s+(that\s+you\s+|you\s+)?(a\s+)?vote",
    r"(adopted|amended)\s+by\s+the\s+board", r"election\s+of\s+(\w+\s+){0,3}directors?\b",
    r"^(board\s+of\s+directors\s+and\s+)?corporate\s+governance( matters)?$",
    r"independent\s+(registered\s+|certified\s+)?public", r"^audit([\s-]+related)?\s+fees", r"^householding", r"^other\s+(matters|business)$",
    r"(stock|share)holders?['\u2019]?\s+(proposals|communications)", r"^proposals?\s+(no\.?\s*)?(\d|one|two|three|four|five|six)",
    r"\b(vote|voting|votes|meeting|proxy|proposals?)\b.*\?$", r"annual\s+report", r"where\s+you\s+can\s+find", r"voting\s+(procedures|matters)", r"legal\s+proceedings",
    r"^general\s+information", r"^how\s+to\s+vote",
    r"^(our\s+|information\s+(about|regarding|concerning)\s+(our\s+)?)?executive\s+officers(\s+of\b.*)?$",
)
# A recommendation, or a question about the vote, can sit above the details of
# a pay proposal, so it does not end one.
VOTE_ADVICE = _any(r"recommends?\s+(that\s+you\s+|you\s+)?(a\s+)?vote")
# "Why Should Stockholders Vote to Approve the Restated Plan?" (BOX)
PROPOSAL_QUESTION = _any(r"\bplan\b.*\?$", r"\bthis\s+proposal\b.*\?$", r"^why\s+should\b.*\bvote\b.*\?$")

# Headings about the board or the meeting. Inside a pay section these are
# subheadings ("Role of the Board"); anywhere else they end the section.
BOARD_OR_MEETING = _any(
    r"\bboard\b", r"\bdirectors?\b", r"\bnominees?\b", r"nominati", r"governance", r"\bcommittees?\b", r"\baudit",
    r"\bmeetings?\b", r"\bvot(e|es|ing)\b", r"\bproxy\b", r"code\s+of", r"risk\s+oversight", r"communicat",
    r"indemnif", r"liability", r"executive\s+officers$", r"succession", r"cybersecurity", r"sustainab", r"\?$",
)

# Ownership and related party sections name directors and officers in their own
# subheadings, so fewer headings end them.
ENDS_HOLDINGS = _any(r"\bcommittees?\b", r"governance", r"nominati", r"\bnominees?\b", r"\bmeetings?\b",
                     r"\bvot(e|es|ing)\b", r"\bproxy\b", r"code\s+of", r"risk\s+oversight", r"communicat",
                     r"succession", r"cybersecurity", r"sustainab", r"\?$", r"\bboard\s+(of|composition|leadership)")

# From here on it is the full legal text of a plan or charter. The whole line
# must be the title: "Appendix A contains a reconciliation" is a sentence.
APPENDIX = re.compile(r"^(?i:appendix|annex|exhibit)\s+[A-Z0-9](-\d+)?\s*($|[-\u2013\u2014:|.(]|[A-Z0-9])")

# A plan printed without an appendix title above it (TNDM): its name, then
# when it was adopted or its first article.
PLAN_NAME = _any(r"(incentive|equity|stock|option|share|purchase|omnibus|award|performance|bonus|compensation)\s+"
                 r"(\w+\s+){0,3}plan\b")
PLAN_OPENING = re.compile(r"adopted\s+by\s+the\s+board|^\W*((article|section)\s+)?(1|I)\b\W.{0,40}\b(purpose|establishment)",
                          re.I | re.M)

# Column titles only the key tables have: {name: (section, pattern)}.
KEY_TABLES = {
    "summary compensation table": ("SummaryComp", re.compile(
        r"^\|(?=.*\bsalary\b)(?=.*(stock|option|equity)).*\b(total|all\s+other)\b", re.I)),
    "director pay table": ("DirectorComp", re.compile(r"^\|.*fees\s+earned\s+or\s+paid", re.I)),
    "share ownership table": ("Ownership", re.compile(
        r"^\|(?!\s*\(\d).{0,200}(beneficially\s+owned|beneficial\s+owner|percent(age)?\s+of\s+(class|common|shares))", re.I)),
}

# A contents row or a bare heading, not a sentence that mentions the phrase.
CDA_LISTED = re.compile(r"^[|* \t]*compensation\s+discussion\s+and\s+analysis[|* \t\d.]*$", re.I | re.M)

# A pay discussion shorter than this is only a contents line.
MIN_CDA_CHARS = 3000

# "Compensation Committee. The committee met four times": a heading run into
# its paragraph.
RUN_IN_HEADING = re.compile(r"([A-Z][\w&,'\u2019 -]{5,70})\.\s+[A-Z]")

# "21", "A-13", "Proxy Statement 20": a page number, not a heading.
PAGE_NUMBER = re.compile(r"^([A-Z]-?)?\d+$|^[ivx]+$|^\d+\s.*proxy\s+statement|proxy\s+statement\s+\d+$", re.I)

# "Proposal 3:" alone: the next line says what it is about.
BARE_PROPOSAL = re.compile(r"^proposal\s+(no\.?\s*)?\w+$", re.I)

# "Director, Chair of the Compensation Committee": a biography, not a section.
JOB_TITLE = re.compile(r"\bchair(man|woman|person)?\b|\bdirector\s+since\b", re.I)

# A bold line repeated this often is the running header on every page.
RUNNING_HEADER_REPEATS = 4


def _next_topic(heading, current, brief):
    """
    The section a heading starts, "other" for one we drop, None for a
    subheading of the current section. `brief` says the current section was
    opened by a passing mention, so the next board heading ends it.
    """
    main = next((name for name, pattern in MAIN_TOPICS if pattern.search(heading)), None)
    if current == "CDA":
        # Everything up to the pay tables belongs to the discussion, including
        # "Pay versus performance alignment" and "Role of the Board".
        if main in ("CDA", "SummaryComp", "DirectorComp") or (main == "Ownership" and "beneficial" in heading.lower()):
            return main
        ends = re.search(r"committee\s+report|report\s+of|^proposal|recommends?", heading, re.I)
        return "other" if ends and OTHER_TOPIC.search(heading) else None
    if current == "EquityPlans" and main == "DirectorComp" and re.search(r"\blimit", heading, re.I):
        return None  # a plan's cap on director pay is a term of the plan (BOX)
    if main:
        return main
    minor = next((name for name, pattern in MINOR_TOPICS if pattern.search(heading)), None)
    if JOB_TITLE.search(heading):
        minor = None
    in_pay_section = current in ALL_PAY and not brief
    if in_pay_section and (VOTE_ADVICE.search(heading) or PROPOSAL_QUESTION.search(heading)
                           or (minor and heading.endswith("?"))):
        return None
    if OTHER_TOPIC.search(heading):
        # "Proposal 3: 2023 Incentive Plan" is about pay; "Proposal 1" is not.
        about_pay = minor and re.match(r"proposal", heading, re.I)
        return minor if about_pay else "other"
    if in_pay_section:
        # "Our Compensation Program Has Strong Say-on-Pay Support" argues for the
        # plan; it does not open the executive pay section.
        argues = current == "EquityPlans" and re.match(r"(our|we)\b", heading, re.I)
        moves = current in ("DirectorComp", "EquityPlans") and "director" not in heading.lower() and not argues
        return "SummaryComp" if moves and EXEC_DETAILS.search(heading) else None
    in_holdings = current in ("Ownership", "RelatedParty") and not brief
    if minor:
        # "Equity Award Tax Withholding" under related party deals (USIO) is
        # part of them; only a full pay section takes over.
        full = FULL_SECTION.search(heading) or EXEC_DETAILS.search(heading)
        return minor if full or not in_holdings else None
    ends = ENDS_HOLDINGS if in_holdings else BOARD_OR_MEETING
    return "other" if ends.search(heading) else None


def _plain_heading(line):
    """
    The heading in a line that is not bold: a title on its own line or alone
    in a table row, or one run into its paragraph.
    """
    if line.startswith("|") and line.count("|") == 2:
        line = line.strip("| ")
    run_in = RUN_IN_HEADING.match(line)
    if run_in and re.search(r"\b(Mr|Ms|Mrs|Dr|Messrs|No|Inc|Corp|Co|St|Jr|Sr)$", run_in.group(1)):
        run_in = None  # "The Board appointed Ms. Miller" is a sentence
    title = run_in.group(1) if run_in else line
    starts_well = re.match(r"((fiscal\s+)?(19|20)\d\d\s+)?[A-Z]", title)  # "2025 Summary Compensation Table"
    if not 8 <= len(title) <= 150 or not starts_well or title[-1] in ".,;:|":
        return ""
    # Titles capitalise their main words; sentences do not.
    words = [word for word in re.findall(r"[A-Za-z][\w\u2019'-]*", title) if len(word) > 3]
    return title if words and sum(word[0].isupper() for word in words) >= 0.75 * len(words) else ""


def _blocks(text):
    """
    Yields (heading, body, is_page_header) for each heading and the text under
    it. A line repeated on many pages is a page header after its first time.
    """
    lines = text.splitlines(keepends=True)
    repeats = Counter(line.strip() for line in lines)
    seen = set()
    heading, body, is_page_header = "", [], False
    for line in lines:
        stripped = line.strip()
        bare = stripped.strip("*: ")
        is_bold = stripped.startswith("**")
        if is_bold:
            title = bare if len(stripped) < 250 else ""
        else:
            title = _plain_heading(stripped) if stripped else ""
        if APPENDIX.match(bare) and len(bare) < 150 and not bare.endswith(".") and is_bold == stripped.endswith("**"):
            title = bare
        only_heading_so_far = heading and not any(part.strip() for part in body[1:])
        if only_heading_so_far and BARE_PROPOSAL.match(heading) and bare and not PAGE_NUMBER.search(bare):
            heading = f"{heading} {bare.strip('| ')[:150]}"
        elif only_heading_so_far and is_bold and re.match(r"(and|&|of|or|for)\b", bare, re.I):
            heading = f"{heading} {bare}"  # one heading printed on two lines
        elif title and not PAGE_NUMBER.search(title):
            yield heading, "".join(body), is_page_header
            heading, body = title, []
            is_page_header = stripped in seen and repeats[stripped] >= RUNNING_HEADER_REPEATS
            seen.add(stripped)
        body.append(line)
    yield heading, "".join(body), is_page_header


def _is_key_row(line, pattern):
    """True for a key table's title row, not a contents row ("Security Ownership | 45")."""
    if not pattern.match(line):
        return False
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return len(cells) >= 3 and not any(re.fullmatch(r"\d{1,3}", cell) for cell in cells)


def _key_table_in(body):
    """The section whose key table is in this text, if any."""
    for section, pattern in KEY_TABLES.values():
        if any(_is_key_row(line, pattern) for line in body.splitlines()):
            return section
    return None


def _opens_a_plan(blocks, index):
    """True where the full text of a plan starts without an appendix title."""
    opening = "\n".join(body for _, body, _ in blocks[index:index + 5])[:1500]
    return bool(PLAN_NAME.search(blocks[index][0]) and PLAN_OPENING.search(opening))


def _appended_plans(blocks):
    """The appendices that are pay plans. Charter amendments and the like are left out."""
    appendices = [[]]
    label = None
    for heading, body, _ in blocks:
        match = APPENDIX.match(heading)
        new_label = match.group(0).split()[1].strip("-:|.(").upper() if match else label
        # The first title seen after a plan's opening names that same plan: it
        # is the footer of its first page.
        if label and new_label != label:
            appendices.append([])
        label = new_label
        appendices[-1].append(body)
    texts = ["".join(bodies) for bodies in appendices]
    return "".join(text for text in texts if PLAN_NAME.search(text[:3000]))


def split_proxy(text):
    """
    Splits a DEF 14A into {name: body} for pay and ownership. A topic that
    comes up in several places gets all of them, in order.
    """
    blocks = list(_blocks(text))
    # Appendices come after the key tables, or in the back half if there are none.
    last_table = max((index for index, block in enumerate(blocks) if _key_table_in(block[1])), default=None)

    sections = {}
    current, brief = "other", False
    offset = 0
    for index, (heading, body, is_page_header) in enumerate(blocks):
        past_the_tables = offset > len(text) / 2 if last_table is None else index > last_table
        if past_the_tables and (APPENDIX.match(heading) or _opens_a_plan(blocks, index)):
            plans = _appended_plans(blocks[index:])
            if plans:
                sections["PlanText"] = [plans]
            break
        offset += len(body)
        # A page header must not restart a topic in the middle of another. When
        # nothing is being kept it may: its first copy can be a contents line.
        topic = None if is_page_header and current != "other" else _next_topic(heading, current, brief)
        if topic:
            is_main = any(pattern.search(heading) for _, pattern in MAIN_TOPICS)
            current, brief = topic, not (is_main or FULL_SECTION.search(heading) or EXEC_DETAILS.search(heading))
        # A key table under a heading we would drop is kept anyway.
        keep_as = current if current != "other" else _key_table_in(body)
        if keep_as:
            sections.setdefault(keep_as, []).append(body)
    joined = {name: "".join(bodies).strip() for name, bodies in sections.items()}
    # A bare heading with nothing under it (a contents line) is not a section.
    return {name: body for name, body in joined.items()
            if any(line.strip() and not line.strip().startswith("**") for line in body.splitlines())}


def missing_tables(sections):
    """Names of the key tables that are in none of the kept sections."""
    lines = "\n".join(sections.values()).splitlines()
    return [name for name, (_, pattern) in KEY_TABLES.items() if not any(_is_key_row(line, pattern) for line in lines)]


def _label_and_fields(meta):
    # EDGAR's "period" for a proxy is the meeting date for most companies and
    # the year end for others, so only the filing date is safe to print.
    return (f"FILED{meta.get('filed') or 'Unknown'}",
            dict(_base_fields(meta), period_end=f"filed {meta.get('filed', '')}"))


def write_unsorted(passages, meta, out_dir, written):
    """Saves pay and ownership text that no section claimed (found by verify.py)."""
    label, base_fields = _label_and_fields(meta)
    write_section(out_dir, f"{meta['ticker']}_{label}_DEF14A_Unsorted.md",
                  dict(base_fields, section="Pay and ownership text outside the other sections"),
                  "_Passages about pay or ownership that fit none of the other proxy files._\n\n"
                  + "\n\n* * *\n\n".join(passages), written)


def process_proxy(text, meta, out_dir):
    """Writes one file per proxy section (or the whole proxy if split fails)."""
    written = []
    ticker = meta["ticker"]
    label, base_fields = _label_and_fields(meta)

    sections = split_proxy(text)
    no_discussion = len(sections.get("CDA", "")) < MIN_CDA_CHARS and CDA_LISTED.search(text)
    if not sections or no_discussion:
        missing = ["Compensation Discussion and Analysis"] if no_discussion else []
        write_whole_filing(out_dir, f"{ticker}_{label}_DEF14A_Full.md", base_fields, meta["form"],
                           missing, text, written)
        return written

    not_found = missing_tables(sections)
    warning = f"no {' or '.join(not_found)} recognised in this proxy; check the source filing" if not_found else ""
    for name in SECTION_TITLES:  # a fixed order, whatever the proxy's own
        if name in sections:
            write_section(out_dir, f"{ticker}_{label}_DEF14A_{name}.md",
                          dict(base_fields, section=SECTION_TITLES[name], warning=warning), sections[name], written)
            warning = ""  # said once, on the first file
    return written
