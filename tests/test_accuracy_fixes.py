"""
Fixes from the December 2026 audit: statements cut at a footnote, mixed units,
mislabelled lines, foreign filers, and refreshes that lost or never fixed files.
"""

from datetime import date

import pytest

from filing_downloader import edgar
from filing_downloader.corpus import build, financials as F
from filing_downloader.corpus.common import split_statements_and_notes
from filing_downloader.corpus.index import write_index
from filing_downloader.corpus.release import process_earnings_release
from filing_downloader.corpus.split_proxy import split_proxy, process_proxy
from test_refresh import filing, stub_process_one, ticker_folder  # noqa: F401 (fixture)

FILLER = "Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 50 + "\n"


# --- Statements / notes split ------------------------------------------------

def test_footnote_under_a_statement_is_not_note_1():
    # BLZE, NOVT: everything after the footnote was lost for older filings.
    text = (FILLER + "(1) Weighted average shares reflect the conversion.\n"
            "| Net cash provided by operating activities | 10 |\n"
            "**Notes to Consolidated Financial Statements**\n" + FILLER)
    statements, notes = split_statements_and_notes(text)
    assert "operating activities" in statements
    assert notes.startswith("**Notes to Consolidated")


def test_notes_reference_before_the_cash_flow_statement_is_not_the_split():
    text = (FILLER + "Notes to Consolidated Financial Statements\n"
            "| Net cash provided by operating activities | 10 |\n**Note 1. Organization**\n" + FILLER)
    statements, notes = split_statements_and_notes(text)
    assert "operating activities" in statements and notes.startswith("**Note 1.")


# --- Financials time series --------------------------------------------------

def annual(end, val, form="10-K"):
    return {"start": f"{end[:4]}-01-01", "end": end, "val": val, "form": form, "filed": end}


def instant(end, val, form="10-K"):
    return {"end": end, "val": val, "form": form, "filed": end}


def test_small_values_are_shown_in_millions_like_the_rest_of_the_row():
    assert F.format_value(825_000, "USD") == "0.825"
    assert F.format_value(-39_000, "USD") == "-0.039"
    assert F.format_value(1_100_000, "USD") == "1.1"
    assert F.format_value(950_000, "shares") == "0.950"
    assert F.format_value(1.234, "USD/shares") == "1.23"


def test_g_and_a_is_not_labelled_sg_and_a():
    facts = {"facts": {"us-gaap": {"GeneralAndAdministrativeExpense": {
        "units": {"USD": [annual("2025-12-31", 9e6)]}}}}}
    table, _ = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "annual", 6)
    assert "| G&A expense | 9.0 |" in table and "SG&A" not in table


def test_ifrs_filer_uses_its_own_tags_and_currency():
    facts = {"facts": {"ifrs-full": {
        "Assets": {"units": {"GBP": [instant("2025-12-31", 15e9, "20-F")]}},
        "Revenue": {"units": {"GBP": [annual("2025-12-31", 9.5e9, "20-F")]}}}}}
    table, _ = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "annual", 6)
    assert "(GBP millions unless noted)" in table and "| Revenue | 9,500.0 |" in table
    assert F.coverage_warning(facts, date(2026, 12, 22)) == ""


def test_old_series_says_it_is_out_of_date():
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [annual("2012-12-31", 1e9)]}}}}}
    warning = F.coverage_warning(facts, date(2026, 12, 22))
    assert "OUT OF DATE" in warning and "2012-12-31" in warning


# --- EDGAR client ------------------------------------------------------------

class Reply:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


@pytest.fixture
def replies(monkeypatch):
    queue = []
    monkeypatch.setattr(edgar.requests, "get", lambda *a, **k: queue.pop(0))
    monkeypatch.setattr(edgar.time, "sleep", lambda s: None)
    return queue


def test_brief_outage_is_retried(replies):
    replies += [Reply(503), Reply(200, "ok")]
    assert edgar.fetch_document("https://sec.test/x") == "ok"


def test_outage_is_not_mistaken_for_no_financial_data(replies):
    replies += [Reply(503), Reply(503), Reply(503)]
    with pytest.raises(edgar.EdgarError):
        edgar.fetch_company_facts(1)
    replies += [Reply(404)]
    assert edgar.fetch_company_facts(1) is None


def exhibit_rows(*rows):
    return Reply(200, "<table>" + "".join(
        f"<tr><td>1</td><td>d</td><td><a href='/{name}'>x</a></td><td>{kind}</td></tr>"
        for kind, name in rows) + "</table>")


def test_press_release_filed_as_exhibit_10_is_found(replies):
    eight_k = filing("8-K", "0001-26-1", "2026-10-20")
    replies += [exhibit_rows(("8-K", "cover.htm"), ("EX-10.1", "ex10.htm"))]
    assert edgar.find_press_release(eight_k) == ("EX-10.1", "https://www.sec.gov/ex10.htm")
    replies += [exhibit_rows(("EX-10.1", "contract.htm"), ("EX-99.1", "release.htm"))]
    assert edgar.find_press_release(eight_k)[0] == "EX-99.1"


def test_a_contract_in_exhibit_10_is_not_saved_as_a_release(tmp_path):
    meta = {"ticker": "TST", "filed": "2026-10-23", "exhibit": "EX-10.1"}
    release = f"<p>TEST CO REPORTS THIRD QUARTER RESULTS</p><p>{FILLER}</p>"
    contract = f"<p>EMPLOYMENT AGREEMENT</p><p>Results for the year. {FILLER}</p>"
    assert process_earnings_release(contract, meta, tmp_path) == []
    assert len(process_earnings_release(release, meta, tmp_path)) == 1


# --- Refresh -----------------------------------------------------------------

def test_files_from_older_code_are_redone_once(ticker_folder):  # noqa: F811
    ticker_folder["plan"] = {"10-K": [filing("10-K", "K1", "2025-12-31")]}
    profile, folder = ticker_folder["profile"], ticker_folder["folder"]
    build.refresh_corpus(folder, profile)
    profile["accessions"][0].pop("version")  # what an existing _ticker.json looks like
    assert build.refresh_corpus(folder, profile)["added"] != []
    assert build.refresh_corpus(folder, profile)["added"] == []


@pytest.mark.parametrize("entry_point", [build.refresh_corpus, build.build_corpus])
def test_failed_download_keeps_the_old_files(ticker_folder, monkeypatch, entry_point):  # noqa: F811
    ticker_folder["plan"] = {"10-K": [filing("10-K", "K1", "2025-12-31")]}
    profile, folder, corpus = (ticker_folder[k] for k in ("profile", "folder", "corpus"))
    build.refresh_corpus(folder, profile)
    before = {p.name for p in corpus.iterdir()}
    profile["accessions"][0].pop("version")

    def fail(*args):
        raise RuntimeError("status 503")
    monkeypatch.setattr(build, "process_one", fail)
    entry_point(folder, profile)
    assert {p.name for p in corpus.iterdir()} == before
    assert "TST_FYE2025-12-31_10-K_07_MDA.md" in (corpus / "TST_00_INDEX.md").read_text(encoding="utf-8")

    monkeypatch.setattr(build, "process_one", stub_process_one)  # EDGAR is back
    assert build.refresh_corpus(folder, profile)["added"] != []


def test_rebuild_clears_files_nothing_refers_to(ticker_folder):  # noqa: F811
    ticker_folder["plan"] = {"10-K": [filing("10-K", "K1", "2025-12-31")]}
    ticker_folder["corpus"].mkdir()
    (ticker_folder["corpus"] / "TST_OLD.md").write_text("x", encoding="utf-8")
    build.build_corpus(ticker_folder["folder"], ticker_folder["profile"])
    assert not (ticker_folder["corpus"] / "TST_OLD.md").exists()
    assert (ticker_folder["corpus"] / "TST_FYE2025-12-31_10-K_07_MDA.md").exists()


# --- Wrong company, empty corpus, and the index ------------------------------

@pytest.mark.parametrize("folder,company,expected", [
    ("STC - Stack Capital", "STEWART INFORMATION SERVICES CORP", True),
    ("KE - KE Holdings", "Kimball Electronics, Inc.", True),
    ("IPAR - Inter Parfums", "INTERPARFUMS INC", False),
    ("BCO - The Brink's Company", "BRINKS CO", False),
    ("CHRW - C.H. Robinson", "C. H. ROBINSON WORLDWIDE, INC.", False),
])
def test_names_disagree(folder, company, expected):
    assert build.names_disagree(folder, company) is expected


def test_folder_warnings_cover_foreign_filers_and_missing_releases(tmp_path):
    folder = tmp_path / "TST - Test Co"
    profile = {"ticker": "TST", "company": "Test Co"}
    records = [{"form": "8-K", "filed": "2026-10-23", "files": []}]
    text = " ".join(build.folder_warnings(folder, profile, {"10-K": [], "10-Q": []}, records))
    assert "20-F" in text and "2026-10-23" in text
    assert build.folder_warnings(folder, profile, {}, []) == []  # light tier


def test_index_puts_warnings_first_and_does_not_send_readers_to_memos_first(tmp_path):
    write_index(tmp_path, "TST", "Test Co", [], {}, prior_work=[], warnings=["Wrong company"])
    text = (tmp_path / "TST_00_INDEX.md").read_text(encoding="utf-8")
    assert text.index("Wrong company") < text.index("## Files")
    assert "before starting new work so views stay consistent" not in text


# --- Proxy -------------------------------------------------------------------

def test_topic_in_two_places_keeps_both():
    text = "\n".join(["**Corporate Governance**", "FIRST PART", FILLER,
                      "**Security Ownership of Management**", FILLER,
                      "**Proposal 1 - Election of Directors**", "SECOND PART", FILLER])
    governance = split_proxy(text)["Governance"]
    assert "FIRST PART" in governance and "SECOND PART" in governance


def test_section_over_the_limit_is_cut_with_a_warning(tmp_path):
    meta = {"ticker": "TST", "form": "DEF 14A", "report_date": "2026-06-05"}
    written = process_proxy("**Corporate Governance**\n" + FILLER * 40, meta, tmp_path)
    assert "cut at 60,000" in written[0]["warning"]


def test_proxy_is_labelled_by_filing_date(tmp_path):
    # EDGAR's period for a proxy is a meeting date or a year end (WLTH, TNDM).
    meta = {"ticker": "TST", "form": "DEF 14A", "report_date": "2026-01-31", "filed": "2026-05-20"}
    written = process_proxy("**Corporate Governance**\n" + FILLER * 4, meta, tmp_path)
    assert written[0]["filename"].startswith("TST_FILED2026-05-20_DEF14A_")
