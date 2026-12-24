"""
What the user sees of the extraction check (refresh line, log, index), the
stored originals, and the offline "check" command.
"""

import gzip
import json

import pytest

from filing_downloader import cli, edgar, originals
from filing_downloader.config import CORPUS_FOLDER_NAME
from filing_downloader.corpus import build, verify
from filing_downloader.corpus.html import html_to_markdown
from filing_downloader.profile import load_profile, new_profile, save_profile
from test_verify import tenk

TENK = {"form": "10-K", "accession": "K1", "report_date": "2025-12-31", "filing_date": "2026-02-15",
        "filing_url": "https://sec.test/K1", "items": "", "cik": 1}
SERIES = """# TST

counts are in millions throughout.

## Income statement - annual

| Line item | 2025-12-31 |
| --- | --- |
| Revenue | {revenue} |
| Net income | 9.9 |

## Balance sheet

| Line item | 2025-12-31 |
| --- | --- |
| Total assets | 55.3 |

## Cash flow - annual

| Line item | 2025-12-31 |
| --- | --- |
| Operating cash flow | 12.3 |
"""


@pytest.fixture
def ticker(tmp_path, monkeypatch):
    """A TST folder whose one 10-K comes from state["html"] instead of the SEC."""
    folder = tmp_path / "Tickers" / "TST - Test Co"
    folder.mkdir(parents=True)
    save_profile(folder, new_profile("TST", "Test Co", 1, "full", ["10-K", "XBRL"]))
    state = {"folder": folder, "root": folder.parent, "html": tenk(), "revenue": "81.2", "plan": [TENK]}
    monkeypatch.setattr(build, "plan_filings", lambda *a: {"10-K": list(state["plan"])})
    monkeypatch.setattr(edgar, "fetch_document", lambda url, timeout=90: state["html"])
    monkeypatch.setattr(build, "build_financials_timeseries",
                        lambda *a: (SERIES.format(revenue=state["revenue"]), ""))
    monkeypatch.setattr(build.time, "sleep", lambda seconds: None)
    state["refresh"] = lambda: cli.refresh_one(folder, root=folder.parent)
    state["index"] = lambda: (folder / CORPUS_FOLDER_NAME / "TST_00_INDEX.md").read_text(encoding="utf-8")
    return state


# --- One clear line ---------------------------------------------------------

def test_good_refresh_says_checks_ok(ticker):
    assert "| CHECKS OK (1 filing)" in ticker["refresh"]()
    assert "1 filing compared with the SEC original, no problems" in ticker["index"]()


def test_problem_is_spelled_out_once_then_counted(ticker):
    ticker["revenue"] = "18.2"
    first, second = ticker["refresh"](), ticker["refresh"]()
    assert "| CHECK: " in first and "Revenue" in first and "81.2" in first
    assert "Revenue" not in second and "OK" not in second
    assert "1 known problem" in second
    assert "81.2" in ticker["index"]()  # still in the index every time


def test_series_problem_is_written_in_the_series_file_once(ticker):
    ticker["revenue"] = "18.2"
    ticker["refresh"]()
    ticker["refresh"]()
    text = (ticker["folder"] / CORPUS_FOLDER_NAME / "TST_00_Financials_Timeseries.md").read_text(encoding="utf-8")
    assert text.count("**CHECK:**") == 1
    assert text.index("**CHECK:**") < text.index("## Income statement")


def test_old_series_file_is_not_marked_twice_when_the_sec_is_down(ticker, monkeypatch):
    ticker["revenue"] = "18.2"
    ticker["refresh"]()

    def down(*args):
        raise edgar.EdgarError("no answer")
    monkeypatch.setattr(build, "build_financials_timeseries", down)
    ticker["refresh"]()
    text = (ticker["folder"] / CORPUS_FOLDER_NAME / "TST_00_Financials_Timeseries.md").read_text(encoding="utf-8")
    assert text.count("**CHECK:**") == 1


def test_partly_checked_filing_is_named_in_the_index(ticker):
    ticker["html"] = tenk().replace("ix:nonFraction", "span").replace("ix:nonNumeric", "div")
    assert "CHECKS OK (1 filing, 1 only partly checked)" in ticker["refresh"]()
    assert "Only partly checked: 10-K (period end 2025-12-31)" in ticker["index"]()


def test_split_problem_reaches_the_line_and_later_refreshes(ticker):
    ticker["html"] = tenk().replace("Item 7.", "Part of")  # no MD&A heading: kept whole
    assert "MD&A (Item 7) not found" in ticker["refresh"]()
    assert "1 known problem" in ticker["refresh"]()


# --- Stored originals ----------------------------------------------------------

def test_originals_are_stored_and_removed_with_the_filing(ticker):
    ticker["refresh"]()
    stored = list(originals.stored("TST"))
    assert [path.name for path in stored] == ["K1.json.gz"]
    record = originals.read(stored[0])
    assert record["html"] == ticker["html"] and record["kind"] == "10-K"
    ticker["plan"] = [dict(TENK, accession="K2", report_date="2026-12-31", filing_date="2027-02-15")]
    ticker["html"] = tenk().replace("2025", "2026")
    ticker["refresh"]()
    assert [path.name for path in originals.stored("TST")] == ["K2.json.gz"]


def test_a_full_disk_does_not_stop_the_refresh(ticker, monkeypatch):
    def full(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(gzip, "compress", full)
    assert "CHECKS OK" in ticker["refresh"]()


# --- python downloader.py check -------------------------------------------------

def test_check_command_passes_without_the_internet(ticker, monkeypatch, capsys):
    ticker["refresh"]()
    monkeypatch.setattr(edgar, "_get", None)
    assert cli.main(["check"]) == 0
    assert "1 stored filing(s) checked, 0 with problems" in capsys.readouterr().out


def test_check_command_catches_a_code_change_that_loses_text(ticker, monkeypatch, capsys):
    ticker["refresh"]()
    monkeypatch.setattr(build, "html_to_markdown", lambda html, **kwargs: "\n".join(
        line for line in html_to_markdown(html).splitlines() if "Net income" not in line))
    assert cli.main(["check", "TST"]) == 1
    out = capsys.readouterr().out
    assert "Net income for the year" in out and "1 with problems" in out


def test_check_command_does_not_touch_the_saved_files(ticker):
    ticker["refresh"]()
    before = {p: p.stat().st_mtime_ns for p in ticker["folder"].rglob("*") if p.is_file()}
    cli.main(["check"])
    assert before == {p: p.stat().st_mtime_ns for p in ticker["folder"].rglob("*") if p.is_file()}


def test_check_command_with_nothing_stored_says_so(capsys):
    assert cli.main(["check"]) == 1
    assert "No stored originals" in capsys.readouterr().out


# --- Cover page year --------------------------------------------------------------

def test_a_year_alone_on_its_line_is_not_a_page_number():
    text = html_to_markdown("<body><div>For the period ended</div><div>September 30,</div><div>2026</div>"
                            "<div>14</div></body>")
    assert "2026" in text and "14" not in text


def test_problem_leaves_with_the_file_that_carried_it(ticker, monkeypatch):
    """A newer 10-K removes the old one's Notes file; the index must not count a warning nobody can find."""
    monkeypatch.setattr(verify, "check_filing", lambda *a, **k: verify.Check(problems=["a lost row"]))
    ticker["refresh"]()
    monkeypatch.setattr(verify, "check_filing", lambda *a, **k: verify.Check())
    newer = dict(TENK, accession="K2", report_date="2026-12-31", filing_date="2027-02-15")
    ticker["plan"] = [newer, TENK]
    ticker["refresh"]()
    problems = load_profile(ticker["folder"])["checks"]["problems"]
    listed = ticker["index"]().count("a lost row")
    assert listed == sum("a lost row" in problem for problem in problems)
