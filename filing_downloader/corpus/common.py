"""
Pieces shared by every splitter: file assembly, period labels, the
statements/notes split and the optional MD&A trim.
"""

import re

from ..config import CONDENSE_MDA

# Top line of every notes file. Tells the reader nothing was filtered, so a
# missing topic means the company did not disclose it, not that it was cut.
NOTES_HEADER = "_All notes to the financial statements, verbatim. Nothing filtered._\n\n"


def front_matter(fields):
    """Builds the YAML block that makes each file self-describing."""
    lines = ["---"]
    for key, value in fields.items():
        if value is None or value == "":
            continue
        text = str(value)
        if any(ch in text for ch in ':#"') or text.startswith(" "):
            text = '"' + text.replace('"', "'") + '"'
        lines.append(f"{key}: {text}")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def period_label(report_date, form):
    """
    Unambiguous period label for filenames, from the period-end date.

    Deliberately NOT a guessed fiscal year: NVIDIA's year ending January 2025
    is "fiscal 2025", Target's year ending February 2025 is "fiscal 2024".
    No rule gets both right, and a wrong label means a wrong citation.
    """
    if not report_date or len(report_date) < 10:
        return "UnknownPeriod"
    return f"{'QE' if form == '10-Q' else 'FYE'}{report_date}"


def write_section(out_dir, filename, meta_fields, body, written):
    """Writes one corpus file and records it for the index."""
    path = out_dir / filename
    body = body.strip()
    path.write_text(front_matter(meta_fields) + body + "\n", encoding="utf-8")
    written.append({
        "filename": filename,
        "chars": len(body),  # same measure read_file_record uses on a refresh
        "section": meta_fields.get("section", ""),
        "form": meta_fields.get("form", ""),
        "period_end": meta_fields.get("period_end", ""),
        "filed": meta_fields.get("filed", ""),
        "source": meta_fields.get("source", ""),
        "accession": meta_fields.get("accession", ""),
        "warning": meta_fields.get("warning", ""),
    })


def add_warning(out_dir, item, message):
    """
    Adds a warning to a file that is already written, in its front matter and
    in its record, so it survives later refreshes like any other warning.
    """
    item["warning"] = "; ".join(filter(None, [item.get("warning"), message])).replace('"', "'")
    path = out_dir / item["filename"]
    head, body = path.read_text(encoding="utf-8").split("\n---", 1)
    lines = [line for line in head.splitlines() if not line.startswith("warning:")]
    path.write_text("\n".join([*lines, f'warning: "{item["warning"]}"']) + "\n---" + body, encoding="utf-8")


def write_whole_filing(out_dir, filename, base_fields, form, missing, text, written, reason=""):
    """
    Keeps a filing uncut because a section it must have was not found (or,
    with missing empty, because no sections were found at all), or for
    another reason in words. The warning goes in the front matter, so the
    index still shows it after later refreshes, and in the record, so the run
    reports it.
    """
    what = " and ".join(missing) if missing else "Section headings"
    warning = f"{reason or f'{what} not found in this {form}'}; whole filing kept instead"
    write_section(out_dir, filename,
                  dict(base_fields, section=f"{form} (unsplit)", warning=warning),
                  f"_{warning}._\n\n" + text, written)


# Where the notes begin. Matches "Note 1.", "NOTE 1 -", "(1) Organization",
# "1. Summary of Significant Accounting Policies", and the header "Notes to
# Consolidated Financial Statements". A bare "(1)" is not enough: that is how
# footnotes under a statement start.
FIRST_NOTE_TITLE = r"(organization|summary|basis|description|nature|business|significant|general|the\s+company)\b"
NOTES_START = re.compile(
    r"^\**\s*(notes?\s+to\s+(the\s+)?(consolidated\s+|condensed\s+)*"
    r"(unaudited\s+)?financial\s+statements"
    r"|note\s*1\b"
    r"|\(\s*1\s*\)\s*" + FIRST_NOTE_TITLE +
    r"|1\s*[\.\-]\s*" + FIRST_NOTE_TITLE + r")",
    re.IGNORECASE,
)

# A row of the cash flow statement, which always comes before the notes.
CASH_FLOW_ROW = re.compile(r"^\|.*\boperating\s+activities\b", re.IGNORECASE)


def split_statements_and_notes(item_text):
    """
    Splits the financial statements section into (statements, notes).

    Every note is kept verbatim. Splitting at ONE point means the two files
    can never overlap or leave a gap. If the start of the notes cannot be
    found, notes comes back None and the statements keep everything.

    The split never lands before the cash flow statement: older filings keep
    only the statements half, so a split that is too early loses statements.
    """
    lines = item_text.splitlines()
    earliest = next((i for i, line in enumerate(lines) if CASH_FLOW_ROW.match(line)), 0)
    for index, line in enumerate(lines):
        if index < earliest or not NOTES_START.match(line.strip()):
            continue
        statements = "\n".join(lines[:index]).strip()
        # A match this early is the section's own table of contents, not the
        # real start of the notes; keep looking.
        if len(statements) > 2000:
            return statements, "\n".join(lines[index:]).strip()
    return item_text, None


def condense_mda(text):
    """
    Optional MD&A trim, controlled by config.CONDENSE_MDA.

    Keeps every table and heading; trims running prose to its first two
    sentences, where management states the direction and the driver.
    """
    output = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            output.append("")
            continue
        if stripped.startswith("|") or stripped.startswith("**"):
            output.append(line)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", stripped)
        output.append(" ".join(sentences[:2]))

    header = (
        "_MD&A prose trimmed to the first two sentences per paragraph; all "
        "tables and headings kept in full. Set CONDENSE_MDA=False in config.py "
        "for the complete text._\n"
    )
    return header + "\n".join(output).strip()


def maybe_condense_mda(text):
    """Applies the MD&A trim only when the config flag is on."""
    return condense_mda(text) if CONDENSE_MDA else text
