"""
Numbers that used to vanish or land under the wrong heading (December 2026).

Every case is the shape of a real filing: tagged numbers inside sentences
(USIO, TNDM, NOVT) and tables wider than ten columns (BLZE).
"""

from filing_downloader.corpus.html import html_to_markdown


def table(*rows):
    return "<table>" + "".join("<tr>" + "".join(row) + "</tr>" for row in rows) + "</table>"


def td(text="", span=1):
    return f'<td colspan="{span}">{text}</td>'


# --- Sentences ---------------------------------------------------------------

def test_tagged_number_inside_a_sentence_is_kept():
    text = html_to_markdown("<p>for at least <ix:nonFraction>20</ix:nonFraction> trading days</p>")
    assert text == "for at least 20 trading days"


def test_bold_number_inside_a_sentence_is_kept():
    text = html_to_markdown("<p>We employ <b>125</b> people.</p>")
    assert "125" in text


def test_line_breaks_in_the_html_source_do_not_break_the_sentence():
    # A cross-reference pushed to the start of a line looks like a heading.
    text = html_to_markdown("<p>as described in\nItem 9A. Controls and\nProcedures below</p>")
    assert text == "as described in Item 9A. Controls and Procedures below"


def test_page_numbers_are_still_removed():
    text = html_to_markdown("<p>First.</p><div>42</div><p><b>43</b></p><p>Second.</p>")
    assert text.split() == ["First.", "Second."]


def test_bold_table_of_contents_link_is_removed():
    assert "Contents" not in html_to_markdown("<p><b>Table of Contents</b></p><p>Text.</p>")


def test_run_in_heading_still_starts_its_own_line():
    text = html_to_markdown("<p><b>Overview.</b> Revenue grew.</p>")
    assert text.splitlines()[0] == "**Overview.**" and "Revenue grew." in text


def test_heading_after_a_bullet_or_number_still_starts_its_own_line():
    text = html_to_markdown("<p>1. <b>Organization and Business</b></p>")
    assert "**Organization and Business**" in text.splitlines()


# --- Tables ------------------------------------------------------------------

def test_dollar_and_plain_rows_share_a_column():
    html = table(
        [td(), td("2026", 3), td("2025", 3)],
        [td("Revenue"), td("$"), td("46,654"), td(), td("$"), td("37,162"), td()],
        [td("Cost"), td("16,816", 2), td(), td("14,091", 2), td()],
        [td("Net loss"), td("$"), td("(2,364"), td(")"), td("$"), td("(3,778"), td(")")])
    lines = html_to_markdown(html).splitlines()
    assert lines[0] == "|  | 2026 | 2025 |"
    assert "| Revenue | $46,654 | $37,162 |" in lines
    assert "| Cost | 16,816 | 14,091 |" in lines
    assert "| Net loss | $(2,364) | $(3,778) |" in lines


def test_percent_sign_joins_its_number():
    html = table([td(), td("2026", 2), td("2025", 2)], [td("Margin"), td("64"), td("%"), td("62"), td("%")])
    assert "| Margin | 64% | 62% |" in html_to_markdown(html)


def test_wide_table_stays_a_table():
    years = [str(2010 + n) for n in range(14)]
    html = table([td()] + [td(y) for y in years], [td("Units")] + [td(str(n + 5)) for n in range(14)])
    text = html_to_markdown(html)
    assert "| Units | " + " | ".join(str(n + 5) for n in range(14)) + " |" in text


def test_wide_span_does_not_shift_the_columns_after_it():
    html = table([td("Q1", 12), td("Q2", 12)], [td("1", 12), td("2", 12)], [td("3", 12), td("4", 12)])
    assert "| Q1 | Q2 |" in html_to_markdown(html) and "| 3 | 4 |" in html_to_markdown(html)


def test_values_from_different_periods_are_never_merged():
    # Neighbouring columns that never overlap are still two periods.
    html = table([td(), td("2026"), td("2025")], [td("A"), td("1"), td()], [td("B"), td(), td("2")])
    text = html_to_markdown(html)
    assert "| A | 1 |  |" in text and "| B |  | 2 |" in text


def test_small_number_in_an_unconverted_table_is_kept():
    # A single-row layout table is left as text; its numbers are not page numbers.
    assert "125" in html_to_markdown(table([td("Stores"), td("125")]))
