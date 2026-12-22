"""
Proxy (DEF 14A) splitting.

Proxies do not use 10-K item numbering, so they get a keyword-driven
splitter. Everything outside the five sections below (meeting logistics,
voting mechanics, auditor ratification) is dropped.
"""

import re
from collections import Counter

from ..config import MIN_SECTION_CHARS
from .common import write_section, write_whole_filing
from .split_10k import _base_fields

PROXY_SECTIONS = [
    ("CDA", re.compile(r"compensation\s+discussion\s+and\s+analysis", re.I)),
    ("SummaryComp", re.compile(r"summary\s+compensation\s+table", re.I)),
    ("PayVersusPerformance", re.compile(r"pay\s+versus\s+performance", re.I)),
    ("Ownership", re.compile(r"(security\s+ownership|beneficial\s+ownership)", re.I)),
    ("Governance", re.compile(r"(corporate\s+governance|board\s+of\s+directors"
                              r"|election\s+of\s+(\w+\s+){0,3}directors)", re.I)),
]

# The pay discussion runs until one of these. Other keywords inside it ("Role
# of the Board of Directors") are its own subheadings, not new sections.
CDA_END = re.compile(r"compensation\s+committee\s+report", re.I)

# Bold lines that name the board but start some other topic. They end the
# section before them; what follows them is not kept.
OTHER_TOPIC = re.compile(r"(audit\s+committee\s+report|report\s+of\s+the\s+audit\s+committee"
                         r"|recommends?\s+a\s+vote|(adopted|amended)\s+by\s+the\s+board)", re.I)

# A contents row or a bare heading, not a sentence that mentions the phrase.
CDA_LISTED = re.compile(r"^[|*\s]*compensation\s+discussion\s+and\s+analysis[|*\s\d.]*$", re.I | re.M)

# A bold line repeated this often is the running header on every page.
RUNNING_HEADER_REPEATS = 4

# A proxy section that runs past its limit is spilling into the next topic
# because its end heading was missed. The pay sections get more room: a full
# pay discussion runs to about 60K.
MAX_PROXY_SECTION_CHARS = 60000
MAX_PAY_SECTION_CHARS = 100000
PAY_SECTIONS = ("CDA", "SummaryComp")


def split_proxy(text):
    """
    Splits a DEF 14A into {name: body} for the sections worth keeping. A topic
    that comes up in several places (governance before and after the pay
    section) gets all of them, in order; keeping only the longest lost text.
    """
    lines = text.splitlines(keepends=True)

    repeats = Counter(line.strip() for line in lines)

    hits = []
    offset = 0
    current = None
    seen_headers = set()
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("**") and len(stripped) < 250 and stripped not in seen_headers:
            if repeats[stripped] >= RUNNING_HEADER_REPEATS:
                seen_headers.add(stripped)  # only its first appearance is a heading
            name = next((n for n, pattern in PROXY_SECTIONS if pattern.search(stripped)), None)
            if current == "CDA":
                if CDA_END.search(stripped):
                    name = "other"
                elif name not in PAY_SECTIONS:
                    name = None
            elif OTHER_TOPIC.search(stripped):
                name = "other"
            # A table and its narrative, or a section and its subheading, are
            # one section. (A second CDA heading is a restart: the first was a
            # contents line.)
            if name and (name != current or name == "CDA"):
                hits.append((offset, name))
                current = name
        offset += len(line)
    if not hits:
        return {}

    sections = {}
    for index, (start, name) in enumerate(hits):
        end = hits[index + 1][0] if index + 1 < len(hits) else len(text)
        body = text[start:end].strip()
        if name == "other" or len(body) < MIN_SECTION_CHARS:
            continue
        sections.setdefault(name, []).append(body)
    return {name: "\n\n".join(bodies) for name, bodies in sections.items()}


def cap_section(name, body):
    """(body, warning): cuts a section that ran past its limit, and says so."""
    limit = MAX_PAY_SECTION_CHARS if name in PAY_SECTIONS else MAX_PROXY_SECTION_CHARS
    if len(body) <= limit:
        return body, ""
    warning = f"cut at {limit:,} of {len(body):,} characters; the rest is in the source filing"
    return body[:limit] + f"\n\n_[section {warning}]_", warning


def process_proxy(text, meta, out_dir):
    """Writes one file per proxy section (or the whole proxy if split fails)."""
    written = []
    ticker = meta["ticker"]
    # EDGAR's "period" for a proxy is the meeting date for most companies and
    # the year end for others, so only the filing date is safe to print.
    label = f"FILED{meta.get('filed') or 'Unknown'}"
    base_fields = dict(_base_fields(meta), period_end=f"filed {meta.get('filed', '')}")

    sections = split_proxy(text)
    if not sections:
        write_whole_filing(out_dir, f"{ticker}_{label}_DEF14A_Full.md", base_fields, meta["form"],
                           [], text, written)
        return written
    if "CDA" not in sections and CDA_LISTED.search(text):
        write_whole_filing(out_dir, f"{ticker}_{label}_DEF14A_Full.md", base_fields, meta["form"],
                           ["Compensation Discussion and Analysis"], text, written)
        return written
    for name, body in sections.items():
        body, warning = cap_section(name, body)
        write_section(out_dir, f"{ticker}_{label}_DEF14A_{name}.md",
                      dict(base_fields, section=name, warning=warning), body, written)
    return written
