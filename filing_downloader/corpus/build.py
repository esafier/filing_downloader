"""
Corpus driver: decides which filings go in, fetches them, dispatches to the
splitters, writes the index.

Two entry points:

  build_corpus    redo everything (add / rebuild). Only .md files inside the
                  corpus folder are ever deleted, and only once their
                  replacements are written.
  refresh_corpus  incremental (the weekly job). Compares EDGAR against the
                  accessions recorded in _ticker.json, processes only new
                  filings, removes the files of filings that fell outside the
                  caps, and regenerates the financials and the index.

Both record what they wrote in profile["accessions"] (see profile.py) so the
next refresh knows which files belong to which filing.
"""

import re
import time
from datetime import date

from ..config import CORPUS_FOLDER_NAME, CORPUS_LIMITS
from .. import edgar, originals
from ..profile import accession_record
from . import verify
from .common import add_warning, period_label, write_whole_filing
from .html import html_to_markdown
from .split_10k import process_10k, _base_fields
from .split_10q import process_10q
from .split_proxy import process_proxy, write_unsorted
from .release import process_earnings_release
from .financials import build_financials_timeseries
from .index import write_index

# The filing kinds a corpus can hold. "8-K" means earnings releases only.
SECTION_FORMS = ("10-K", "10-Q", "DEF 14A")
RELEASE_KIND = "8-K"

# Raise this when a fix changes what the corpus files contain. The next weekly
# refresh then redoes every filing once, so fixes reach old files too.
CORPUS_VERSION = 5


def select_filings(filings, limit):
    """
    Dedupes by fiscal period (an amended 10-K shares its period with the
    original; the LAST filed wins) and caps the count.
    """
    by_period = {}
    for filing in filings:
        period = filing.get("report_date") or filing.get("filing_date")
        existing = by_period.get(period)
        if existing is None or filing.get("filing_date", "") > existing.get("filing_date", ""):
            by_period[period] = filing
    unique = sorted(by_period.values(),
                    key=lambda f: f.get("report_date") or f.get("filing_date"), reverse=True)
    return unique[:limit]


def process_filing(html, meta, out_dir, skip_items=(), include_notes=True):
    """Routes one filing's HTML to the right splitter by form, then checks what it saved."""
    form = meta["form"]
    # Proxies show pay mix and performance as pictures; say where one is missing.
    text = html_to_markdown(html, note_charts=form == "DEF 14A")
    if form == "DEF 14A":
        written = process_proxy(text, meta, out_dir)
    elif form == "10-Q":
        written = process_10q(text, meta, out_dir, include_notes)
    else:
        written = process_10k(text, meta, out_dir, skip_items, include_notes)

    check = _run_check(lambda: verify.check_filing(
        html, text, verify.read_bodies(out_dir, [item["filename"] for item in written]), form,
        business="1" not in skip_items, notes=include_notes, period_end=meta.get("report_date", "")))
    if check.keep_whole:
        # Too long beats incomplete. Written first, so a failure here loses nothing.
        split_files, written = written, []
        filename = f"{meta['ticker']}_{period_label(meta.get('report_date'), form)}_{form}_Full.md"
        write_whole_filing(out_dir, filename, _base_fields(meta), form, [], text, written,
                           reason="; ".join(check.problems).replace('"', "'"))
        remove_files(out_dir, [item["filename"] for item in split_files])
        check.problems = []  # said in the whole filing's own warning
    if check.unsorted:
        write_unsorted(check.unsorted, meta, out_dir, written)
    return _record_check(check, out_dir, written)


def _run_check(run):
    """Runs a check. One that crashes is reported; it never costs the user the filing."""
    try:
        return run()
    except Exception as error:
        return verify.Check(problems=[_could_not_run(error)])


def _could_not_run(error):
    return f"the extraction check could not run ({type(error).__name__}: {verify.plain(str(error))})"


def _record_check(check, out_dir, written):
    """Notes a check's result on the first file of its filing (see _check_result)."""
    if written:
        if check.problems:
            add_warning(out_dir, written[0], "; ".join(check.problems))
        written[0]["check"] = {"partly": check.partly, "figures": check.figures}
    return written


# ------------------------------------------------------------------
# Planning: which filings SHOULD be in the corpus right now
# ------------------------------------------------------------------

def plan_filings(cik, sections, start_year, end_year):
    """
    Asks EDGAR what the corpus should contain: {kind: [filings, newest
    first]} for every kind in the profile's sections, already deduped and
    capped. Light-tier profiles (XBRL only) get an empty plan.
    """
    plan = {}
    for form in SECTION_FORMS:
        if form not in sections:
            continue
        print(f"\n  Finding {form} filings...")
        found = edgar.list_filings(cik, form, start_year, end_year)
        if not found and form == "10-K":
            # A corpus missing its annual report is not worth shipping just
            # because the years were off.
            print("    None in range; widening search to the last 5 years...")
            found = edgar.list_filings(cik, form, end_year - 5, end_year)
        selected = select_filings(found, CORPUS_LIMITS[form])
        print(f"    Found {len(found)}, keeping the {len(selected)} most recent." if selected
              else f"    No {form} found.")
        plan[form] = selected

    if RELEASE_KIND in sections:
        print("\n  Finding earnings releases (8-K Item 2.02)...")
        eight_ks = edgar.list_filings(cik, RELEASE_KIND, start_year, end_year)
        results = [f for f in eight_ks if "2.02" in f.get("items", "")]
        selected = select_filings(results, CORPUS_LIMITS["earnings releases"])
        print(f"    Found {len(results)}, keeping the {len(selected)} most recent." if selected
              else "    No earnings releases found.")
        plan[RELEASE_KIND] = selected
    return plan


def newest_10k_period(plan):
    """Period end of the newest 10-K in the plan, or "" if there is none."""
    tenks = plan.get("10-K") or []
    return tenks[0].get("report_date", "") if tenks else ""


def filing_flags(kind, filing, plan):
    """
    (skip_items, include_notes) for one filing, decided from the whole plan:
    Business (Item 1) and the full notes come from the newest 10-K only; a
    10-Q keeps its notes only if it is newer than that 10-K.
    """
    if kind == "10-K":
        position = next((i for i, f in enumerate(plan.get("10-K", []))
                         if f["accession"] == filing["accession"]), 0)
        return (("1",) if position > 0 else ()), position == 0
    if kind == "10-Q":
        return (), filing.get("report_date", "") > newest_10k_period(plan)
    return (), False


def _role_suffixes(kind, filing, plan):
    """
    (lose, need): filename endings a filing must NOT have and MUST have in
    its current role. Business and the full notes belong to the newest 10-K
    only; a 10-Q keeps its notes only while it is newer than that 10-K.
    """
    skip_items, include_notes = filing_flags(kind, filing, plan)
    notes_ending = "_08N_Notes.md" if kind == "10-K" else "_10-Q_Notes.md"
    lose, need = [], []
    if kind == "10-K":
        (lose if skip_items else need).append("_01_Business.md")
    if kind in ("10-K", "10-Q"):
        (need if include_notes else lose).append(notes_ending)
    return tuple(lose), tuple(need)


def superseded_suffixes(kind, filing, plan):
    """Endings a KEPT filing must lose because a newer 10-K arrived."""
    return _role_suffixes(kind, filing, plan)[0]


def filing_role(kind, filing, plan):
    """
    What this filing is asked to contribute in its current position:
    {"business": newest 10-K, so Item 1 is wanted; "notes": full notes wanted}.
    Stored in the manifest so a later refresh can tell a role that GREW from
    a filing that simply never yields those files.
    """
    skip_items, include_notes = filing_flags(kind, filing, plan)
    return {"business": kind == "10-K" and not skip_items,
            "notes": kind in ("10-K", "10-Q") and include_notes}


def needs_reprocessing(kind, filing, plan, record):
    """
    True when a kept filing's role grew since it was built (it became the
    newest 10-K, or a 10-Q now outranks the newest 10-K). The whole filing
    is then re-downloaded, since the section text is not kept locally.

    Decided from the role recorded at build time, NOT from which files
    exist: some filings never produce a Notes or Business file (no notes
    heading found, or the filing could not be split and is kept _Full), and
    checking files re-downloaded those every single week.

    A record from before roles were stored is assumed to match its current
    role, which is what the build that wrote it used.
    """
    current = filing_role(kind, filing, plan)
    built = record.get("role")
    if built is None:
        record["role"] = current
        return False
    return any(current[key] and not built.get(key, False) for key in current)


# ------------------------------------------------------------------
# Processing one filing
# ------------------------------------------------------------------

def process_one(kind, filing, ticker, company_name, out_dir, plan):
    """
    Downloads and splits one planned filing. Returns the written-file
    records (possibly empty for a release with no usable exhibit). Raises on
    network or parsing failure; the caller decides what that means.
    """
    if kind == RELEASE_KIND:
        found = edgar.find_press_release(filing)
        if found is None:
            print("Skipped (no press release exhibit)")
            return []
        exhibit, url = found
        time.sleep(0.2)
        html = edgar.fetch_document(url, timeout=60)
        meta = {"ticker": ticker, "company": company_name, "filed": filing["filing_date"],
                "accession": filing["accession"], "url": url, "exhibit": exhibit}
        originals.save(kind, meta, html, filing_role(kind, filing, plan))
        return process_release(html, meta, out_dir)

    skip_items, include_notes = filing_flags(kind, filing, plan)
    html = edgar.fetch_document(filing["filing_url"])
    meta = {
        "ticker": ticker, "company": company_name, "form": kind,
        "report_date": filing.get("report_date", ""),
        "filed": filing.get("filing_date", ""),
        "accession": filing.get("accession", ""),
        "url": filing["filing_url"],
    }
    originals.save(kind, meta, html, filing_role(kind, filing, plan))
    return process_filing(html, meta, out_dir, skip_items, include_notes)


def process_release(html, meta, out_dir):
    """Saves one earnings release and checks it."""
    written = process_earnings_release(html, meta, out_dir)
    if written:
        name = written[0]["filename"]
        check = _run_check(lambda: verify.check_release(html, verify.read_bodies(out_dir, [name])[name]))
        _record_check(check, out_dir, written)
    return written


def recheck_original(original, out_dir):
    """
    Runs a stored original (see originals.py) through today's code into
    out_dir. Returns (problems, why it was only partly checked or "").
    """
    kind, meta, role = original["kind"], original["meta"], original["role"]
    if kind == RELEASE_KIND:
        written = process_release(original["html"], meta, out_dir)
    else:
        skip_items = ("1",) if kind == "10-K" and not role["business"] else ()
        written = process_filing(original["html"], meta, out_dir, skip_items, role["notes"])
    result = _check_result(written)
    return result["problems"], result["partly"]


def _check_result(files):
    """What the accession record keeps of a filing's check, from its written files."""
    found = next((item["check"] for item in files if "check" in item), {"partly": "", "figures": {}})
    return {"problems": [item["warning"] for item in files if item.get("warning")], **found}


def _describe(kind, filing):
    if kind == RELEASE_KIND:
        return f"release filed {filing.get('filing_date', '?')}"
    return f"{kind} (period end {filing.get('report_date', '?')})"


def _process_planned(plan, ticker, company_name, out_dir, todo, written, records, errors, warnings):
    """
    Runs process_one over (kind, filing) pairs, collecting written records
    and accession records. One bad filing never sinks the run; it is noted
    in errors and retried next time because it is not recorded. A filing kept
    whole because a key section was not found is noted in warnings; it IS
    recorded, since fetching the same document again would change nothing.
    """
    added = []
    for kind, filing in todo:
        print(f"    Processing {_describe(kind, filing)}...", end=" ")
        try:
            files = process_one(kind, filing, ticker, company_name, out_dir, plan)
        except Exception as error:
            print(f"Failed ({error})")
            errors.append(f"{_describe(kind, filing)}: {error}")
            time.sleep(0.5)
            continue
        written.extend(files)
        names = [item["filename"] for item in files]
        added.extend(names)
        records.append(accession_record(kind, filing, names, role=filing_role(kind, filing, plan),
                                        version=CORPUS_VERSION, check=_check_result(files)))
        if files:
            print(f"Done ({len(files)} file(s))")
        elif kind != RELEASE_KIND:
            print("Done (nothing written)")
        for item in files:
            if item.get("warning"):
                print(f"      WARNING: {item['warning']}")
                warnings.append(f"{_describe(kind, filing)}: {item['warning']}")
        time.sleep(0.5)  # be polite to SEC.gov
    return added


# ------------------------------------------------------------------
# Financials, index, bookkeeping
# ------------------------------------------------------------------

def _financials_filename(ticker):
    return f"{ticker}_00_Financials_Timeseries.md"


def _financials_record(path, cik, text, warning):
    """The index entry for the time series, which has no front matter."""
    return {
        "filename": path.name, "chars": len(text),
        "section": "Derived financial statements", "form": "XBRL",
        "period_end": "multi-period",
        "source": f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
        "accession": "", "warning": warning,
    }


def _add_financials(cik, ticker, company_name, out_dir, written):
    """Regenerates the XBRL time series. Always rewritten; never stale."""
    print("\n  Building financial statement time series from SEC XBRL...", end=" ")
    path = out_dir / _financials_filename(ticker)
    financials, warning = build_financials_timeseries(cik, ticker, company_name)
    if not financials:
        print("Skipped (no XBRL data).")
        if path.exists():
            path.unlink()
        return
    path.write_text(financials, encoding="utf-8")
    written.append(_financials_record(path, cik, financials, warning))
    print("Done!" + (f"\n      WARNING: {warning}" if warning else ""))


def _limits_used(plan, records):
    """
    Counts for the index's Coverage block, from the filings that actually
    produced files (a failed download is planned but not counted).
    """
    used = {}
    for kind in plan:
        key = "earnings releases" if kind == RELEASE_KIND else kind
        used[key] = sum(1 for rec in records if rec["form"] == kind and rec["files"])
    return used


def read_file_record(path):
    """
    Rebuilds an index record from a corpus file's YAML front matter, so kept
    files can be listed without re-downloading anything.
    """
    text = path.read_text(encoding="utf-8")
    fields, body = {}, text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            for line in text[3:end].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    value = value.strip()
                    if len(value) >= 2 and value[0] == value[-1] == '"':
                        value = value[1:-1]
                    fields[key.strip()] = value
            body = text[end + 4:]
    return {
        "filename": path.name, "chars": len(body.strip()),
        "section": fields.get("section", ""), "form": fields.get("form", ""),
        "period_end": fields.get("period_end", ""), "filed": fields.get("filed", ""),
        "source": fields.get("source", ""), "accession": fields.get("accession", ""),
        "warning": fields.get("warning", ""),
    }


def remove_files(out_dir, names):
    """Deletes the named corpus files that exist; returns what went."""
    removed = []
    for name in names:
        path = out_dir / name
        if path.exists():
            path.unlink()
            removed.append(name)
    return removed


def diff_filings(plan, records, out_dir):
    """
    Compares the plan with the accession records from the last run.

    Returns (new, kept, dropped):
      new      [(kind, filing)] planned filings with no record, or whose
               recorded files are missing on disk (re-processed)
      kept     [(kind, filing, record)] planned and fully present
      dropped  [record] recorded filings no longer planned (fell outside the
               cap or the year window, or superseded by an amendment)
    """
    existing = {rec["accession"]: rec for rec in records if isinstance(rec, dict)}
    planned = set()
    new, kept = [], []
    for kind, filings in plan.items():
        for filing in filings:
            planned.add(filing["accession"])
            record = existing.get(filing["accession"])
            if record is not None and all((out_dir / name).exists() for name in record["files"]):
                kept.append((kind, filing, record))
            else:
                new.append((kind, filing))
    dropped = [rec for acc, rec in existing.items() if acc not in planned]
    return new, kept, dropped


def _remove_leftovers(out_dir, keep):
    """Clears .md files a full build did not write. Anything else is left alone."""
    for existing in out_dir.iterdir():
        if existing.is_file() and existing.suffix.lower() == ".md":
            if existing.name not in keep:
                existing.unlink()
        else:
            print(f"  NOTE: leaving non-Markdown file in place: {existing.name}")


def _year_range(profile):
    end_year = date.today().year
    return end_year - int(profile.get("years_back", 3)), end_year


def _banner(title, profile, out_dir, start_year, end_year):
    print("\n" + "-" * 60)
    print(f"  {title} ({profile['tier']} tier)")
    print("-" * 60)
    print(f"  Output: {out_dir}")
    print(f"  Sections: {', '.join(profile['sections'])}; searching {start_year}-{end_year}")


SERIES_CHECK = re.compile(r"> \*\*CHECK:\*\* [^\n]*\n\n")


def _check_series_file(ticker, out_dir, written, records):
    """
    Compares the time series with the newest filings and writes any problem
    into the file itself, above the tables. Returns the problems.
    """
    item = next((i for i in written if i["filename"] == _financials_filename(ticker)), None)
    if item is None:
        return []
    path = out_dir / item["filename"]
    text = SERIES_CHECK.sub("", path.read_text(encoding="utf-8"))  # it may be last run's file
    newest = []
    for form in ("10-K", "10-Q"):
        latest = max((r for r in records if r["form"] == form), key=lambda r: r["report_date"], default=None)
        figures = (latest or {}).get("check", {}).get("figures")
        if figures:
            newest.append({"form": form, "report_date": latest["report_date"], "figures": figures})
    try:
        problems = verify.check_series(text, newest)
    except Exception as error:
        problems = [_could_not_run(error)]
    notes = "".join(f"> **CHECK:** {problem}\n\n" for problem in problems)
    before, heading, tables = text.partition("\n## ")
    text = before + "\n" + notes + heading.lstrip("\n") + tables if heading else text + "\n\n" + notes
    path.write_text(text, encoding="utf-8")
    item["chars"] = len(text)
    item["warning"] = "; ".join(filter(None, [item.get("warning"), *problems]))
    return ([item["warning"]] if item["warning"] else [])


def _summarise_checks(profile, records, series_problems, warnings):
    """
    The folder's check result, kept in the profile for the refresh line, the
    index and the next run. "new" holds what the last run did not know yet.
    """
    problems = [f"{_describe(record['form'], {'filing_date': record['filed'], **record})}: {problem}"
                for record in records for problem in record.get("check", {}).get("problems", [])]
    problems += [f"financial time series: {problem}" for problem in series_problems] + warnings
    partly = [f"{_describe(record['form'], {'filing_date': record['filed'], **record})}: {record['check']['partly']}"
              for record in records if record.get("check", {}).get("partly")]
    known = profile.get("checks", {}).get("problems", [])
    with_files = [record for record in records if record["files"]]
    return {"filings": sum("check" in record for record in with_files),
            "unchecked": sum("check" not in record for record in with_files),
            "partly": partly, "problems": problems,
            "new": [problem for problem in problems if problem not in known]}


def _finish(plan, written, out_dir, profile, records, company_folder):
    series_problems = _check_series_file(profile["ticker"], out_dir, written, records)
    warnings = folder_warnings(company_folder, profile, plan, records)
    profile["checks"] = _summarise_checks(profile, records, series_problems, warnings)
    write_index(out_dir, profile["ticker"], profile["company"], written,
                _limits_used(plan, records), tier=profile["tier"],
                company_folder=company_folder, warnings=warnings, checks=profile["checks"])
    profile["accessions"] = sorted(records, key=lambda r: r.get("filed", ""), reverse=True)
    originals.keep_only(profile["ticker"], [record["accession"] for record in records])


# ------------------------------------------------------------------
# Warnings about the folder as a whole
# ------------------------------------------------------------------

GENERIC_NAME_WORDS = {"inc", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc",
                      "holdings", "holding", "group", "the", "and", "class", "sa", "nv", "de"}


def names_disagree(folder_name, company_name):
    """
    True when the folder and the SEC company share no real word, which means
    the ticker belongs to someone else ("STC - Stack Capital" was filled with
    Stewart Information Services). A renamed company also trips this.
    """
    def words(name):
        cleaned = re.sub(r"[^a-z0-9 ]", "", name.lower().replace("-", " "))
        return [w for w in cleaned.split() if w not in GENERIC_NAME_WORDS]
    folder_words = words(folder_name.split(" - ", 1)[-1])
    company_words = words(company_name)
    if not folder_words or not company_words:
        return False
    # Joined up too, so "Inter Parfums" matches "INTERPARFUMS".
    if "".join(folder_words)[:6] == "".join(company_words)[:6]:
        return False
    return not set(folder_words) & set(company_words)


def folder_warnings(company_folder, profile, plan, records):
    """Problems no single file can carry. They go at the top of the index."""
    warnings = []
    if names_disagree(company_folder.name, profile["company"]):
        warnings.append(f"This folder is named \"{company_folder.name}\" but {profile['ticker']} at the SEC "
                        f"is {profile['company']}. Check it is the right company before using any "
                        "figure here.")
    reports = [form for form in ("10-K", "10-Q") if form in plan]
    if reports and not any(plan[form] for form in reports):
        warnings.append(f"No {' or '.join(reports)} on EDGAR for this company (foreign filers use 20-F, "
                        "40-F and 6-K, which are not downloaded). Use Quartr for its reports.")
    empty = [r["filed"] for r in records if r["form"] == RELEASE_KIND and not r["files"]]
    if empty:
        warnings.append(f"No press release could be found in the earnings 8-K(s) filed "
                        f"{', '.join(sorted(empty))}. Use Quartr for those.")
    return warnings


# ------------------------------------------------------------------
# Entry points
# ------------------------------------------------------------------

def _update(company_folder, profile, redo_all):
    """
    The one path behind build and refresh. redo_all processes every planned
    filing again; otherwise only new ones.

    Nothing is deleted until its replacement is written. If EDGAR fails part
    way through, the old files and their records stay and are retried.
    """
    ticker, company_name, cik = profile["ticker"], profile["company"], int(profile["cik"])
    sections = set(profile["sections"])
    start_year, end_year = _year_range(profile)
    out_dir = company_folder / CORPUS_FOLDER_NAME

    plan = plan_filings(cik, sections, start_year, end_year)  # raises before anything is touched
    out_dir.mkdir(parents=True, exist_ok=True)
    written, records, errors, removed, warnings = [], [], [], [], []
    if "XBRL" in sections:
        try:
            _add_financials(cik, ticker, company_name, out_dir, written)
        except Exception as error:
            print(f"Failed ({error})")
            errors.append(f"financials: {error}")
            path = out_dir / _financials_filename(ticker)
            if path.exists():  # last run's file is still there, so still list it
                written.append(_financials_record(path, cik, path.read_text(encoding="utf-8"), ""))

    old_records = {rec["accession"]: rec for rec in profile.get("accessions", [])
                   if isinstance(rec, dict)}
    new, kept, dropped = diff_filings(plan, profile.get("accessions", []), out_dir)
    first_time = [(kind, filing) for kind, filing in new if filing["accession"] not in old_records]
    redo = [(kind, filing) for kind, filing in new if filing["accession"] in old_records]
    print(f"\n  {len(new)} new filing(s) to process:" if new else "\n  No new filings.")

    # New filings go first. One that fails is taken out of the working plan,
    # so the filings it would have replaced keep their files until it arrives.
    have = {kind: list(filings) for kind, filings in plan.items()}
    failed_kinds, added = set(), []

    def process(kind, filing):
        added.extend(_process_planned(have, ticker, company_name, out_dir, [(kind, filing)],
                                      written, records, errors, warnings))
        return bool(records) and records[-1]["accession"] == filing["accession"]

    def keep_as_is(record):
        """Keeps a record and lists whichever of its files are still there."""
        records.append(record)
        written.extend(read_file_record(out_dir / name) for name in record["files"]
                       if (out_dir / name).exists())

    for kind, filing in first_time:
        if not process(kind, filing):
            failed_kinds.add(kind)
            have[kind].remove(filing)

    for kind, filing, record in kept:
        # Made by older code, or its role grew (this 10-K is now the newest):
        # rebuild it whole.
        outdated = record.get("version", 0) < CORPUS_VERSION
        if redo_all or outdated or needs_reprocessing(kind, filing, have, record):
            redo.append((kind, filing))
            continue
        endings = superseded_suffixes(kind, filing, have)
        stale = [name for name in record["files"] if endings and name.endswith(endings)]
        removed.extend(remove_files(out_dir, stale))
        record["files"] = [name for name in record["files"] if name not in stale]
        record["role"] = filing_role(kind, filing, have)  # a shrunk role is the new baseline
        keep_as_is(record)
        if stale and "check" in record:  # a warning goes when the file that carried it goes
            left = [read_file_record(out_dir / name)["warning"] for name in record["files"]]
            record["check"]["problems"] = [warning for warning in left if warning]

    if redo:
        print(f"\n  {len(redo)} saved filing(s) to redo:")
    for kind, filing in redo:
        old = old_records[filing["accession"]]
        if process(kind, filing):
            in_use = {item["filename"] for item in written}
            removed.extend(remove_files(out_dir, [n for n in old["files"] if n not in in_use]))
        else:
            keep_as_is(old)

    for record in dropped:
        if record["form"] in failed_kinds:
            keep_as_is(record)  # its replacement did not download
        else:
            removed.extend(remove_files(out_dir, record["files"]))

    _finish(plan, written, out_dir, profile, records, company_folder)
    return written, {"added": added, "removed": removed, "errors": errors, "warnings": warnings}


def build_corpus(company_folder, profile):
    """
    Redoes the whole corpus per the profile, then deletes any other .md file
    in the corpus folder. Updates profile["accessions"]. Returns the number
    of files written including the index.
    """
    out_dir = company_folder / CORPUS_FOLDER_NAME
    _banner("BUILDING CORPUS", profile, out_dir, *_year_range(profile))
    written, summary = _update(company_folder, profile, redo_all=True)
    if not summary["errors"]:  # after a failure, an unlisted file may be the only copy
        _remove_leftovers(out_dir, {item["filename"] for item in written}
                          | {f"{profile['ticker']}_00_INDEX.md"})

    total_chars = sum(item["chars"] for item in written)
    print("\n" + "=" * 60)
    print(f"  CORPUS BUILT: {len(written) + 1} file(s)")
    print(f"  Size: {total_chars:,} chars (roughly {total_chars // 4:,} tokens)")
    print(f"  Folder: {out_dir}")
    for message in summary["errors"]:
        print(f"  ERROR: {message}")
    print(f"  {verify.result_line(profile['checks'])}")
    print("=" * 60)
    return len(written) + 1


def refresh_corpus(company_folder, profile):
    """
    Incremental update: only new filings are downloaded, existing section
    files keep their names, filings that fell outside the caps lose their
    files, and the financials and index are regenerated. A corpus made by
    older code is redone once in full (see CORPUS_VERSION).

    Updates profile["accessions"]. Returns a summary dict:
      {"added": [filenames], "removed": [filenames], "errors": [messages],
       "warnings": [messages]}
    """
    out_dir = company_folder / CORPUS_FOLDER_NAME
    _banner("REFRESHING CORPUS", profile, out_dir, *_year_range(profile))
    _, summary = _update(company_folder, profile, redo_all=False)
    print(f"\n  REFRESHED {profile['ticker']}: {len(summary['added'])} file(s) added, "
          f"{len(summary['removed'])} removed, {len(summary['errors'])} error(s), "
          f"{len(summary['warnings'])} warning(s)")
    return summary
