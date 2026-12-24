"""
Writes <TICKER>_00_INDEX.md, the first thing the project should read.

Tells it what is in the corpus, what period each file covers, what was
deliberately left out, and what lives in Quartr instead, so a gap is never
mistaken for "the company never disclosed this".

The "left out" section is generated from the files actually written, not
from a description of the rule; an index that describes a filter drifts
away from the filter (tasks/lessons.md).
"""

from datetime import date, datetime

from ..config import CORPUS_LIMITS

# Where the project writes its own outputs. Listed in the index so a new
# conversation knows what has already been written about this name.
PRIOR_WORK_FOLDERS = ["Memos & Theses", "Earnings/Prep", "Earnings/Reaction", "Models"]

# Everything the corpus does not carry and Quartr does. Shown on every index;
# a light-tier index is essentially this list plus the financials file.
LIGHT_TIER_QUARTR_ITEMS = [
    "Annual and quarterly reports (10-K, 10-Q, 20-F, 40-F) - this is a light-tier "
    "folder, so no filing sections are stored locally",
    "Proxy statements and earnings press releases",
]

QUARTR_ITEMS = [
    "Earnings call transcripts (every quarter; Quartr's read_transcript has a "
    "Q&A-only mode and keyword search)",
    "Earnings slide decks and investor presentations",
    "Conference, fireside chat and investor day transcripts",
    "Anything released after the as-of date above",
    "Other 8-Ks (deals, executive changes, financings) and Form 4 insider filings",
    "Peer companies' filings and standardized financials",
]


def list_prior_work(company_folder):
    """
    Every file under the output folders, as (relative path, modified date),
    newest first. Skips Office lock files and hidden/system files.
    """
    found = []
    for sub in PRIOR_WORK_FOLDERS:
        folder = company_folder / sub
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if not path.is_file() or path.name.startswith(("~$", ".")) or path.name.lower() == "desktop.ini":
                continue
            modified = datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
            found.append((path.relative_to(company_folder).as_posix().replace("/", "\\"), modified))
    return sorted(found, key=lambda entry: (entry[1], entry[0]), reverse=True)


def write_index(out_dir, ticker, company_name, written, limits_used, tier="full",
                company_folder=None, prior_work=None, warnings=(), checks=None):
    if prior_work is None:
        prior_work = list_prior_work(company_folder if company_folder is not None else out_dir.parent)
    total_chars = sum(item["chars"] for item in written)
    approx_tokens = total_chars // 4
    dates = [item.get("filed", "") for item in written]
    newest = max((d for d in dates if d[:4].isdigit()), default="unknown")

    lines = [
        f"# {ticker} - {company_name}: corpus index",
        "",
        "Read this first. It lists every corpus document and what it covers.",
        "`RESEARCH_GUIDE.md` in the folder above says where to look for everything else",
        "and where to write outputs.",
        "",
        f"- **Tier:** {tier}" + ("  (watchlist name: financials only; use Quartr for filings and calls)"
                                 if tier == "light" else ""),
        f"- **As of:** built {date.today().isoformat()}; newest document dated {newest}",
        f"- Files: {len(written)}",
        f"- Total size: {total_chars:,} characters (roughly {approx_tokens:,} tokens)",
        *_check_lines(checks),
        "",
        *_warning_lines(written, warnings),
        "## Coverage",
        "",
        f"- Annual reports: {limits_used.get('10-K', 0)}",
        f"- Quarterly reports: {limits_used.get('10-Q', 0)}",
        f"- Proxy statements: {limits_used.get('DEF 14A', 0)}",
        f"- Earnings press releases: {limits_used.get('earnings releases', 0)}",
        "- Earnings call transcripts: 0 (all transcripts via Quartr)",
        "",
        "## Files",
        "",
        "| File | Form | Period | Section |",
        "| --- | --- | --- | --- |",
    ]
    for item in sorted(written, key=lambda i: i["filename"]):
        lines.append(f"| `{item['filename']}` | {item['form']} | {item['period_end']} | {item['section']} |")

    if tier == "full":
        lines += ["", "## What was deliberately left out", ""] + _left_out_lines(written)

    lines += ["", "## Not included - use Quartr for these", ""]
    if tier == "light":
        lines += [f"- {item}" for item in LIGHT_TIER_QUARTR_ITEMS]
    lines += [f"- {item}" for item in QUARTR_ITEMS]

    lines += ["", "## Prior work in this folder", "",
              "Memos, earnings notes and models already written for this name. Form your own",
              "read of the evidence before opening them (see Order of work in",
              "`RESEARCH_GUIDE.md`), then test them against it.", ""]
    if prior_work:
        lines += ["| File | Modified |", "| --- | --- |"]
        lines += [f"| `{name}` | {modified} |" for name, modified in prior_work]
    else:
        lines.append("- (none yet)")
    lines.append("")

    (out_dir / f"{ticker}_00_INDEX.md").write_text("\n".join(lines), encoding="utf-8")


def _check_lines(checks):
    """How far these files were compared with the SEC originals (see verify.py)."""
    if not checks:
        return []
    count, problems = checks["filings"], len(checks["problems"])
    found = f"{problems} problem{'s' * (problems != 1)}, listed under Warnings" if problems else "no problems"
    lines = [f"- **Extraction check:** {count} filing{'s' * (count != 1)} compared with the SEC "
             f"original{'s' * (count != 1)}, {found}"]
    if checks["unchecked"]:
        lines.append(f"- Not checked yet: {checks['unchecked']} filing(s) made by older code")
    return lines + [f"- Only partly checked: {reason}" for reason in checks["partly"]]


def _warning_lines(written, warnings):
    """Known problems, near the top so they are read before the figures."""
    lines = [f"- {message}" for message in warnings]
    lines += [f"- `{item['filename']}`: {item['warning']}" for item in written if item.get("warning")]
    return ["## Warnings", "", *lines, ""] if lines else []


def _left_out_lines(written):
    notes_files = [item for item in written if "Notes (all)" in item["section"]]
    notes_periods = ", ".join(
        f"{item['form']} {item['period_end']}"
        for item in sorted(notes_files, key=lambda i: i["period_end"])
    )
    return [
        "- **Risk factors are condensed** to their headings plus the first sentence",
        "  of each. The headings carry the substance; the paragraphs beneath are",
        "  templated legal hedging.",
        f"- **Full notes, verbatim, for the newest reports only:** {notes_periods or 'none'}.",
        "  Older 10-Ks and 10-Qs keep their statements but not their notes - the",
        "  newest 10-K repeats the prior year. Within those `Notes` files nothing is",
        "  filtered. For anything else, \"not in these files\" does not mean \"not",
        "  disclosed\"; check the full filing.",
        "- **Business (Item 1) is kept from the newest 10-K only**; it barely",
        "  changes year to year.",
        "- **10-Qs keep only MD&A, the financial statements and their notes** - the",
        "  rest repeats the 10-K nearly verbatim.",
        "- **Proxy keeps its pay and ownership sections, uncut:** executive and",
        "  director pay, equity plans (with the full legal text where it is appended),",
        "  share ownership, related party deals. Meeting logistics, director",
        "  biographies, most board and committee descriptions and auditor fees are",
        "  left out (a `_Full` proxy file is the whole filing).",
        "- **Dropped entirely:** exhibit indexes, signature pages, auditor consents,",
        "  cover-page checkboxes, internal-controls boilerplate, and 10-K items not",
        "  listed above (properties, mine safety, market for equity, etc.).",
        f"- **Caps:** {CORPUS_LIMITS['10-K']} annual, {CORPUS_LIMITS['10-Q']} quarterly, "
        f"{CORPUS_LIMITS['DEF 14A']} proxy, {CORPUS_LIMITS['earnings releases']} releases.",
        "",
        "If you need something that was cut, every file's `source` front-matter field",
        "links to the full filing on EDGAR, and Quartr has the same documents.",
    ]
