"""
HTML -> Markdown for SEC filings.

Two things this does that a plain get_text() does not:
  - Tables become real Markdown tables (rows stay rows).
  - Bold/heading text is marked with ** ** so section detection has
    something to grip. Without this, risk-factor headings are invisible.
"""

import re
from bs4 import BeautifulSoup, NavigableString

from ..config import MAX_TABLE_COLS

MAX_COLSPAN = 200  # a guard against nonsense values, not a layout limit


def _cell_text(cell):
    """Flatten one table cell into a single clean line."""
    # Pipes would break Markdown table syntax
    return _join_pieces(_text_pieces(cell)).replace("|", "/")


# Filers give "$", ")" and "%" their own narrow cells. They belong to a number.
OPENERS = {"$", "US$", "C$", "\u20ac", "\u00a3", "\u00a5", "(", "$("}
CLOSERS = {")", "%", ")%", "%)"}

# What a symbol may join: digits or a dash, with any symbols and footnote marks.
FIGURE = re.compile(r"(US|C)?[$\u20ac\u00a3\u00a5(+\-\u2010-\u2015\u2212 ]*"
                    r"(\d[\d,.]*|\.\d+|(?<=[\-\u2010-\u2015\u2212]))[)% ]*(\(\w{1,2}\))?")
NOT_MEANINGFUL = {"nm", "n/m", "n/a", "na", "*"}
YEAR = re.compile(r"(19|20)\d\d( \(\w{1,2}\))?")
MAX_SYMBOL_GAP = 1  # empty columns allowed between a symbol and its number


def _is_heading_row(row):
    """
    True for "2026 | % | 2025 | %", where a symbol is a column's heading and
    not part of a number: every figure in the row is a year.
    """
    figures = [text for text in row[1:] if any(ch.isdigit() for ch in text) and FIGURE.fullmatch(text)]
    return bool(figures) and all(YEAR.fullmatch(text) for text in figures)


def _attach_symbols(row, reach):
    """
    Moves each lone symbol onto its number: "$" + "46,654" becomes "$46,654"
    in the "$" cell. reach[c] is the last column that cell c covers, and grows
    to include the cell the number came from. A symbol with no number beside
    it stays where it is.
    """
    if _is_heading_row(row):
        return
    for col in range(len(row) - 1, -1, -1):  # right to left, so "$" "(" "5" builds up
        text = row[col]
        if text in OPENERS:
            source = next((c for c in range(col + 1, len(row)) if row[c]), None)
            if (source is not None and source - reach[col] <= MAX_SYMBOL_GAP + 1
                    and FIGURE.fullmatch(row[source])):
                row[col] = text + row[source]
                row[source] = ""
                reach[col] = max(reach[col], reach[source])
    for col, text in enumerate(row):
        if text in CLOSERS:
            target = next((c for c in range(col - 1, -1, -1) if row[c]), None)
            if (target and col - reach[target] <= MAX_SYMBOL_GAP + 1  # never the label column
                    and (FIGURE.fullmatch(row[target]) or row[target].lower() in NOT_MEANINGFUL)):
                row[target] += text
                row[col] = ""
                reach[target] = max(reach[target], reach[col])


def _merge_columns(rows, reaches):
    """
    Joins neighbouring columns that are one column on the page: "2026" spans
    the "$" cell and the number cell, so both sit under it. Joined only when
    no row uses both AND every cell on the left was drawn across the right
    one. Without the second test two periods could be merged into one.
    """
    columns = [c for c in range(len(rows[0])) if any(row[c] for row in rows)]
    index = 0
    while index + 1 < len(columns):
        left, right = columns[index], columns[index + 1]
        filled = [i for i, row in enumerate(rows) if row[left]]
        if all(not rows[i][right] and reaches[i][left] >= right for i in filled):
            for i, row in enumerate(rows):
                if row[right]:
                    row[left] = row[right]
                    reaches[i][left] = reaches[i][right]
            columns.pop(index + 1)
        else:
            index += 1
    return [[row[c] for c in columns] for row in rows]


def table_to_markdown(table):
    """
    Converts one HTML <table> into a Markdown pipe table.

    SEC tables use rowspan/colspan heavily, so they are expanded into a
    proper grid first; otherwise columns shift and numbers land under the
    wrong heading, which is worse than not converting at all.

    Returns None if this table should not be converted (nested tables, too
    wide, no real content). The caller then leaves it as plain text.
    """
    if table.find("table") is not None:
        return None  # nested layout we cannot flatten reliably

    rows = table.find_all("tr")
    if not rows:
        return None

    grid = {}   # grid[(row, col)] = text, honouring rowspan/colspan
    reach = {}  # reach[(row, col)] = last column that cell covers
    for row_index, row in enumerate(rows):
        col_index = 0
        for cell in row.find_all(["td", "th"]):
            while (row_index, col_index) in grid:
                col_index += 1  # skip cells filled by a rowspan above
            try:
                colspan = int(cell.get("colspan", 1))
                rowspan = int(cell.get("rowspan", 1))
            except (TypeError, ValueError):
                colspan = rowspan = 1
            colspan = max(1, min(colspan, MAX_COLSPAN))
            rowspan = max(1, min(rowspan, len(rows) - row_index))

            text = _cell_text(cell)
            for row_offset in range(rowspan):
                for col_offset in range(colspan):
                    spot = (row_index + row_offset, col_index + col_offset)
                    grid[spot] = text if (row_offset == 0 and col_offset == 0) else ""
                    reach[spot] = col_index + colspan - 1
            col_index += colspan

    if not grid:
        return None

    width = max(c for _, c in grid) + 1
    table_rows, reaches = [], []
    for r in range(len(rows)):
        cells = [grid.get((r, c), "") for c in range(width)]
        if any(cells):
            table_rows.append(cells)
            reaches.append([reach.get((r, c), c) for c in range(width)])
    if len(table_rows) < 2:
        return None

    # A "table" with no digits anywhere is almost always layout scaffolding
    if not any(any(ch.isdigit() for ch in cell) for row in table_rows for cell in row):
        return None

    for row, row_reach in zip(table_rows, reaches):
        _attach_symbols(row, row_reach)
    table_rows = _merge_columns(table_rows, reaches)

    # Width check AFTER spacer columns are gone. Checking first rejected
    # essentially every real financial table (see tasks/lessons.md).
    width = len(table_rows[0])
    if width > MAX_TABLE_COLS:
        return None

    lines = ["| " + " | ".join(table_rows[0]) + " |",
             "| " + " | ".join(["---"] * width) + " |"]
    for row in table_rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


# font-weight:bold, or any numeric weight of 600+
BOLD_STYLE = re.compile(r"font-weight\s*:\s*(bold|[6-9]00)", re.IGNORECASE)


def _is_bold_tag(tag):
    """
    True if this tag renders as bold. Modern SEC filings almost never use
    <b>; they use <span style="font-weight:700">.
    """
    if tag.name in ("b", "strong", "h1", "h2", "h3", "h4", "h5", "h6"):
        return True
    style = tag.get("style")
    return bool(style and BOLD_STYLE.search(style))


# Tags that start a new line on the page. Text on either side of one is never
# the same heading.
BLOCK_TAGS = {"p", "div", "br", "hr", "li", "ul", "ol", "table", "tr", "td", "th",
              "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "body"}

# "Item 1" + "Business" or "Item 7." + "MD&A": two spans whose gap is drawn by
# CSS, not by a space in the text. Joined bare, the first would read "Item 1B".
GLUED_LEFT = re.compile(r"(\d[A-C]?|[.:])$")
GLUED_RIGHT = re.compile(r"^[A-Z][A-Za-z&]")

MAX_HEADING_CHARS = 250

# Invisible characters some filers (IA, JAKK) put in every empty table cell.
ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")


def _join_pieces(pieces):
    """
    Joins text pieces the way a browser draws them: no space is invented
    between them, because filers cut words in half ("Ite" + "m 8.").
    """
    joined = ""
    for piece in pieces:
        if GLUED_LEFT.search(joined) and GLUED_RIGHT.match(piece):
            joined += " "
        joined += piece
    return re.sub(r"\s+", " ", ZERO_WIDTH.sub("", joined)).strip()


def _text_pieces(node):
    """The raw text pieces under a node, with a space where the page has a break."""
    if isinstance(node, NavigableString):
        return [str(node)]
    pieces = []
    for child in node.descendants:
        if type(child) is NavigableString:  # not a Comment, which is a subclass
            pieces.append(str(child))
        elif getattr(child, "name", None) in BLOCK_TAGS:
            pieces.append(" ")
    return pieces


def _is_inline(tag):
    return tag.name not in BLOCK_TAGS and tag.find(list(BLOCK_TAGS)) is None


def _bold_run(tag):
    """
    This bold tag plus the bold tags that follow it on the same line. Filers
    often cut one heading into several spans, sometimes mid-word.
    """
    run = [tag]
    if not _is_inline(tag):
        return run
    pending = []  # whitespace between spans; kept only if more bold follows
    for node in tag.next_siblings:
        if isinstance(node, NavigableString):
            if type(node) is not NavigableString:
                continue  # an HTML comment
            if node.strip():
                break
            pending.append(node)
        elif _is_bold_tag(node) and _is_inline(node):
            run += pending + [node]
            pending = []
        else:
            break
    return run


# A number alone on its line, but not a year: covers print "September 30," above "2026".
PAGE_NUMBER = re.compile(r"\**\s*(?!(19|20)\d\d\b)\d{1,4}\s*\**")
TOKEN = re.compile(r"(@@TABLE\d+@@|@@B@@.*?@@/B@@)", re.S)
HAS_WORD = re.compile(r"[A-Za-z]{3}")


def _render(soup):
    """
    The page as text lines, broken only where a browser would break them.

    Filers wrap every tagged number in its own element, so breaking at each
    element cut sentences up and left "20" alone on a line, where it was then
    removed as a page number. A page number is a number alone in its BLOCK,
    and not in a table cell.
    """
    lines, current = [], []

    def flush(in_cell=False):
        line = _join_pieces(current)
        current.clear()
        if not line:
            lines.append("")
        elif in_cell or not PAGE_NUMBER.fullmatch(line):
            lines.append(line)

    def add_text(text):
        for part in TOKEN.split(text):
            if part.startswith("@@TABLE"):
                flush()
                lines.extend(["", part, ""])
            elif part.startswith("@@B@@"):
                heading = part[5:-6].strip()
                # Bold inside a sentence is emphasis; bold at the start of a
                # line (or after a bullet or number) is a heading.
                if HAS_WORD.search(heading) and not HAS_WORD.search("".join(current)):
                    flush(in_cell=True)
                    lines.append(f"**{heading}**")
                else:
                    current.append(f"**{heading}**")
            elif part:
                current.append(part)

    # An explicit stack: some filings nest deeper than Python can recurse.
    stack = [(soup, False, False)]  # (node, is it inside a table cell, closing?)
    while stack:
        node, in_cell, closing = stack.pop()
        if closing:
            flush(in_cell)
        elif isinstance(node, NavigableString):
            if type(node) is NavigableString:  # not a Comment, which is a subclass
                if node.find_parent("pre") is not None:
                    for line in str(node).splitlines():
                        current.append(line)
                        flush(in_cell)
                else:
                    add_text(str(node))
        else:
            in_cell = in_cell or node.name in ("td", "th")
            if node.name in BLOCK_TAGS:
                flush(in_cell)
                stack.append((node, in_cell, True))
            stack.extend((child, in_cell, False) for child in reversed(node.contents))
    flush()
    return "\n".join(lines)


RAISED_STYLE = re.compile(r"vertical-align\s*:\s*super|(?<![-\w])top\s*:\s*-\s*[\d.]*[1-9]", re.I)
FOOTNOTE_MARK = re.compile(r"\(?\s*(\d{1,2}|[a-zA-Z]|\d{1,2}(\s*,\s*\d{1,2})+)\s*\)?")


def _is_raised(tag):
    return tag.name == "sup" or bool(RAISED_STYLE.search(tag.get("style") or ""))


def _bracket_footnote_marks(soup):
    """
    Writes a raised footnote mark as " (3)". Once the raising is gone,
    198,942 with a small 3 after it would read as 198,9423.
    """
    for tag in soup.find_all(_is_raised):
        mark = tag.get_text().strip()
        if FOOTNOTE_MARK.fullmatch(mark):
            tag.string = f" ({mark.strip('() ')})"


CHART_NOTE = "_[Chart or picture here in the source filing; its contents are not in this text]_"
MIN_CHART_WIDTH, MIN_CHART_HEIGHT = 250, 150  # pixels; smaller ones are logos, icons and portraits


def _image_size(image, side):
    """A picture's drawn width or height in pixels, None if the page does not say."""
    match = re.search(rf"(?<![-\w]){side}\s*:\s*([\d.]+)\s*(px|pt|in)", image.get("style") or "", re.I)
    if match:
        return float(match.group(1)) * {"px": 1, "pt": 4 / 3, "in": 96}[match.group(2).lower()]
    plain = re.match(r"\d+", str(image.get(side) or ""))
    return float(plain.group(0)) if plain else None


def _note_charts(soup):
    """Leaves a line where a chart was, so data shown only as a picture is not silently missing."""
    for image in soup.find_all("img"):
        width, height = _image_size(image, "width"), _image_size(image, "height")
        if (width or 0) >= MIN_CHART_WIDTH and (height or 0) >= MIN_CHART_HEIGHT:
            note = soup.new_tag("div")
            note.string = CHART_NOTE
            image.replace_with(note)


def html_to_markdown(html_content, note_charts=False):
    """Converts raw SEC filing HTML into Markdown text. note_charts marks where large pictures were."""
    soup = BeautifulSoup(html_content, "html.parser")

    for tag in soup.find_all(["style", "script", "xbrl", "ix:header", "noscript"]):
        tag.decompose()

    _bracket_footnote_marks(soup)
    if note_charts:
        _note_charts(soup)

    # Swap each table for a marker, so its text is not emitted a second time.
    tables = {}
    for index, table in enumerate(soup.find_all("table")):
        markdown = table_to_markdown(table)
        if markdown is not None:
            tables[f"@@TABLE{index}@@"] = markdown
            table.replace_with(f"@@TABLE{index}@@")

    # Mark short bold runs as headings. A whole bold paragraph is not one.
    for tag in list(soup.find_all(_is_bold_tag)):
        if tag.parent is None:
            continue  # already replaced as part of an ancestor
        run = _bold_run(tag)
        text = _join_pieces([piece for node in run for piece in _text_pieces(node)])
        if len(text) >= MAX_HEADING_CHARS and len(run) > 1:
            run, text = [tag], _join_pieces(_text_pieces(tag))  # too long as one heading; mark the pieces
        if text and len(text) < MAX_HEADING_CHARS and "@@" not in text:
            for extra in run[1:]:
                extra.extract()
            # Spaces at the edges belong to the sentence, not to the bold text.
            before, after = _edge_spaces(run)
            tag.replace_with(f"{before}@@B@@{text}@@/B@@{after}")

    text = strip_page_furniture(_render(soup))
    text = re.sub(r"@@TABLE\d+@@", lambda m: tables[m.group(0)], text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _edge_spaces(run):
    raw = "".join(piece for node in run for piece in _text_pieces(node))
    return " " if raw[:1].isspace() else "", " " if raw[-1:].isspace() else ""


def strip_page_furniture(text):
    """Removes the "Table of Contents" link SEC filings repeat on every page."""
    furniture = ("table of contents", "table of contents.", "index")
    return "\n".join(line for line in text.splitlines()
                     if line.strip().strip("*").strip().lower() not in furniture)
