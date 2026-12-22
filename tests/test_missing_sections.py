"""
Sections that used to vanish silently (December 2026, found on NOVT, LXU, QMCO).

Each test copies the shape of a real filing that lost its MD&A, its
statements or its pay discussion.
"""

import pytest

from filing_downloader.corpus import build
from filing_downloader.corpus.html import html_to_markdown
from filing_downloader.corpus.index import write_index
from filing_downloader.corpus.split_10k import split_by_item, process_10k, TENK_ITEM_ORDER
from filing_downloader.corpus.split_10q import process_10q
from filing_downloader.corpus.split_proxy import split_proxy, process_proxy

FILLER = ("Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 12 + "\n") * 4  # ~2,800 chars


def bold(text):
    return f'<span style="font-weight:bold">{text}</span>'


def meta(form="10-K"):
    return {"ticker": "TST", "company": "Test Co", "form": form, "report_date": "2025-12-31",
            "filed": "2026-02-15", "accession": "0000000000-26-000001", "url": "https://sec.test/doc.htm"}


def names(written):
    return {item["filename"].split("_", 2)[2] for item in written}


# --- Headings split across neighbouring bold spans (NOVT, LXU) ---------------

def test_heading_split_mid_word_across_bold_spans_is_rejoined():
    text = html_to_markdown(f"<p>{bold('Ite')}{bold('m 8. ')}{bold('Financial Statements')}</p>")
    assert text == "**Item 8. Financial Statements**"


def test_heading_split_inside_one_bold_parent_is_rejoined():
    text = html_to_markdown('<p style="font-weight:700"><span>Ite</span><span>m 7. MD&amp;A</span></p>')
    assert text == "**Item 7. MD&A**"


def test_item_number_and_title_in_separate_spans_keep_a_space():
    # Without the space "Item 1" + "Business" would read as "Item 1B".
    text = html_to_markdown(f"<p>{bold('Item 1')}{bold('Business')}</p>")
    assert text == "**Item 1 Business**"


def test_bold_paragraphs_are_not_joined_to_each_other():
    text = html_to_markdown(f"<p>{bold('Overview')}</p><p>{bold('Revenue')}</p>")
    assert text.split() == ["**Overview**", "**Revenue**"]


def test_long_bold_run_still_keeps_its_short_pieces_as_headings():
    # Risk factor headings can be one long bold sentence in several spans.
    first, second = "We depend on one supplier. " * 6, "Losing it would hurt us. " * 6
    text = html_to_markdown(f"<p>{bold(first)}{bold(second)}</p>")
    assert text.count("**") == 4


# --- Plain-text cross-references that start a line (QMCO, LXU) ---------------

def test_plain_cross_reference_does_not_displace_bold_headings():
    text = "\n".join([
        "**Item 1A. Risk Factors**", FILLER,
        "a material weakness, as described in", "Item 9A. Controls and", "Procedures", FILLER,
        "**Item 7. MD&A**", "as discussed in", "Item 8. Financial Statements", FILLER,
        "**Item 8. Financial Statements**", FILLER,
        "**Item 9A. Controls and Procedures**", FILLER,
    ])
    sections = split_by_item(text, TENK_ITEM_ORDER)
    assert list(sections) == ["1A", "7", "8", "9A"]
    assert "material weakness" in sections["1A"]["text"]


def test_filing_with_plain_headings_still_splits():
    text = "\n".join(["Item 1. Business", FILLER, "Item 7. MD&A", FILLER, "Item 8. Financials", FILLER])
    assert list(split_by_item(text, TENK_ITEM_ORDER)) == ["1", "7", "8"]


# --- Statements placed after Item 16 (LXU) -----------------------------------

def test_statements_after_item_16_are_used_when_item_8_is_a_stub(tmp_path):
    text = "\n".join([
        "**Item 7. MD&A**", FILLER,
        "**Item 8. Financial Statements**", "See the index on page F-1.",
        "**Item 15. Exhibits**", FILLER,
        "**Item 16. Form 10-K Summary**", "None.", "CONSOLIDATED BALANCE SHEETS", FILLER, FILLER,
        "| Net cash provided by operating activities | 10 |",
        "**Notes to Consolidated Financial Statements**", FILLER,
    ])
    written = process_10k(text, meta(), tmp_path)
    body = (tmp_path / "TST_FYE2025-12-31_10-K_08_Financials.md").read_text(encoding="utf-8")
    assert "CONSOLIDATED BALANCE SHEETS" in body
    assert "10-K_08N_Notes.md" in names(written)


# --- A missing key section keeps the whole filing and says so ----------------

def test_10k_without_mda_is_kept_whole_with_a_warning(tmp_path):
    text = "\n".join(["**Item 1. Business**", FILLER, "**Item 8. Financials**", FILLER])
    written = process_10k(text, meta(), tmp_path)
    assert names(written) == {"10-K_Full.md"}
    assert "MD&A" in written[0]["warning"]


def test_10k_whose_mda_is_only_a_pointer_is_kept_whole(tmp_path):
    pointer = "The discussion is in our Annual Report, Exhibit 13. " * 12  # > 500 chars, no substance
    text = "\n".join(["**Item 1. Business**", FILLER, "**Item 7. MD&A**", pointer,
                      "**Item 8. Financials**", FILLER])
    assert names(process_10k(text, meta(), tmp_path)) == {"10-K_Full.md"}


def test_10k_without_statements_is_kept_whole_with_a_warning(tmp_path):
    text = "\n".join(["**Item 1. Business**", FILLER, "**Item 7. MD&A**", FILLER])
    written = process_10k(text, meta(), tmp_path)
    assert names(written) == {"10-K_Full.md"}
    assert "Financial Statements" in written[0]["warning"]


def test_10q_without_mda_is_kept_whole_with_a_warning(tmp_path):
    text = "\n".join(["**PART I**", "**Item 1. Financial Statements**", FILLER,
                      "**Item 4. Controls**", FILLER])
    written = process_10q(text, meta("10-Q"), tmp_path)
    assert names(written) == {"10-Q_Full.md"}
    assert "MD&A" in written[0]["warning"]


def test_10q_without_an_item_1_heading_keeps_the_statements(tmp_path):
    # WLTH: the statements start straight after the table of contents.
    text = "\n".join(["CONDENSED CONSOLIDATED BALANCE SHEETS", FILLER,
                      "**Notes to Condensed Consolidated Financial Statements**", FILLER,
                      "**Item 2. MD&A**", FILLER, "**Item 4. Controls**", FILLER])
    written = process_10q(text, meta("10-Q"), tmp_path)
    assert names(written) == {"10-Q_Financials.md", "10-Q_Notes.md", "10-Q_MDA.md"}


def test_complete_10k_has_no_warning(tmp_path):
    text = "\n".join(["**Item 1. Business**", FILLER, "**Item 7. MD&A**", FILLER,
                      "**Item 8. Financials**", FILLER])
    assert not any(item.get("warning") for item in process_10k(text, meta(), tmp_path))


# --- The warning reaches the refresh summary and the index -------------------

def test_warning_survives_in_the_file_and_reaches_the_index(tmp_path):
    text = "\n".join(["**Item 1. Business**", FILLER, "**Item 8. Financials**", FILLER])
    written = process_10k(text, meta(), tmp_path)
    reread = build.read_file_record(tmp_path / written[0]["filename"])  # what a later refresh sees
    assert reread["warning"] == written[0]["warning"]
    write_index(tmp_path, "TST", "Test Co", [reread], {}, prior_work=[])
    assert written[0]["warning"] in (tmp_path / "TST_00_INDEX.md").read_text(encoding="utf-8")


def test_refresh_reports_warnings_without_retrying(tmp_path, monkeypatch):
    tenk = {"form": "10-K", "accession": "A1", "report_date": "2025-12-31", "filing_date": "2026-02-15",
            "filing_url": "https://sec.test/A1", "items": "", "cik": 1}
    html = f"<p>{bold('Item 1. Business')}</p><p>{FILLER}</p><p>{bold('Item 8. Financials')}</p><p>{FILLER}</p>"
    monkeypatch.setattr(build, "plan_filings", lambda *a: {"10-K": [tenk]})
    monkeypatch.setattr(build.edgar, "fetch_document", lambda url, timeout=90: html)
    monkeypatch.setattr(build.time, "sleep", lambda s: None)
    profile = {"ticker": "TST", "company": "Test Co", "cik": "1", "tier": "full", "sections": ["10-K"]}
    first = build.refresh_corpus(tmp_path, profile)
    assert "MD&A" in first["warnings"][0]
    assert first["errors"] == []
    assert build.refresh_corpus(tmp_path, profile)["added"] == []


# --- Proxy pay discussion (NOVT, TNDM, IA) -----------------------------------

def test_pay_discussion_is_not_cut_up_by_keywords_inside_it():
    text = "\n".join([
        "**Corporate Governance**", FILLER,
        "**Compensation Discussion and Analysis**", FILLER,
        "**Role of the Board of Directors**", "ROLE TEXT", FILLER,
        "**Pay Versus Performance Alignment**", "ALIGNMENT TEXT", FILLER,
        "**Compensation Committee Report**", "REPORT TEXT",
        "**Summary Compensation Table**", FILLER,
    ])
    cda = split_proxy(text)["CDA"]
    assert "ROLE TEXT" in cda and "ALIGNMENT TEXT" in cda
    assert "REPORT TEXT" not in cda


def test_running_page_header_does_not_restart_sections():
    page = "**Compensation Discussion and Analysis**\n"  # printed at the top of every page
    text = (page + FILLER + page + FILLER + page + FILLER
            + "**Summary Compensation Table**\nFIRST\n" + FILLER + page + "SECOND\n" + FILLER + page + FILLER)
    sections = split_proxy(text)
    assert len(sections["CDA"]) > 3 * len(FILLER) * 0.95
    assert "SECOND" in sections["SummaryComp"]


def test_long_pay_discussion_is_not_truncated():
    text = ("**Compensation Discussion and Analysis**\n" + FILLER * 20 + "LAST LINE\n"
            + "**Summary Compensation Table**\n" + FILLER)
    assert "LAST LINE" in split_proxy(text)["CDA"]


def test_table_and_its_narrative_are_kept_together():
    # NOVT, QMCO: the longer narrative used to replace the table itself.
    text = "\n".join(["**Summary Compensation Table**", "THE TABLE", FILLER,
                      "**Narrative to Summary Compensation Table**", FILLER, FILLER])
    assert "THE TABLE" in split_proxy(text)["SummaryComp"]


def test_audit_report_and_appendix_do_not_replace_governance():
    # QMCO: the audit report plus appendices ran longer than the real section.
    text = "\n".join(["**Corporate Governance**", "REAL GOVERNANCE", FILLER,
                      "**Security Ownership of Certain Beneficial Owners**", FILLER,
                      "**Report of the Audit Committee of the Board of Directors**", "APPENDIX", FILLER * 5])
    sections = split_proxy(text)
    assert "REAL GOVERNANCE" in sections["Governance"]
    assert not any("APPENDIX" in body for body in sections.values())


def test_proxy_that_lists_a_pay_discussion_we_cannot_find_is_kept_whole(tmp_path):
    # LXU: the heading is not bold, but the table of contents promises one.
    text = "\n".join(["| Compensation Discussion and Analysis | 35 |", "**Corporate Governance**", FILLER,
                      "PAY TEXT", "**Summary Compensation Table**", FILLER])
    written = process_proxy(text, meta("DEF 14A"), tmp_path)
    assert names(written) == {"DEF14A_Full.md"}
    assert "Compensation Discussion and Analysis" in written[0]["warning"]


def test_proxy_that_says_it_has_no_pay_discussion_is_split_normally(tmp_path):
    # VIP: smaller companies may leave it out, and say so in a sentence.
    text = "\n".join(["**Corporate Governance**", FILLER,
                      "we have not included a compensation discussion and analysis of our programs.",
                      "**Summary Compensation Table**", FILLER])
    written = process_proxy(text, meta("DEF 14A"), tmp_path)
    assert names(written) == {"DEF14A_Governance.md", "DEF14A_SummaryComp.md"}
