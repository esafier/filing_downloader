"""
Derived financials from SEC XBRL Company Facts.

One Markdown file with income statement, balance sheet and cash flow as
clean tables across every available period. Already structured at source:
no HTML parsing, no mangled tables, no guessing. This is what stops the
model reconstructing financials out of prose.
"""

from datetime import date

from ..edgar import fetch_company_facts

# Each line item lists its XBRL tags in priority order. Companies switch
# tags between years (revenue alone has four common spellings), so a single
# tag silently produces gaps in the series. The tags after the US ones are the
# IFRS names foreign filers use (20-F, 40-F).
#
# Only list tags that mean the same thing. G&A used to stand in for SG&A, which
# left sales and marketing out of a row labelled SG&A.
INCOME_STATEMENT_CONCEPTS = [
    ("Revenue", ["RevenueFromContractWithCustomerExcludingAssessedTax",
                 "RevenueFromContractWithCustomerIncludingAssessedTax",
                 "Revenues", "SalesRevenueNet", "SalesRevenueGoodsNet",
                 "RevenuesNetOfInterestExpense",
                 "Revenue", "RevenueFromContractsWithCustomers"]),
    ("Cost of revenue", ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold",
                         "CostOfSales"]),
    ("Gross profit", ["GrossProfit"]),
    ("R&D expense", ["ResearchAndDevelopmentExpense"]),
    ("SG&A expense", ["SellingGeneralAndAdministrativeExpense"]),
    ("Sales & marketing expense", ["SellingAndMarketingExpense", "SalesAndMarketingExpense"]),
    ("G&A expense", ["GeneralAndAdministrativeExpense"]),
    ("Operating income", ["OperatingIncomeLoss", "ProfitLossFromOperatingActivities"]),
    ("Pre-tax income", ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
                        "ProfitLossBeforeTax"]),
    ("Income tax expense", ["IncomeTaxExpenseBenefit", "IncomeTaxExpenseContinuingOperations"]),
    ("Net income", ["NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss"]),
    ("Diluted EPS", ["EarningsPerShareDiluted", "DilutedEarningsLossPerShare"]),
    ("Diluted shares", ["WeightedAverageNumberOfDilutedSharesOutstanding",
                        "AdjustedWeightedAverageShares"]),
]

BALANCE_SHEET_CONCEPTS = [
    ("Cash & equivalents", ["CashAndCashEquivalentsAtCarryingValue",
                            "CashCashEquivalentsAndShortTermInvestments",
                            "CashAndCashEquivalents"]),
    ("Total current assets", ["AssetsCurrent", "CurrentAssets"]),
    ("Total assets", ["Assets"]),
    ("Total current liabilities", ["LiabilitiesCurrent", "CurrentLiabilities"]),
    ("Long-term debt", ["LongTermDebtNoncurrent", "LongTermDebt", "LongtermBorrowings"]),
    ("Total liabilities", ["Liabilities"]),
    ("Stockholders equity", ["StockholdersEquity",
                             "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
                             "EquityAttributableToOwnersOfParent", "Equity"]),
]

CASH_FLOW_CONCEPTS = [
    ("Operating cash flow", ["NetCashProvidedByUsedInOperatingActivities",
                             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
                             "CashFlowsFromUsedInOperatingActivities"]),
    ("Capital expenditure", ["PaymentsToAcquirePropertyPlantAndEquipment",
                             "PaymentsToAcquireProductiveAssets",
                             "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"]),
    ("Share repurchases", ["PaymentsForRepurchaseOfCommonStock",
                           "PaymentsToAcquireOrRedeemEntitysShares"]),
    ("Dividends paid", ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends",
                        "DividendsPaidClassifiedAsFinancingActivities"]),
]

# Forms whose facts count for each period type.
ANNUAL_FORMS = ("10-K", "20-F", "40-F")
QUARTERLY_FORMS = ("10-Q",)
INSTANT_FORMS = ("10-K", "10-Q", "20-F", "40-F")

# An annual report lands within about 4 months of year end, so the newest
# annual column is never older than this unless the tags stopped matching.
STALE_AFTER_DAYS = 550

# Revenue reconciliation (see reconcile_revenue). Some companies tag only PART
# of revenue as "revenue from contracts with customers" (ASC 606) and the total
# as "Revenues": lessors (Lime's rides are lease revenue), lenders, timeshare
# financing. The contract tag wins the priority order above, so their revenue
# comes out understated. Other companies use "Revenues" for a small sub-line,
# so simply putting "Revenues" first would break them instead.
REVENUE_CONTRACT_TAGS = ["RevenueFromContractWithCustomerExcludingAssessedTax",
                         "RevenueFromContractWithCustomerIncludingAssessedTax"]
REVENUE_TOTAL_TAGS = ["Revenues", "RevenuesNetOfInterestExpense"]
IDENTITY_TOLERANCE = 0.005          # within 0.5% counts as "ties out"
UNVERIFIED_MIN_RATIO = 1.01         # show an unproven total only if >1% higher
UNVERIFIED_MAX_RATIO = 3.0          # ...and not absurdly higher (mis-tagged)
REVENUE_UNVERIFIED_LABEL = "Revenue - total per its own tag (unverified)"


def days_between(start, end):
    """Days between two YYYY-MM-DD strings, or -1 if either is malformed."""
    try:
        y1, m1, d1 = (int(x) for x in start.split("-"))
        y2, m2, d2 = (int(x) for x in end.split("-"))
        return (date(y2, m2, d2) - date(y1, m1, d1)).days
    except (ValueError, TypeError, AttributeError):
        return -1


def tagged_facts(facts):
    """{tag: fact} across the US and IFRS lists. The two share a few names
    (Assets, GrossProfit); a company that switched has rows under both."""
    merged = {}
    for standard in ("us-gaap", "ifrs-full"):
        for tag, fact in facts.get("facts", {}).get(standard, {}).items():
            units = merged.setdefault(tag, {"units": {}})["units"]
            for unit, rows in fact.get("units", {}).items():
                units[unit] = units.get(unit, []) + rows
    return merged


def reporting_currency(facts):
    """
    The currency most of the newest balance sheet is in. RELX reports in GBP,
    and labelling that "USD" would be badly wrong. Chinese filers add a USD
    translation of the latest year only, so the currency with more dates wins.
    """
    by_unit = {unit: rows for unit, rows in tagged_facts(facts).get("Assets", {}).get("units", {}).items()
               if len(unit) == 3}
    newest = max((row.get("filed", "") for rows in by_unit.values() for row in rows), default="")
    dates = {unit: len({row.get("end") for row in rows if row.get("filed", "") == newest})
             for unit, rows in by_unit.items()}
    if not dates:
        return "USD"
    return max(sorted(dates), key=lambda unit: (dates[unit], unit == "USD"))


def pick_observations(facts, tags, period_type):
    """
    Pulls one line item's time series out of Company Facts.

    Three things have to be handled or the numbers come out wrong:
      - The same period appears many times (original + every restatement);
        the LATEST FILED value wins.
      - Annual and quarterly figures are mixed; they are told apart by how
        long the period is.
      - Units vary; the reporting currency (or per share, shares) is kept.

    Merges ACROSS tags: higher-priority tags win where both have a value,
    lower-priority tags fill the gaps. Returns ({period_end: value},
    "tagA / tagB", unit).
    """
    known = tagged_facts(facts)
    currency = reporting_currency(facts)
    merged, tags_hit, unit_hit = {}, [], None

    for tag in tags:
        if tag not in known:
            continue
        units = known[tag].get("units", {})
        unit_key = next((u for u in (currency, f"{currency}/shares", "shares") if u in units), None)
        if unit_key is None:
            continue

        best = {}
        for entry in units[unit_key]:
            end, start = entry.get("end"), entry.get("start")
            filed, form, value = entry.get("filed", ""), entry.get("form", ""), entry.get("val")
            if end is None or value is None:
                continue
            if period_type == "instant":
                if start is not None or form not in INSTANT_FORMS:
                    continue
            else:
                if start is None:
                    continue
                days = days_between(start, end)
                if period_type == "annual":
                    if not (330 <= days <= 400) or form not in ANNUAL_FORMS:
                        continue
                elif not (80 <= days <= 100) or form not in QUARTERLY_FORMS:
                    continue
            previous = best.get(end)
            if previous is None or filed > previous["filed"]:
                best[end] = {"val": value, "filed": filed}

        if best:
            tags_hit.append(tag)
            unit_hit = unit_hit or unit_key
            for period, entry in best.items():
                merged.setdefault(period, entry["val"])

    if merged:
        return merged, " / ".join(tags_hit), unit_hit
    return {}, None, None


def _ties_out(value, check):
    return check not in (None, 0) and abs(value / check - 1) < IDENTITY_TOLERANCE


def reconcile_revenue(facts, period_type, revenue):
    """
    Corrects revenue where the contract-revenue tag is only part of the total.

    For each period where the chosen revenue came from the contract tag and the
    company ALSO reports a different "Revenues" total, the two are tested
    against the company's own income statement lines:
        gross profit + cost of revenue
        operating income + total costs and expenses
        operating income + operating expenses (+ cost of revenue)
    The total replaces the contract figure only when the total ties out and
    the contract figure does not. Nothing is changed on a guess.

    When neither ties out and the total is moderately higher, the total is
    returned separately so it can be shown as its own, clearly labelled row.

    Returns (revenue, unverified_totals, switched_periods).
    """
    contract = pick_observations(facts, REVENUE_CONTRACT_TAGS, period_type)[0]
    total = pick_observations(facts, REVENUE_TOTAL_TAGS, period_type)[0]
    if not contract or not total:
        return revenue, {}, []

    def series(tags):
        return pick_observations(facts, tags, period_type)[0]
    gross_profit = series(["GrossProfit"])
    cost = series(["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"])
    operating_income = series(["OperatingIncomeLoss"])
    costs_and_expenses = series(["CostsAndExpenses"])
    operating_expenses = series(["OperatingExpenses"])

    fixed, unverified, switched = dict(revenue), {}, []
    for period, total_value in total.items():
        contract_value = contract.get(period)
        if contract_value is None or total_value == contract_value:
            continue
        if revenue.get(period) != contract_value:
            continue  # this period's revenue did not come from the contract tag

        checks = []
        gp, cr = gross_profit.get(period), cost.get(period)
        oi = operating_income.get(period)
        ce, oe = costs_and_expenses.get(period), operating_expenses.get(period)
        if gp is not None and cr is not None:
            checks.append(gp + cr)
        if oi is not None and ce is not None:
            checks.append(oi + ce)
        if oi is not None and oe is not None:
            checks.append(oi + oe)
            if cr is not None:
                checks.append(oi + oe + cr)

        total_ok = any(_ties_out(total_value, c) for c in checks)
        contract_ok = any(_ties_out(contract_value, c) for c in checks)
        if total_ok and not contract_ok:
            fixed[period] = total_value
            switched.append(period)
        elif (not contract_ok and contract_value > 0
              and UNVERIFIED_MIN_RATIO <= total_value / contract_value <= UNVERIFIED_MAX_RATIO):
            unverified[period] = total_value
    return fixed, unverified, switched


def format_value(value, unit):
    """
    Formats a raw XBRL number for display. Money and share counts are ALWAYS
    in millions: showing small ones in full put "825,000" next to "1.1" in the
    same row, which reads as 825 billion. Small ones get more decimals instead.
    """
    if value is None:
        return ""
    if unit.endswith("/shares"):
        return f"{value:,.2f}"
    millions = value / 1_000_000
    if value == 0 or abs(millions) >= 1:
        return f"{millions:,.1f}"
    return f"{millions:,.3f}"


def build_table(facts, concepts, period_type, max_periods):
    """Builds one Markdown table (income statement / balance sheet / cash flow)."""
    series, tags_used, units_used, all_periods = {}, {}, {}, set()
    for label, tags in concepts:
        values, tag, unit = pick_observations(facts, tags, period_type)
        if not values:
            continue
        series[label], tags_used[label], units_used[label] = values, tag, unit
        all_periods.update(values.keys())
    if not series:
        return None, {}

    periods = sorted(sorted(all_periods, reverse=True)[:max_periods])  # oldest -> newest

    unverified = {}
    if "Revenue" in series:
        series["Revenue"], unverified, switched = reconcile_revenue(
            facts, period_type, series["Revenue"])
        unverified = {p: v for p, v in unverified.items() if p in periods}
        if any(p in periods for p in switched):
            tags_used["Revenue"] += (f"; {' / '.join(REVENUE_TOTAL_TAGS)} used instead where it ties to"
                                     " gross profit + cost or operating income + costs")
        if unverified:
            tags_used[REVENUE_UNVERIFIED_LABEL] = (
                f"{' / '.join(REVENUE_TOTAL_TAGS)} - did not tie to the income statement lines"
                " in XBRL; check the filing")

    currency = reporting_currency(facts)
    lines = [f"| Line item ({currency} millions unless noted) | " + " | ".join(periods) + " |",
             "| --- | " + " | ".join(["---"] * len(periods)) + " |"]
    for label, _ in concepts:
        if label not in series:
            continue
        unit = units_used[label]
        cells = [format_value(series[label].get(p), unit) for p in periods]
        if not any(cells):  # last reported before the periods shown
            tags_used.pop(label)
            continue
        display = label
        if unit.endswith("/shares"):
            display = f"{label} ({currency})"
        elif unit == "shares":
            display = f"{label} (millions)"
        lines.append(f"| {display} | " + " | ".join(cells) + " |")
        if label == "Revenue" and unverified:
            cells = [format_value(unverified.get(p), unit) for p in periods]
            lines.append(f"| {REVENUE_UNVERIFIED_LABEL} | " + " | ".join(cells) + " |")
    return "\n".join(lines), tags_used


def coverage_warning(facts, today=None):
    """
    A sentence when the tables cannot be relied on to be current, or "".
    Agnico's stopped at 2012 for months with nothing in the file saying so.
    """
    newest = {}
    for name, concepts, period_type in [("income statement", INCOME_STATEMENT_CONCEPTS, "annual"),
                                        ("income statement", INCOME_STATEMENT_CONCEPTS, "quarterly"),
                                        ("balance sheet", BALANCE_SHEET_CONCEPTS, "instant")]:
        for _, tags in concepts:
            periods = pick_observations(facts, tags, period_type)[0]
            if periods:
                newest[name] = max(newest.get(name, ""), max(periods))
    if not newest:
        return "No usable XBRL figures were found, so this file has no tables; use the filings or Quartr."
    today = (today or date.today()).isoformat()
    stale = [f"{name} ends {end}" for name, end in newest.items()
             if days_between(end, today) > STALE_AFTER_DAYS]
    if stale:
        return f"OUT OF DATE: {'; '.join(stale)}. Use the filings or Quartr for current figures."
    revenue_tags = INCOME_STATEMENT_CONCEPTS[0][1]
    revenue_dates = [end for period_type in ("annual", "quarterly")
                     for end in pick_observations(facts, revenue_tags, period_type)[0]]
    if not revenue_dates:
        return "No revenue line could be matched in XBRL; take revenue from the filing."
    if days_between(max(revenue_dates), today) > STALE_AFTER_DAYS:
        return (f"Revenue could only be matched in XBRL up to {max(revenue_dates)}; "
                "take newer revenue from the filing.")
    return ""


def build_financials_timeseries(cik, ticker, company_name):
    """
    Returns (Markdown for the time-series file, warning), or (None, "")
    without XBRL data.
    """
    facts = fetch_company_facts(cik)
    if facts is None:
        return None, ""
    warning = coverage_warning(facts)

    parts = [
        f"# {ticker} - Financial statements time series",
        "",
        f"Company: {company_name}  ",
        f"Source: SEC XBRL Company Facts (CIK {cik:010d})  ",
        "Values are as most recently restated by the company. Money and share",
        "counts are in millions throughout.",
        "",
        *([f"> **WARNING:** {warning}", ""] if warning else []),
        "> Segment revenue is deliberately NOT in this file. Segment data is",
        "> dimensional and Company Facts drops the dimensions, so there is no",
        "> reliable series to pull. See the 10-K notes file for segments.",
        "",
        "> The quarterly table has no Q4 column. That is correct, not a gap:",
        "> companies file a 10-K instead of a Q4 10-Q, so Q4 is only ever",
        "> reported as the annual figure less the first three quarters.",
        "",
    ]
    all_tags = {}
    for heading, concepts, period_type, limit in [
        ("Income statement - annual", INCOME_STATEMENT_CONCEPTS, "annual", 6),
        ("Income statement - quarterly", INCOME_STATEMENT_CONCEPTS, "quarterly", 12),
        ("Balance sheet", BALANCE_SHEET_CONCEPTS, "instant", 8),
        ("Cash flow - annual", CASH_FLOW_CONCEPTS, "annual", 6),
    ]:
        table, tags = build_table(facts, concepts, period_type, limit)
        if table is None:
            continue
        parts += [f"## {heading}", "", table, ""]
        all_tags.update(tags)

    # Record which XBRL tag each line came from: first place to look when a
    # number ever looks wrong.
    if all_tags:
        parts += ["## XBRL tags used", "", "| Line item | Tag |", "| --- | --- |"]
        for label, tag in sorted(all_tags.items()):
            parts.append(f"| {label} | `{tag}` |")
        parts.append("")
    return "\n".join(parts), warning
