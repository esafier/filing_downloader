"""
Revenue reconciliation: the contract-revenue tag can be only PART of revenue
(lessors, lenders), while some companies use "Revenues" for a small sub-line.
These cases come from real filers checked on 2026-12-01 (LIME, GAIA, OTTR, TH).
"""

from filing_downloader.corpus import financials as F


def fact(end, val, start=None, form="10-Q", filed="2026-11-12"):
    if start is None:
        start = {"03-31": "01-01", "06-30": "04-01", "09-30": "07-01",
                 "12-31": "10-01"}[end[5:]]
        start = f"{end[:4]}-{start}"
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed}


def facts_for(**tags):
    return {"facts": {"us-gaap": {
        tag: {"units": {"USD": rows}} for tag, rows in tags.items()}}}


Q = "2026-09-30"


def test_lessor_switches_to_total_when_it_ties_out():
    # Lime-style: contract revenue 82.4, total 360.6, GP 161.0 + COGS 199.7 = 360.6
    facts = facts_for(
        RevenueFromContractWithCustomerExcludingAssessedTax=[fact(Q, 82.4e6)],
        Revenues=[fact(Q, 360.6e6)],
        GrossProfit=[fact(Q, 161.0e6)],
        CostOfRevenue=[fact(Q, 199.6e6)])
    table, tags = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "quarterly", 12)
    assert "| Revenue | 360.6 |" in table
    assert "unverified" not in table
    assert "used instead" in tags["Revenue"]


def test_revenues_as_sub_line_is_ignored():
    # GAIA-style: "Revenues" is a small sub-line; contract revenue ties out
    facts = facts_for(
        RevenueFromContractWithCustomerExcludingAssessedTax=[fact(Q, 99.0e6)],
        Revenues=[fact(Q, 4.5e6)],
        GrossProfit=[fact(Q, 86.0e6)],
        CostOfRevenue=[fact(Q, 13.0e6)])
    table, _ = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "quarterly", 12)
    assert "| Revenue | 99.0 |" in table
    assert "unverified" not in table


def test_tiny_difference_without_proof_changes_nothing():
    # OTTR-style: total 0.3% above contract revenue, no identity available
    facts = facts_for(
        RevenueFromContractWithCustomerExcludingAssessedTax=[fact(Q, 1349.2e6)],
        Revenues=[fact(Q, 1353.5e6)])
    table, tags = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "quarterly", 12)
    assert "| Revenue | 1,349.2 |" in table
    assert "unverified" not in table
    assert F.REVENUE_UNVERIFIED_LABEL not in tags


def test_unproven_higher_total_is_shown_beside_not_instead():
    # TH-style: total clearly higher, nothing in XBRL to prove it
    facts = facts_for(
        RevenueFromContractWithCustomerExcludingAssessedTax=[fact(Q, 274.8e6)],
        Revenues=[fact(Q, 320.6e6)])
    table, tags = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "quarterly", 12)
    assert "| Revenue | 274.8 |" in table
    assert f"| {F.REVENUE_UNVERIFIED_LABEL} | 320.6 |" in table
    assert F.REVENUE_UNVERIFIED_LABEL in tags


def test_absurd_total_is_not_shown():
    # mis-tagged "Revenues" far above contract revenue: neither used nor shown
    facts = facts_for(
        RevenueFromContractWithCustomerExcludingAssessedTax=[fact(Q, 10.0e6)],
        Revenues=[fact(Q, 1958.0e6)])
    table, _ = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "quarterly", 12)
    assert "| Revenue | 10.0 |" in table
    assert "unverified" not in table


def test_company_with_only_one_revenue_tag_is_untouched():
    facts = facts_for(Revenues=[fact(Q, 50.0e6)])
    table, tags = F.build_table(facts, F.INCOME_STATEMENT_CONCEPTS, "quarterly", 12)
    assert "| Revenue | 50.0 |" in table
    assert tags["Revenue"] == "Revenues"
