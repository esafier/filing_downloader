"""
The extraction check: is everything we meant to keep really in the saved files?

It reads the SEC original a second time with its own small reader, not with
html.py, so a mistake in the converter cannot hide itself. The original is cut
into units (one table row or one paragraph) and each is looked up in the saved
files. Three things make that useful without raising false alarms:

  - 10-K / 10-Q: the SEC makes companies tag nearly every figure and note
    ("inline XBRL"), so the filing carries its own answer key.
  - Proxies have almost no tags. Dropped text that reads like pay or ownership
    is handed back to be saved in an extra file, not turned into a warning.
  - Time series: compared with the figures tagged in the newest filings.

What it cannot see: figures that are only in pictures, and whether the
company's own numbers are right.
"""

import re
from bisect import bisect_right
from collections import namedtuple
from dataclasses import dataclass, field
from html.parser import HTMLParser

from ..config import CONDENSE_MDA
from .financials import (INCOME_STATEMENT_CONCEPTS, BALANCE_SHEET_CONCEPTS, CASH_FLOW_CONCEPTS,
                         days_between)


@dataclass
class Check:
    """What the check found in one filing."""
    problems: list = field(default_factory=list)  # plain-English sentences
    partly: str = ""          # why the check could not cover everything, or ""
    keep_whole: bool = False  # the split lost something: save the whole filing
    unsorted: list = field(default_factory=list)  # proxy passages that need a home
    figures: dict = field(default_factory=dict)   # {"annual": {"Revenue": [81234000.0]}, ...}


# ------------------------------------------------------------------
# Reading the original
# ------------------------------------------------------------------

BLOCK_TAGS = {"p", "div", "br", "hr", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
              "body", "section", "table"}
SKIPPED_TAGS = {"style", "script", "ix:header", "noscript", "title"}

# Tags that are not financial statement data: cover page, pay, cybersecurity.
OTHER_TAGS = ("dei:", "ecd:", "cyd:")

MIN_UNIT_CHARS = 12  # shorter text ("Total 5") turns up by accident, so it proves nothing

Fact = namedtuple("Fact", "name context scale sign text")


def squeeze(text):
    """Letters and digits only, so spacing, symbols and Markdown marks never cause a mismatch."""
    return re.sub(r"[^0-9a-z]", "", text.lower())


class Unit:
    """One table row or one paragraph of the original."""

    def __init__(self, text, is_row, facts, notes):
        self.text, self.is_row, self.facts = text, is_row, facts
        self.in_note = bool(notes)
        self.key = squeeze(text)
        self.weak = len(self.key) < MIN_UNIT_CHARS
        self.converted = self.saved = False  # set by locate()
        self.item = "cover"                  # set by label_items()


class _Reader(HTMLParser):
    """Cuts SEC HTML into Units and notes which SEC tags each one carries."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.units = []
        self.text, self.facts, self.notes = [], [], set()
        self.row_depth = self.skip_depth = 0
        self.table_depths = [0]  # row_depth outside each open table
        self.open_facts = []   # [(attributes, [text])]
        self.open_notes = []   # name of each open text block, "" for the ones we ignore
        self.continued = {}    # a long note is cut in pieces: {id of the next piece: note name}

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.text)).strip()
        if text:
            self.units.append(Unit(text, self.row_depth > 0, self.facts, self.notes))
        self.text, self.facts = [], []
        self.notes = {name for name in self.open_notes if name}

    def handle_starttag(self, tag, attrs):
        if tag in SKIPPED_TAGS:
            self.skip_depth += 1
        if self.skip_depth:
            return
        attrs = dict(attrs)
        if tag == "tr":
            self.flush()
            self.row_depth = self.table_depths[-1] + 1  # also ends a row that was never closed
        elif tag in ("td", "th") or (tag in BLOCK_TAGS and self.row_depth):
            self.text.append(" ")
        elif tag in BLOCK_TAGS:
            self.flush()
        if tag == "table":
            self.table_depths.append(self.row_depth)
        elif tag == "ix:nonfraction":
            self.open_facts.append((attrs, []))
        elif tag in ("ix:nonnumeric", "ix:continuation"):
            name = attrs.get("name") if tag == "ix:nonnumeric" else self.continued.get(attrs.get("id"))
            name = name or ""
            if not name.lower().endswith("textblock") or name.startswith(OTHER_TAGS):
                name = ""
            if name and attrs.get("continuedat"):
                self.continued[attrs["continuedat"]] = name
            self.open_notes.append(name)
            if name:
                self.notes.add(name)

    def handle_startendtag(self, tag, attrs):
        # "<ix:nonNumeric ... />" holds nothing, and a skipped tag must not stay open.
        if tag in BLOCK_TAGS or tag in ("td", "th"):
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in SKIPPED_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        if tag == "tr":
            self.flush()
            self.row_depth = self.table_depths[-1]
        elif tag == "table" and len(self.table_depths) > 1:
            self.flush()
            self.row_depth = self.table_depths.pop()
        elif tag in BLOCK_TAGS and not self.row_depth:
            self.flush()
        elif tag == "ix:nonfraction" and self.open_facts:
            attrs, text = self.open_facts.pop()
            self.facts.append(Fact(attrs.get("name") or "", attrs.get("contextref") or "",
                                   attrs.get("scale") or "0", attrs.get("sign") or "",
                                   "".join(text).strip()))
        elif tag in ("ix:nonnumeric", "ix:continuation") and self.open_notes:
            self.open_notes.pop()

    def handle_data(self, data):
        if self.skip_depth:
            return
        self.text.append(data)
        for _, text in self.open_facts:
            text.append(data)


def read_units(html):
    # EDGAR puts a few lines of its own above the document ("EX-99.1", the file name).
    wrapper = re.search(r"<text>", html[:3000], re.I)
    reader = _Reader()
    reader.feed(html[wrapper.end():] if wrapper else html)
    reader.close()
    reader.flush()
    return reader.units


# Page headers and footers, which the converter removes on purpose.
FURNITURE = re.compile(r"\W*(\d+\s*)?(table of contents\b.{0,60}|index(\s+to\b.{0,60})?(\s*\d+)?\W*)|.{0,60}\btable of contents(\s*\d+)?\W*",
                       re.I)


def lost_in_conversion(units, converted):
    """Marks the units that reached the converted text; one problem sentence if any did not."""
    lost = []
    for unit in units:
        unit.converted = unit.key in converted
        if not (unit.converted or unit.weak or FURNITURE.fullmatch(unit.text)):
            lost.append(unit)
    if not lost:
        return []
    return [f"{len(lost)} row(s) or paragraph(s) of the original are missing from the text, "
            f"the first is '{_short(lost[0].text)}'"]


PLAIN_MARKS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": "'", "\u201d": "'",
                             "\u2013": "-", "\u2014": "-", "\xa0": " "})


def plain(text):
    """ASCII only: these sentences are printed to a cp1252 log, where other characters crash the run."""
    return text.translate(PLAIN_MARKS).encode("ascii", "ignore").decode().strip()


def _short(text, limit=70):
    text = plain(text)
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def read_bodies(out_dir, names):
    """{file name: text under the front matter} of saved files."""
    bodies = {}
    for name in names:
        text = (out_dir / name).read_text(encoding="utf-8")
        bodies[name] = text.split("\n---", 1)[-1] if text.startswith("---") else text
    return bodies


# ------------------------------------------------------------------
# One filing
# ------------------------------------------------------------------

def check_filing(html, text, files, form, business=True, notes=True, period_end=""):
    """
    Compares one 10-K, 10-Q or proxy with what was saved from it.

    html   the SEC original
    text   the converted text the splitter worked from
    files  {file name: text} as saved (see read_bodies)
    business, notes: whether those parts were wanted from this filing
    """
    units = read_units(html)
    check = Check(problems=lost_in_conversion(units, squeeze(text)))
    if form in ("10-K", "10-Q"):
        check.figures = key_figures(html, units, period_end)
    if any(name.endswith("_Full.md") for name in files):
        return check  # nothing was split, so nothing can be in the wrong place

    saved = {name: squeeze(body) for name, body in files.items()}
    for unit in units:
        unit.saved = any(unit.key in body for body in saved.values())
    if form == "DEF 14A":
        _check_proxy(units, text, check)
    else:
        _check_report(units, saved, form, business, notes, check)
    return check


def check_release(html, body):
    """An earnings release is saved whole, so every row and paragraph must be there."""
    return Check(problems=lost_in_conversion(read_units(html), squeeze(body)))


def dropped_runs(units):
    """Stretches of neighbouring units that were converted but are in no saved file."""
    run = []
    for unit in units:
        if unit.weak:
            if run:
                run.append(unit)
        elif unit.converted and not unit.saved:
            run.append(unit)
        elif run:
            yield run
            run = []
    if run:
        yield run


# --- 10-K and 10-Q ---

# The Items whose text is kept word for word: a stretch missing from one is a
# hole. Risk factors are left out because they are shortened on purpose.
KEPT_ITEMS = {
    "10-K": {"1": "Business", "7": "MD&A", "7A": "market risk", "8": "the financial statements"},
    "10-Q": {"1": "the financial statements", "2": "MD&A"},
}
STATEMENTS_ITEM = {"10-K": "8", "10-Q": "1"}

MAX_MISSING_SHARE = 0.01     # of the tagged figures and notes; a stray one is not a lost section
MAX_WRONG_FILE_SHARE = 0.05
MIN_HOLE_CHARS = 300
MIN_ITEM_CHARS = 1000  # less text than this under a heading: it was not the real one

ITEM_HEADING = re.compile(r"\W*(?:part\s+i+\W+)?item\s*(\d{1,2}[abc]?)\b", re.I)
PART_HEADING = re.compile(r"\W*part\s+(i+)\b", re.I)


def label_items(units, form):
    """Writes on each unit which Item it stands under ("II-1" for Part II of a 10-Q)."""
    item, part_two = "cover", False
    for unit in units:
        if len(unit.text) < 200:
            part = PART_HEADING.match(unit.text)
            if part:
                part_two = part.group(1).lower() == "ii"
            heading = ITEM_HEADING.match(unit.text)
            if heading:
                item = heading.group(1).upper()
        unit.item = f"II-{item}" if part_two and form == "10-Q" else item


def _check_report(units, saved, form, business, notes, check):
    label_items(units, form)
    statements = "".join(body for name, body in saved.items() if "Financials" in name)
    notes_text = "".join(body for name, body in saved.items() if name.endswith("Notes.md"))

    # 1. Every tagged figure and note, and is it in the right file?
    tagged = missing = misplaced = 0
    first_missing = None
    for unit in units:
        if unit.weak or not unit.converted or unit.item == "cover" or FURNITURE.fullmatch(unit.text):
            continue
        # Without the notes only the statements are wanted: tagged rows outside any note.
        if not notes and (unit.in_note or not unit.is_row):
            continue
        weight = sum(not fact.name.startswith(OTHER_TAGS) for fact in unit.facts) or int(unit.in_note)
        tagged += weight
        if weight and not unit.saved:
            missing += weight
            first_missing = first_missing or unit
        elif weight and unit.in_note:
            misplaced += weight * (unit.key not in (notes_text or statements))
        elif weight:
            misplaced += weight * (unit.key not in statements and unit.key not in notes_text)
    if missing > MAX_MISSING_SHARE * tagged:
        check.problems.append(f"{missing} of {tagged} tagged figures and notes are missing from the "
                              f"split files, the first is '{_short(first_missing.text)}'")
        check.keep_whole = True
    if misplaced > MAX_WRONG_FILE_SHARE * tagged:
        check.problems.append(f"{misplaced} of {tagged} tagged figures and notes were in the wrong file")
        check.keep_whole = True

    # 2. A stretch missing from the middle or the end of a section we keep.
    wanted = dict(KEPT_ITEMS[form])
    if not notes:
        wanted.pop(STATEMENTS_ITEM[form])  # the notes are cut from it on purpose
    if form == "10-K" and not business:
        wanted.pop("1")
    if CONDENSE_MDA:
        wanted = {item: name for item, name in wanted.items() if name not in ("MD&A", "market risk")}
    for run in dropped_runs(units):
        size = sum(len(unit.text) for unit in run)
        if size > MIN_HOLE_CHARS and run[0] is not first_missing and all(u.item in wanted for u in run):
            check.problems.append(f"{size:,} characters are missing from {wanted[run[0].item]}, "
                                  f"starting '{_short(run[0].text)}'")
            check.keep_whole = True
            break

    # 3. What could not be checked.
    # The statements are nearly all tags, so only the untagged sections depend on
    # a heading. The contents page names each Item too, but puts no text under it.
    unread = [name for item, name in wanted.items() if name in ("Business", "MD&A")
              and sum(len(unit.text) for unit in units if unit.item == item) < MIN_ITEM_CHARS]
    if not tagged:
        check.partly = "it has no SEC tags to compare with"
    elif unread:
        check.partly = f"no usual heading for {' or '.join(unread)}, so only its tagged figures were compared"


# --- Proxies ---

# Words that belong to pay, plans and ownership, not to voting instructions,
# biographies or committee duties.
PAY_SIGNS = [re.compile(pattern, re.I) for pattern in (
    r"base salar|annual salar", r"\bbonus", r"severance", r"named executive officers?|\bNEOs?\b",
    r"(equity|stock|RSU|PSU|option|incentive) (award|grant)", r"\bRSUs?\b|\bPSUs?\b|restricted stock unit",
    r"(incentive|equity|stock|purchase|restated|omnibus) plan\b", r"stock options?|exercise price",
    r"\bvest(s|ed|ing)?\b", r"share (reserve|request|pool)|shares (remaining )?(available|reserved)",
    r"dilut|burn rate|overhang", r"retainer", r"target (bonus|award|annual|total)|payout",
    r"beneficially own(ed|s)\b", r"percent(age)? of (class|shares|outstanding)",
    r"related (party|person) transaction", r"change (in|of) control", r"\$\s?\d")]
MIN_PAY_SIGNS = 2
PASSAGE_CHARS = 3000        # long dropped stretches are judged in pieces of about this size
MAX_UNSORTED_CHARS = 20000  # more than this means a whole section was not recognised

# "Executive Pay 31 Director Pay 44 ...": the contents page names every topic.
CONTENTS_PAGE = re.compile(r"(\s\d{1,3}\s+[A-Z][\w\u2019' ,&-]{3,90}){6}")


def _passages(run):
    """Cuts a run of units into pieces of about PASSAGE_CHARS."""
    piece, size = [], 0
    for unit in run:
        piece.append(unit)
        size += len(unit.text)
        if size > PASSAGE_CHARS:
            yield piece
            piece, size = [], 0
    if piece:
        yield piece


def _check_proxy(units, text, check):
    found = []
    for run in dropped_runs(units):
        for passage in _passages(run):
            words = " ".join(unit.text for unit in passage)
            signs = sum(bool(sign.search(words)) for sign in PAY_SIGNS)
            if signs >= MIN_PAY_SIGNS and not CONTENTS_PAGE.search(words):
                found.append(passage)
    finder = _LineFinder(text)
    check.unsorted = [finder.lines(passage) for passage in found]
    size = sum(len(unit.text) for passage in found for unit in passage)
    if size > MAX_UNSORTED_CHARS:
        check.problems.append(f"{size:,} characters about pay or ownership fits no section "
                              "(kept in the Unsorted file)")


class _LineFinder:
    """Finds a passage of units in the converted text, where its tables are still tables."""

    def __init__(self, text):
        self.lines_of_text = text.splitlines()
        self.starts, position, keys = [], 0, []
        for line in self.lines_of_text:
            self.starts.append(position)
            keys.append(squeeze(line))
            position += len(keys[-1])
        self.squeezed = "".join(keys)
        self.cursor = 0

    def lines(self, passage):
        solid = [unit for unit in passage if not unit.weak] or passage
        first = self.squeezed.find(solid[0].key, self.cursor)
        last = self.squeezed.find(solid[-1].key, first) if first >= 0 else -1
        length = last + len(solid[-1].key) - first
        # A repeated phrase can match in the wrong place; then the plain words are safer.
        if last < 0 or length > 1.5 * sum(len(unit.key) for unit in passage) + 200:
            return "\n\n".join(unit.text for unit in passage)
        self.cursor = first + length
        top = bisect_right(self.starts, first) - 1
        bottom = bisect_right(self.starts, first + length - 1) - 1
        return "\n".join(self.lines_of_text[top:bottom + 1]).strip()


# ------------------------------------------------------------------
# Time series against the filings
# ------------------------------------------------------------------

CONTEXT = re.compile(r"<(?:\w+:)?context\b[^>]*?\bid=[\"']([^\"']+)[\"'][^>]*>(.*?)</(?:\w+:)?context>", re.S | re.I)
IDENTIFIER = re.compile(r"<(?:\w+:)?identifier.*?</(?:\w+:)?identifier>", re.S | re.I)

# {period type: (line items, shortest, longest number of days)}
PERIODS = {
    "annual": (INCOME_STATEMENT_CONCEPTS + CASH_FLOW_CONCEPTS, 330, 400),
    "quarterly": (INCOME_STATEMENT_CONCEPTS, 80, 100),
    "instant": (BALANCE_SHEET_CONCEPTS, 0, 0),
}


def key_figures(html, units, period_end):
    """
    The figures of the time series as tagged in this filing for its own period:
    {period type: {line item: [every value tagged for it]}}. Figures of one
    segment, product or share class are left out.
    """
    lengths = {}  # {context id: days covered}, only those ending on period_end
    for context_id, body in CONTEXT.findall(html):
        if "member" in body.lower():
            continue
        dates = re.findall(r"\d{4}-\d\d-\d\d", IDENTIFIER.sub("", body))
        if dates and dates[-1] == period_end:
            lengths[context_id] = days_between(*dates) if len(dates) == 2 else 0

    tagged = {}  # {(tag, days): {values}}
    for unit in units:
        for fact in unit.facts:
            value = _tagged_value(fact)
            if fact.context in lengths and value is not None:
                tagged.setdefault((fact.name.split(":")[-1], lengths[fact.context]), set()).add(value)

    figures = {}
    for period_type, (concepts, shortest, longest) in PERIODS.items():
        for label, tags in concepts:
            values = {value for (tag, days), found in tagged.items() for value in found
                      if tag in tags and shortest <= days <= longest}
            if values:
                figures.setdefault(period_type, {})[label] = sorted(values)
    return figures


def _number(text):
    try:
        return float(re.sub(r"[,$\s]", "", text))
    except ValueError:
        return None  # a dash, or a blank cell


def _tagged_value(fact):
    value = _number(fact.text)
    if value is None or not re.fullmatch(r"-?\d+", fact.scale):
        return None
    return value * 10 ** int(fact.scale) * (-1 if fact.sign == "-" else 1)


def read_series(text):
    """{period type: {line item: {period end: shown value}}} from the time series file."""
    tables = {}
    for heading, body in re.findall(r"^## ([^\n]*)\n(.*?)(?=^## |\Z)", text, re.S | re.M):
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")]
                for line in body.splitlines() if line.startswith("|")]
        kind = next((kind for word, kind in (("annual", "annual"), ("quarterly", "quarterly"),
                                             ("Balance", "instant")) if word in heading), None)
        if kind is None or len(rows) < 3:
            continue
        table = tables.setdefault(kind, {})
        for row in rows[2:]:
            table[re.sub(r" \([^)]*\)$", "", row[0])] = dict(zip(rows[0][1:], row[1:]))
    return tables


def _agrees(shown, value, per_share):
    """True if the shown figure is the tagged one after rounding."""
    number = _number(shown)
    if number is None:
        return False
    unit = 1 if per_share else 1_000_000
    decimals = len(shown.split(".")[1]) if "." in shown else 0
    return abs(number * unit - value) <= 0.51 * unit * 10 ** -decimals


def _display(value, per_share):
    return f"{value:,.2f}" if per_share else f"{value / 1_000_000:,.1f} million"


def check_series(text, records):
    """
    Problems in the time series file. records: the newest 10-K and 10-Q, each
    {"form", "report_date", "figures"}. Older filings are not compared, because
    companies restate old figures and the series shows the restated ones.
    """
    tables, problems = read_series(text), []
    for record in records:
        end, name = record["report_date"], f"the {record['form']} for {record['report_date']}"
        for kind, figures in record["figures"].items():
            if record["form"] == "10-K" and kind == "quarterly":
                continue  # the quarterly table has no fourth quarter
            table = tables.get(kind, {})
            if not any(end in row for row in table.values()):
                problems.append(f"the {kind} table does not reach {end}, the period of the newest {record['form']}")
                continue
            for label, values in figures.items():
                shown = table.get(label, {}).get(end, "")
                per_share = label == "Diluted EPS"
                if not any(_agrees(shown, value, per_share) for value in values):
                    problems.append(f"{label} for {end} ({kind}) shows {shown or 'nothing'}, but {name} "
                                    f"says {_display(values[0], per_share)}")
    return problems + _share_count_problems(tables)


def _share_count_problems(tables):
    """
    Net income / EPS gives the share count. Only a gross mismatch is flagged:
    some companies tag their share count in thousands as if it were single
    shares (JAKK, IPAR, NEGG), and the SEC data repeats that. One sentence per table.
    """
    problems = []
    for kind in ("annual", "quarterly"):
        table, wrong = tables.get(kind, {}), []
        for end, shown in table.get("Diluted shares", {}).items():
            shares = _number(shown)
            income, eps = (_number(table.get(label, {}).get(end, "")) for label in ("Net income", "Diluted EPS"))
            if not shares or not income or not eps or abs(eps) < 0.03:  # too small to divide by
                continue
            implied = income / eps
            if implied > 0 and not 0.01 < implied / shares < 100:
                wrong.append((end, shown, implied))
        if wrong:
            _, shown, implied = wrong[0]
            problems.append(f"Diluted shares ({kind}) do not fit net income and EPS for "
                            f"{', '.join(end for end, _, _ in wrong)}: {shown} million shown, about "
                            f"{implied:,.1f} million expected. One of the three is wrong; use the filing")
    return problems


# ------------------------------------------------------------------
# The one line the user reads
# ------------------------------------------------------------------

def result_line(checks):
    """
    "CHECKS OK (11 filings)" or "CHECK: <filing>: <what is wrong>". A problem
    is spelled out the first time only, so a new one is never lost among old
    ones; the index keeps listing them all. checks: see build._summarise_checks.
    """
    count, new = checks["filings"], checks["new"]
    known = len(checks["problems"]) - len(new)
    known_note = f"{known} known problem{'s' * (known != 1)} in the index"
    if new:
        return "CHECK: " + "; ".join(new) + (f" (+ {known_note})" if known else "")
    detail = [f"{count} filing{'s' * (count != 1)}" if count else "time series only"]
    if checks["partly"]:
        detail.append(f"{len(checks['partly'])} only partly checked")
    if checks["unchecked"]:
        detail.append(f"{checks['unchecked']} not checked yet")
    if known:
        return f"CHECKS: nothing new ({', '.join(detail)}, {known_note})"
    return f"CHECKS OK ({', '.join(detail)})"
