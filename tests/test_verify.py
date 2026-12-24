"""
The extraction check: does it notice when something in the SEC original is not
in the saved files, and stay quiet when nothing is wrong?

The filings here are made up. Real ones are in test_real_filings.py.
"""

import pytest

from filing_downloader.corpus import build, verify
from filing_downloader.corpus.html import html_to_markdown

SENTENCE = "The {topic} of the company changed for reason number {n}, which management explains in some detail here. "


def prose(topic, count=30):
    return "".join(f"<p>{SENTENCE.format(topic=topic, n=n)}</p>" for n in range(count))


def fact(name, value, context="year"):
    return f'<ix:nonFraction name="us-gaap:{name}" contextRef="{context}" scale="3">{value}</ix:nonFraction>'


def row(label, name, new, old, context="year"):
    return (f"<tr><td>{label}</td><td>{fact(name, new, context)}</td>"
            f"<td>{fact(name, old, 'before')}</td></tr>")


HEADER = """<ix:header><xbrli:context id="year"><xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate>
<xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="now"><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:context id="segment"><xbrli:entity><xbrli:segment><xbrldi:explicitMember>x</xbrldi:explicitMember>
</xbrli:segment></xbrli:entity><xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate>
<xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context></ix:header>"""

STATEMENTS = ("<table>" + row("Net sales of all products", "Revenues", "81,234", "71,234")
              + row("Net income for the year", "NetIncomeLoss", "9,871", "8,871")
              + row("Total assets at year end", "Assets", "55,321", "44,321", "now")
              + row("Net cash provided by operating activities", "NetCashProvidedByUsedInOperatingActivities",
                    "12,345", "11,345") + "</table>")
NOTES = ("<p><b>Note 1. Organization</b></p>"
         '<ix:nonNumeric name="us-gaap:DebtDisclosureTextBlock" contextRef="year">'
         + "".join(f"<p>The term loan number {n} had a balance of ${fact('DebtInstrumentCarryingAmount', f'{n},500')} "
                   "thousand at the end of the year.</p>" for n in range(1, 30)) + "</ix:nonNumeric>")


def tenk(statements=STATEMENTS, notes=NOTES):
    return (f"<html><body>{HEADER}<p>Annual report cover page of the company</p>"
            f"<p><b>Item 1. Business</b></p>{prose('business')}"
            f"<p><b>Item 2. Properties</b></p>{prose('property')}"
            f"<p><b>Item 7. Management's Discussion</b></p>{prose('margin')}"
            f"<p><b>Item 8. Financial Statements</b></p>{prose('audit opinion', 25)}{statements}{notes}"
            f"<p><b>Item 9A. Controls and Procedures</b></p>{prose('control')}</body></html>")


def meta(form="10-K"):
    return {"ticker": "TST", "company": "Test Co", "form": form, "report_date": "2025-12-31",
            "filed": "2026-02-15", "accession": "0000000000-26-000001", "url": "https://sec.test/doc.htm"}


def saved(tmp_path):
    """{file name: text under the front matter}"""
    return verify.read_bodies(tmp_path, [path.name for path in tmp_path.glob("*.md")])


@pytest.fixture
def good(tmp_path):
    """(html, converted text, saved files) of a 10-K that was split correctly."""
    html = tenk()
    build.process_filing(html, meta(), tmp_path)
    return html, html_to_markdown(html), saved(tmp_path)


def check(html, text, files, form="10-K", business=True, notes=True):
    return verify.check_filing(html, text, files, form, business=business, notes=notes,
                               period_end="2025-12-31")


def damaged(files, ending, start, stop):
    """The saved files with the text between two phrases cut out of one of them."""
    name = next(name for name in files if name.endswith(ending))
    body = files[name]
    begin, end = body.index(start), body.index(stop)
    assert begin < end
    return dict(files, **{name: body[:begin] + body[end:]})


# --- 10-K and 10-Q -----------------------------------------------------------

def test_a_complete_10k_passes(good):
    result = check(*good)
    assert result.problems == []
    assert result.partly == ""


def test_a_row_the_converter_lost_is_reported(good):
    html, text, files = good
    lost = "Net income for the year"
    text = "\n".join(line for line in text.splitlines() if lost not in line)
    result = check(html, text, files)
    assert len(result.problems) == 1 and lost in result.problems[0]


def test_tagged_note_missing_from_the_files_is_reported(good):
    html, text, files = good
    result = check(html, text, damaged(files, "Notes.md", "The term loan number 10 ", "The term loan number 15 "))
    assert result.keep_whole and "missing" in result.problems[0]


def test_statements_saved_in_the_wrong_file_are_reported(good):
    html, text, files = good
    names = {name.split("_10-K_")[1]: name for name in files}
    mda, statements = names["07_MDA.md"], names["08_Financials.md"]
    moved = dict(files, **{mda: files[mda] + files[statements], statements: "nothing here"})
    result = check(html, text, moved)
    assert result.keep_whole and any("wrong file" in problem for problem in result.problems)


def test_a_hole_in_the_mda_is_reported(good):
    html, text, files = good
    result = check(html, text, damaged(files, "07_MDA.md", "The margin of the company changed for reason number 10,",
                                       "The margin of the company changed for reason number 15,"))
    assert result.keep_whole and "MD&A" in result.problems[0]


def test_an_mda_that_stops_early_is_reported(good):
    html, text, files = good
    name = next(name for name in files if name.endswith("07_MDA.md"))
    cut = files[name][:files[name].index("The margin of the company changed for reason number 20,")]
    result = check(html, text, dict(files, **{name: cut}))
    assert result.keep_whole and "MD&A" in result.problems[0]


def test_older_10k_without_business_and_notes_passes(tmp_path):
    html = tenk()
    build.process_filing(html, meta(), tmp_path, skip_items=("1",), include_notes=False)
    result = check(html, html_to_markdown(html), saved(tmp_path), business=False, notes=False)
    assert result.problems == []


def test_a_filing_without_tags_is_only_partly_checked(tmp_path):
    html = tenk().replace("ix:nonFraction", "span").replace("ix:nonNumeric", "div")
    build.process_filing(html, meta(), tmp_path)
    result = check(html, html_to_markdown(html), saved(tmp_path))
    assert result.problems == [] and "no SEC tags" in result.partly


def test_an_item_named_only_on_the_contents_page_is_not_a_heading(good):
    """HAWK and WLTH print MD&A under a heading of their own; only the contents page says "Item 7"."""
    html, text, files = good
    html = html.replace("<p><b>Item 7. Management's Discussion</b></p>", "").replace(
        "<p>Annual report cover", "<p>Item 7. Management's Discussion 31</p><p>Item 9. Other 40</p><p>Annual report cover")
    result = check(html, text + "\nItem 7. Management's Discussion 31\nItem 9. Other 40", files)
    assert result.problems == [] and "MD&A" in result.partly


def test_page_furniture_is_not_a_loss(good):
    html, text, files = good
    html = html.replace("</p>", "</p><p>Table of Contents</p>", 3).replace("</body>", "<p>12 Table of Contents</p></body>")
    assert check(html, text, files).problems == []


# --- What happens when the check fails ----------------------------------------

def test_a_10k_that_fails_is_kept_whole(tmp_path, monkeypatch):
    real = build.process_10k

    def splitter_that_loses_notes(text, *args, **kwargs):
        return real("\n".join(line for line in text.splitlines() if "term loan number 1" not in line), *args, **kwargs)
    monkeypatch.setattr(build, "process_10k", splitter_that_loses_notes)
    written = build.process_filing(tenk(), meta(), tmp_path)
    assert [item["filename"] for item in written] == ["TST_FYE2025-12-31_10-K_Full.md"]
    assert [path.name for path in tmp_path.iterdir()] == ["TST_FYE2025-12-31_10-K_Full.md"]
    assert "whole filing kept" in written[0]["warning"]
    assert "term loan number 12" in (tmp_path / written[0]["filename"]).read_text(encoding="utf-8")


def test_a_check_that_crashes_does_not_lose_the_filing(tmp_path, monkeypatch):
    def crash(*args, **kwargs):
        raise ValueError("odd markup")
    monkeypatch.setattr(verify, "check_filing", crash)
    written = build.process_filing(tenk(), meta(), tmp_path)
    assert len(written) == 4
    assert "could not run" in written[0]["warning"]


def test_a_warning_added_later_is_in_the_file_and_survives_a_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "check_filing", lambda *a, **k: verify.Check(problems=['a "quoted" loss: 5 rows']))
    written = build.process_filing(tenk(), meta(), tmp_path)
    again = build.read_file_record(tmp_path / written[0]["filename"])
    assert "loss: 5 rows" in written[0]["warning"]
    assert again["warning"] == written[0]["warning"]
    assert again["chars"] == written[0]["chars"]


# --- Proxies -------------------------------------------------------------------

PAY_TABLE = ("<table><tr><td>Name</td><td>Salary</td><td>Stock awards</td><td>Total</td></tr>"
             "<tr><td>Pat Lee, chief executive</td><td>500,000</td><td>900,000</td><td>1,400,000</td></tr></table>")
LOST_PLEA = ("<p>The share reserve would be exhausted within a year, and the burn rate has been 3 percent.</p>"
             "<p>Without new shares under the equity plan we could not grant restricted stock units.</p>") * 4
VOTING = ("<p>If you are a beneficial owner of shares held in street name, your broker votes for you.</p>"
          "<p>We pay the cost of soliciting proxies, and our directors receive no extra compensation.</p>") * 4


def proxy(extra):
    return (f"<html><body><p><b>Questions about the Annual Meeting</b></p>{extra}"
            f"<p><b>Executive Compensation</b></p><p><b>Summary Compensation Table</b></p>{PAY_TABLE}"
            f"{prose('salary', 5)}</body></html>")


def test_dropped_pay_text_is_kept_in_its_own_file(tmp_path):
    written = build.process_filing(proxy(LOST_PLEA), meta("DEF 14A"), tmp_path)
    extra = [item for item in written if item["filename"].endswith("_Unsorted.md")]
    assert len(extra) == 1
    assert "share reserve would be exhausted" in (tmp_path / extra[0]["filename"]).read_text(encoding="utf-8")
    assert not extra[0]["warning"]


def test_voting_instructions_are_still_left_out(tmp_path):
    written = build.process_filing(proxy(VOTING), meta("DEF 14A"), tmp_path)
    assert not any("Unsorted" in item["filename"] for item in written)


def test_contents_page_is_not_pay_text(tmp_path):
    contents = "".join(f"<p>{title} {page}</p>" for title, page in [
        ("Executive Officers", 11), ("Equity Awards and Vesting", 23), ("Severance and Change in Control", 31),
        ("Incentive Plan Proposal", 44), ("Director Retainers", 52), ("Related Party Transactions", 60),
        ("Beneficially Owned Shares", 66), ("Stock Options", 71)])
    written = build.process_filing(proxy(contents), meta("DEF 14A"), tmp_path)
    assert not any("Unsorted" in item["filename"] for item in written)


def test_a_lot_of_homeless_pay_text_is_a_problem(tmp_path):
    written = build.process_filing(proxy(LOST_PLEA * 40), meta("DEF 14A"), tmp_path)
    assert "fits no section" in " ".join(item["warning"] for item in written)


# --- Earnings releases -----------------------------------------------------------

def test_release_that_lost_a_row_is_reported():
    html = f"<html><body><p>Company reports results for the quarter</p>{STATEMENTS}</body></html>"
    body = html_to_markdown(html)
    assert verify.check_release(html, body).problems == []
    short = "\n".join(line for line in body.splitlines() if "Total assets" not in line)
    assert "Total assets" in verify.check_release(html, short).problems[0]


def test_release_wrapper_is_not_a_loss():
    html = ("<DOCUMENT><TYPE>EX-99.1<SEQUENCE>2<FILENAME>tst-ex991_results.htm<TEXT><html><body>"
            "<p>Company reports results for the quarter</p></body></html>")
    assert verify.check_release(html, "Company reports results for the quarter").problems == []


# --- Time series against the filings ------------------------------------------------

SERIES = """## Income statement - annual

| Line item (USD millions unless noted) | 2024-12-31 | 2025-12-31 |
| --- | --- | --- |
| Revenue | 71.2 | {revenue} |
| Net income | 8.9 | 9.9 |

## Balance sheet

| Line item (USD millions unless noted) | 2025-12-31 |
| --- | --- |
| Total assets | 55.3 |

## Cash flow - annual

| Line item (USD millions unless noted) | 2025-12-31 |
| --- | --- |
| Operating cash flow | 12.3 |
"""


def test_key_figures_are_read_from_the_tags(good):
    figures = check(*good).figures
    assert figures["annual"]["Net income"] == [9_871_000.0]
    assert figures["instant"]["Total assets"] == [55_321_000.0]


def test_figures_of_one_segment_are_not_the_companys(good):
    html, text, files = good
    html = html.replace("</body>", f"<p>Net sales of one segment were {fact('Revenues', '4,000', 'segment')}</p></body>")
    assert check(html, text, files).figures["annual"]["Revenue"] == [81_234_000.0]


@pytest.mark.parametrize("revenue, wrong", [("81.2", False), ("18.2", True), ("", True)])
def test_time_series_is_compared_with_the_newest_filing(good, revenue, wrong):
    record = {"form": "10-K", "report_date": "2025-12-31", "figures": check(*good).figures}
    problems = verify.check_series(SERIES.format(revenue=revenue), [record])
    assert bool(problems) == wrong
    if wrong:
        assert "Revenue" in problems[0] and "81.2" in problems[0]


def test_fourth_quarter_figures_in_a_10k_are_not_compared(good):
    """TNDM tags its fourth quarter in the 10-K; the quarterly table has no Q4 on purpose."""
    figures = dict(check(*good).figures, quarterly={"Revenue": [20_000_000.0]})
    record = {"form": "10-K", "report_date": "2025-12-31", "figures": figures}
    assert verify.check_series(SERIES.format(revenue="81.2"), [record]) == []


def test_time_series_that_ends_before_the_newest_filing(good):
    record = {"form": "10-K", "report_date": "2026-12-31", "figures": check(*good).figures}
    assert "2026-12-31" in verify.check_series(SERIES.format(revenue="81.2"), [record])[0]


SHARES = """## Income statement - quarterly

| Line item (USD millions unless noted) | 2025-09-30 |
| --- | --- |
| Net income | 20.0 |
| Diluted EPS (USD) | 1.70 |
| Diluted shares (millions) | {shares} |
"""


@pytest.mark.parametrize("shares, wrong", [("11.8", False), ("0.012", True), ("11,800.0", True)])
def test_share_count_1000_times_off_is_flagged(shares, wrong):
    """JAKK's own filing tags its share count 1,000 times too small."""
    problems = verify.check_series(SHARES.format(shares=shares), [])
    assert bool(problems) == wrong
    if wrong:
        assert "2025-09-30" in problems[0] and shares in problems[0]


def test_several_wrong_share_counts_make_one_sentence():
    text = """## Income statement - quarterly

| Line item | 2025-03-31 | 2025-06-30 | 2025-09-30 |
| --- | --- | --- | --- |
| Net income | 20.0 | 21.0 | 22.0 |
| Diluted EPS (USD) | 1.70 | 1.80 | 1.90 |
| Diluted shares (millions) | 0.012 | 11.7 | 0.012 |
"""
    problems = verify.check_series(text, [])
    assert len(problems) == 1
    assert "2025-03-31, 2025-09-30" in problems[0] and "2025-06-30" not in problems[0]


def test_problem_sentences_are_plain_ascii(good):
    """The weekly job prints them to a cp1252 log, where a checkbox character would crash the run."""
    html, text, files = good
    html = html.replace("</body>", "<p>\u2610 Management\u2019s lost paragraph \u200b about nothing much</p></body>")
    problem = check(html, text, files).problems[0]
    assert problem.isascii() and "Management's lost paragraph" in problem


def test_a_lost_row_starting_with_index_is_reported(good):
    html, text, files = good
    html = html.replace("</body>", "<table><tr><td>Index fund investments</td><td>5,200</td></tr></table></body>")
    assert "Index fund investments" in check(html, text, files).problems[0]


def test_table_rows_without_closing_tags_do_not_swallow_the_text_after_them():
    """Legal HTML that some hand-made releases use."""
    html = ("<body><table><tr><td>Net revenue for the quarter<tr><td>Net income for the quarter<td>5,000</table>"
            "<p>The outlook for next year is unchanged.</p></body>")
    assert [unit.text for unit in verify.read_units(html)] == [
        "Net revenue for the quarter", "Net income for the quarter 5,000", "The outlook for next year is unchanged."]
    assert verify.check_release(html, html_to_markdown(html)).problems == []
