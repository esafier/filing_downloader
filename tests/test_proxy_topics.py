"""
The proxy keeps everything on pay and ownership, uncut, and drops the rest.
Each case copies the layout of a real filing.
"""

import pytest

from filing_downloader.corpus.html import CHART_NOTE, html_to_markdown
from filing_downloader.corpus.split_proxy import missing_tables, process_proxy, split_proxy

FILLER = ("Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 12 + "\n") * 4  # ~2,800 chars
PAY_TABLE = "| Name | Year | Salary ($) | Stock Awards ($) | Total ($) |"
DIRECTOR_TABLE = "| Name | Fees Earned or Paid in Cash ($) | Total ($) |"
OWNER_TABLE = "| Name of Beneficial Owner | Shares | Percent of Class |"
META = {"ticker": "TST", "form": "DEF 14A", "report_date": "2026-06-05", "filed": "2026-04-20"}


def proxy(*lines):
    return "\n".join(lines)


@pytest.mark.parametrize("heading, section", [
    ("**Stock Ownership**", "Ownership"),                             # TNDM
    ("**Share Ownership**", "Ownership"),                             # PTRN
    ("Share Ownership of Management and 5% Stockholders", "Ownership"),  # PTRN, not bold
    ("**Compensation of Directors**", "DirectorComp"),                # IA
    ("**Non-Employee Director Compensation Policy**", "DirectorComp"),
    ("**EXECUTIVE COMPENSATION**", "SummaryComp"),                    # VIP
    ("**Pay vs. Performance**", "PayVersusPerformance"),              # QMCO
    ("**Equity Compensation Plan Information**", "EquityPlans"),
    ("**Certain Relationships and Related Transactions**", "RelatedParty"),  # JAKK
    ("| Advisory Vote to Approve Named Executive Officer Compensation |", "SummaryComp"),  # LXU
])
def test_pay_and_ownership_headings_are_recognised(heading, section):
    text = proxy("**Corporate Governance**", FILLER, heading, "WANTED", FILLER, "**Householding**", FILLER)
    assert "WANTED" in split_proxy(text)[section]


def test_board_meeting_and_auditor_sections_are_left_out():
    text = proxy("**How do I vote?**", "DROP", FILLER, "**Election of Directors**", "DROP", FILLER,
                 "**Corporate Governance**", "DROP", FILLER, "**Audit Committee**", "DROP", FILLER,
                 "**Security Ownership**", OWNER_TABLE, FILLER,
                 "**Audit Fees**", "DROP", FILLER, "**Stockholder Proposals**", "DROP", FILLER)
    sections = split_proxy(text)
    assert set(sections) == {"Ownership"}
    assert "DROP" not in sections["Ownership"]


def test_long_sections_are_never_cut(tmp_path):
    text = proxy("**Security Ownership**", FILLER * 60, "LAST LINE")
    written = process_proxy(text, META, tmp_path)
    assert "LAST LINE" in (tmp_path / written[0]["filename"]).read_text(encoding="utf-8")


def test_key_table_under_an_unknown_heading_is_kept():
    text = proxy("**Board Matters**", FILLER, "**Our Board at Work**", DIRECTOR_TABLE, "| Jane | 50,000 | 50,000 |")
    assert "Jane" in split_proxy(text)["DirectorComp"]


def test_missing_key_table_is_reported(tmp_path):
    written = process_proxy(proxy("**Security Ownership**", OWNER_TABLE, FILLER), META, tmp_path)
    assert "no summary compensation table or director pay table" in written[0]["warning"]


def test_no_warning_when_every_key_table_is_there():
    text = proxy("**Executive Compensation**", PAY_TABLE, "**Director Compensation**", DIRECTOR_TABLE,
                 "**Security Ownership**", OWNER_TABLE)
    assert missing_tables(split_proxy(text)) == []


def test_page_footer_does_not_end_a_section():
    # LXU: every page ends "63 Proxy Statement LSB Industries, Inc."
    text = proxy("**Security Ownership**", FILLER, "**63 Proxy Statement LSB Industries, Inc.**", "NEXT PAGE",
                 "**21**", "PAGE AFTER")
    assert "NEXT PAGE" in split_proxy(text)["Ownership"] and "PAGE AFTER" in split_proxy(text)["Ownership"]


def test_proposal_named_on_the_next_line():
    # TNDM: "Proposal 3:" is bold, its title is not.
    text = proxy("**Proposal 1:**", "Election of Directors", "DROP", FILLER,
                 "**Proposal 3:**", "2023 Long-Term Incentive Plan", "WANTED", FILLER)
    sections = split_proxy(text)
    assert "WANTED" in sections["EquityPlans"]
    assert not any("DROP" in body for body in sections.values())


def test_appended_plan_is_kept_in_its_own_file():
    # QMCO
    text = proxy("**Security Ownership**", OWNER_TABLE, FILLER, "**Exhibit A | 2023 Long-Term Incentive Plan**",
                 "**10.1 Clawback/Recovery.**", "PLAN TEXT", FILLER)
    sections = split_proxy(text)
    assert "PLAN TEXT" in sections["PlanText"]
    assert not any("PLAN TEXT" in body for name, body in sections.items() if name != "PlanText")


def test_plan_whose_appendix_title_is_a_page_footer():
    # TNDM: the plan opens with its name; "Appendix A" is at the foot of each page.
    text = proxy("**Security Ownership**", OWNER_TABLE, FILLER, "**2023 LONG-TERM INCENTIVE PLAN**",
                 "**Adopted by the Board of Directors on April 7, 2023**", "FIRST PAGE", "**Appendix A**",
                 "**2.9 Change in Control**", "SECOND PAGE", "**Appendix A**", "THIRD PAGE", FILLER)
    plan = split_proxy(text)["PlanText"]
    assert "FIRST PAGE" in plan and "SECOND PAGE" in plan and "THIRD PAGE" in plan


def test_charter_amendment_in_an_appendix_is_left_out():
    text = proxy("**Security Ownership**", OWNER_TABLE, FILLER, "**Appendix A**", "**2023 Equity Incentive Plan**", "PLAN",
                 FILLER, "**Appendix B**", "**Restated Certificate of Incorporation**", "CHARTER", FILLER)
    plan = split_proxy(text)["PlanText"]
    assert "PLAN" in plan and "CHARTER" not in plan


def test_ms_does_not_end_a_heading():
    # USIO: this sentence was read as a heading about the board.
    text = proxy("**Compensation Committee**", "The Board of Directors appointed Ms. Miller as Chair.", "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)["SummaryComp"]


def test_committee_mention_ends_at_the_next_board_heading():
    text = proxy("**Compensation Committee**", "WANTED", FILLER, "**Nominating Committee**", "DROP", FILLER)
    kept = split_proxy(text)["SummaryComp"]
    assert "WANTED" in kept and "DROP" not in kept


# --- Review findings ---------------------------------------------------------

def test_related_party_section_survives_director_subheadings():
    # USIO, WLTH: insider transactions sat under "Officers and Directors".
    text = proxy("**Related Party Transactions**", FILLER, "**Officers and Directors**", "WANTED", FILLER,
                 "**Other Transactions**", "ALSO WANTED")
    kept = split_proxy(text)["RelatedParty"]
    assert "WANTED" in kept and "ALSO WANTED" in kept


def test_recommendation_above_the_details_does_not_end_a_pay_proposal():
    text = proxy("**Proposal 3 - Approval of the 2026 Equity Incentive Plan**",
                 "**The Board recommends a vote FOR this proposal**", "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)["EquityPlans"]


def test_question_about_pay_does_not_end_executive_pay():
    text = proxy("**Executive Compensation**", FILLER,
                 "**How did we respond to last year's say-on-pay vote?**", "WANTED",
                 "**How do I vote?**", "DROP")
    kept = split_proxy(text)["SummaryComp"]
    assert "WANTED" in kept and "DROP" not in kept


def test_page_header_first_seen_in_the_contents():
    header = "**Executive Compensation**"
    text = proxy(header, "**Corporate Governance**", FILLER, header, "WANTED", FILLER, header, FILLER, header, FILLER)
    assert "WANTED" in split_proxy(text)["SummaryComp"]


@pytest.mark.parametrize("heading, section", [
    ("**Transactions with Related Parties**", "RelatedParty"),
    ("**Ownership of Common Stock**", "Ownership"),
    ("**Securities Ownership**", "Ownership"),
    ("**2026 Long-Term Performance Plan**", "EquityPlans"),
    ("**Amendment to the ESPP**", "EquityPlans"),
    ("**Director Remuneration**", "DirectorComp"),
    ("**Executive and Director Compensation**", "SummaryComp"),  # OPTX
    ("2025 Summary Compensation Table", "SummaryComp"),          # LXU
])
def test_more_heading_wordings(heading, section):
    text = proxy("**Corporate Governance**", FILLER, heading, "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)[section]


def test_heading_printed_on_two_lines():
    text = proxy("**COMPENSATION DISCUSSION**", "**AND ANALYSIS**", FILLER, "**Role of the Board**", "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)["CDA"]


def test_sentence_about_an_appendix_is_not_the_appendix():
    text = proxy("**Corporate Governance**", FILLER * 4, "**Appendix A** contains a reconciliation of our measures.",
                 "**Executive Compensation**", "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)["SummaryComp"]


def test_long_appendix_that_starts_before_halfway_is_recognised():
    text = proxy("**Executive Compensation**", PAY_TABLE, FILLER, "**Appendix A**", "**10.1 Clawback**", "LEGAL", FILLER * 9)
    assert "LEGAL" not in split_proxy(text)["SummaryComp"]


def test_employment_agreements_after_director_pay_go_with_executive_pay():
    # JAKK
    text = proxy("**Director Compensation**", DIRECTOR_TABLE, "**Employment Agreements**", "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)["SummaryComp"]


def test_contents_row_is_not_a_key_table():
    row = "| Security Ownership of Certain Beneficial Owners and Management | 45 |"
    text = proxy("**Contents**", row, "**Executive Compensation**", PAY_TABLE, FILLER)
    assert "share ownership table" in missing_tables(split_proxy(text))


def test_pay_subheading_stays_inside_related_party_deals():
    # USIO: shares withheld from each insider, listed person by person.
    text = proxy("**Related Person Transactions**", FILLER, "**Equity Award Tax Withholding in 2025**", "FIRST",
                 "**Jane Doe, Director**", "SECOND")
    kept = split_proxy(text)["RelatedParty"]
    assert "FIRST" in kept and "SECOND" in kept


# --- Charts and footnotes ----------------------------------------------------

def test_chart_is_marked_and_logo_is_not():
    # LXU, NOVT, TNDM: pay mix is shown only as a picture.
    html = ('<p>CEO Pay Mix</p><p><img src="mix.jpg" style="width:345px;height:284px"/></p>'
            '<p>After</p><img src="logo.jpg" style="width:90px;height:40px"/>')
    text = html_to_markdown(html, note_charts=True)
    assert text.count(CHART_NOTE) == 1
    assert text.index("CEO Pay Mix") < text.index(CHART_NOTE) < text.index("After")
    assert CHART_NOTE not in html_to_markdown(html)


def test_table_footnotes_stay_with_their_table():
    text = proxy("**Executive Compensation**", PAY_TABLE, "| Jane Doe (1) | 2025 | 500,000 | 900,000 (2) | 1,400,000 |", "",
                 "(1) Ms. Doe joined in March 2025.", "(2) Grant date fair value, including the Board award.", "",
                 "**Corporate Governance**", FILLER)
    kept = split_proxy(text)["SummaryComp"]
    assert "joined in March 2025" in kept and "Grant date fair value" in kept


# --- A plan proposal argued under its own headings (BOX) ----------------------

PLAN_PROPOSAL = "**PROPOSAL NO. 3 \u2014 APPROVAL OF THE 2015 EQUITY INCENTIVE PLAN**"


@pytest.mark.parametrize("heading", [
    "**Why Should Stockholders Vote to Approve the Restated Plan?**",
    "**Why Should You Vote for This Proposal?**",
    "**Our Compensation Program Has Received Strong Support of our Say-On-Pay Proposals**",
    "Reasonable Annual Limits on Non-Employee Director Compensation. The Restated Plan caps awards.",
])
def test_plan_proposal_stays_whole(heading):
    text = proxy(PLAN_PROPOSAL, FILLER, heading, "WANTED", FILLER)
    assert "WANTED" in split_proxy(text)["EquityPlans"]


def test_meeting_questions_still_end_a_plan_proposal():
    text = proxy(PLAN_PROPOSAL, FILLER, "**How Do I Vote at the Annual Meeting?**", "UNWANTED", FILLER)
    assert not any("UNWANTED" in body for body in split_proxy(text).values())


def test_real_director_pay_section_after_a_plan_proposal():
    text = proxy(PLAN_PROPOSAL, FILLER, "**Director Compensation**", "RETAINER", FILLER)
    assert "RETAINER" in split_proxy(text)["DirectorComp"]


def test_director_biography_naming_the_compensation_committee_is_left_out():
    text = proxy(PLAN_PROPOSAL, FILLER, "**Proposal No. 1 Election of Directors**",
                 "**Jane Doe Director Since: May 2018 Board Committees: Compensation**", "BIOGRAPHY", FILLER)
    assert not any("BIOGRAPHY" in body for body in split_proxy(text).values())
