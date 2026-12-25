"""USITC note PDFs (General Notes, chapter notes) -> clean, tagged pieces of text. No model calls.

Position on the page decides everything: page headers sit in a fixed band at the top, and every
numbering level has its own left edge. So "(i)" under "(a)" is a roman numeral and "(i)" beside "(h)"
is a letter, without guessing.
"""
import re
from collections import Counter
from typing import Callable, Dict, List, Optional

import pymupdf

MARK = r"\d{1,3}\.|\([A-Za-z]{1,5}\)|\(\d{1,3}\)"
MARKER = re.compile(rf"({MARK})(?:\s+|$|(?<=\))(?=[A-Z“\"]))")
CODE = r"(?<![\d.])\d{4}(?:\.\d{2}(?:\.\d{2}(?:\.?\d{2})?)?)?(?![\d.]*\d)"
SCOPE = re.compile(r"(?:chapters?\s+(?=\d)|sections?\s+(?=[IVX])|(?:sub)?headings?\s+(?=\d))", re.I)
MONTH = "January|February|March|April|May|June|July|August|September|October|November|December"
ORIGIN_RULE = re.compile(r"\([A-Z]\)|A change|No change|Production|(?:Chapter|Heading|Subheading) [Rr]ule|For ", re.I)
DATE = re.compile(rf"(?:{MONTH})\s+\d{{1,2}},\s+\d{{4}}")

TITLE = re.compile(r"(SECTION|CHAPTER) [\dIVXL]+|((?:(?:Additional U\.S\.|Subheading|Statistical) )?[Nn]otes?):?(?: \(con\.\))?:?")
PARTS = {"GENERAL NOTES": "GN", "GENERAL STATISTICAL NOTES": "GSN"}  # after the GRI, in the same PDF

# The tags. Each is a plain wording test on one piece, so the result can be checked by reading it.
TAGS = {
    # Only "exclusion" may remove a heading. "exception" is a limit inside a sentence ("cotton, other than knitted").
    "exclusion": r"\b(?:does|do|shall|is|are|may) not,?(?: \w+,)?(?: \w+)? (?:to )?(?:be )?(?:cover|include|apply|extend|eligible|"
                 r"classifi|permitted|designated|considered)|\bno (?:such )?\w+ shall be (?:classifi|permitted|included)|\bexclude[sd]?\b",
    "exception": r"\bexcept(?:ing)?\b|\bexception of\b|\bexcluding\b|other than",
    "inclusion": r"(?:\bincludes?\b|\bcovers?\b|\bapplies (?:only )?to\b|\bapply (?:only )?to\b|are to be classified|"
                 r"is to be classified|shall be classified|remain classified)",
    "definition": r"\bmeans?\b|the (?:term|expression)s?\b|for the purposes? of",
    "origin_rule": r"originating|[Aa] change (?:to|from)|No change in tariff classification|wholly (?:obtained|the growth)|"
                   r"substantial transformation|regional value content",
    "value_threshold": r"\d+(?:\.\d+)? percent|\$\s?\d",
    "rate_treatment": r"rates? of duty|duty-free|free of duty|special tariff treatment|subcolumn",
    "documents": r"certificat(?:e|ion)|declaration|\brecords?\b",
    "quota": r"tariff-rate quota|quantitative limit|aggregate quantity|\bquota\b",
}
TAGS = {name: re.compile(pattern, re.I) for name, pattern in TAGS.items()}


def page_rows(page) -> List[List[tuple]]:
    """Rows of (x, text) cells, top to bottom."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(s["text"] for s in line["spans"]).strip()
            if text:
                lines.append((line["bbox"][1], line["bbox"][0], line["bbox"][2], text))
    rows: List[list] = []
    for y, x, end, text in sorted(lines):
        if not rows or y - rows[-1][0] > 3:
            rows.append([y, []])
        rows[-1][1].append((x, end, text))
    return [(y, join_cells(sorted(cells))) for y, cells in rows]


def join_cells(cells: List[tuple]) -> List[tuple]:
    """The PDF cuts a line at a superscript ("g/m", "2", "or more"): join what stands closer than a column gap."""
    joined: List[list] = []
    for x, end, text in cells:
        if joined and x - joined[-1][1] < 4 and not re.fullmatch(MARK, joined[-1][2]):
            joined[-1][2] += ("" if x - joined[-1][1] < 1 else " ") + text
            joined[-1][1] = end
        elif not (joined and re.fullmatch(r"\d/", text)):  # footnote mark
            joined.append([x, end, text])
    return [(round(x), text) for x, _, text in joined]


def strip_headers(pages: List[list]) -> List[list]:
    """Body rows per page. The band above the body is text repeated on most pages plus
    the page number and running title just under it."""
    seen = Counter(text for page in pages for y, cells in page if y < 60 for _, text in cells)
    repeated = {t for t, n in seen.items() if n > len(pages) / 2} if len(pages) > 1 else set()
    clean = []
    for page in pages:
        last = max((i for i, (y, cells) in enumerate(page) if y < 60 and any(t in repeated for _, t in cells)), default=-1)
        body = page[last + 1:]
        while body and body[0][0] < 82 and len(body[0][1]) == 1 and len(body[0][1][0][1]) < 40 and not MARKER.match(body[0][1][0][1]) and (
                not (m := TITLE.fullmatch(body[0][1][0][1])) or "(con.)" in m[0]):
            body = body[1:]
        # section and page number printed at the right edge beside a chapter title
        clean.append([row for row in body if not (row[1][0][0] > 480 and re.fullmatch(r"[IVX]+|[\dIVX]+-\d+", row[1][0][1]))])
    return clean


def is_table(cells: List[tuple]) -> bool:
    """Side-by-side columns, not a number followed by its text."""
    texts = [c for c in cells if not re.fullmatch(MARK, c[1])]
    return len(texts) > 1 and texts[1][0] - texts[0][0] > 40


def parse_pages(pages: List[list], source: str) -> List[dict]:
    """Rows -> pieces {source, path, context, text, page}, in reading order."""
    pieces: List[dict] = []
    stack: List[tuple] = []  # (x, marker)
    latest: Dict[tuple, dict] = {}  # last piece at each path, to find the line above a list item
    section = context = ""
    note = None

    def lead():
        """"This chapter does not cover:" for item (a) under it."""
        above = latest.get((note, context, "".join(m for _, m in stack[:-1]))) if len(stack) > 1 else None
        if not above:
            return ""
        text = above["text"].strip()
        return text if text.endswith((":", "--", "—")) else "" if text else above["lead"]

    def start(page_no, kind="text"):
        pieces.append({"source": f"{source} {note}" if note else source, "path": "".join(m for _, m in stack), "context": context, "kind": kind,
                       "page": page_no, "text": "", "rows": [], "lead": lead()})
        latest[note, context, pieces[-1]["path"]] = pieces[-1]

    for page_no, page in enumerate(pages, 1):
        for y, cells in page:
            line = " ".join(t for _, t in cells)
            if source in ("GRI", "GN") and (part := PARTS.get(line.upper())):
                source, note, stack, context = part, 0, [], ""
                continue
            if note is None and (m := TITLE.fullmatch(line)):
                if "(con.)" in line:
                    continue
                if m[1]:
                    section = m[0] if m[1] == "SECTION" else ""
                context, stack = " / ".join(filter(None, [section, m[2]])), []
                continue
            # Origin rules inside a note are numbered at the same left edge as the notes, so look at the text too.
            if note is not None and cells[0][0] < 70 and (m := re.match(r"(\d{1,2})\.?\s+(?=[A-Z])", line)) and (
                    int(m[1]) > note and (cells[0][0] < 60 or "Agreement" in line[:60]) and not ORIGIN_RULE.match(line[m.end():])):
                note, context, stack = int(m[1]), "", []
                start(page_no)
                pieces[-1]["text"] = line[m.end():] + " "
                continue
            if is_table(cells) or (pieces and pieces[-1]["kind"] == "table" and pieces[-1]["page"] == page_no
                                   and cells[0][0] > 120 and not MARKER.match(cells[0][1])):
                if not pieces or pieces[-1]["kind"] != "table" or pieces[-1]["page"] != page_no:
                    start(page_no, "table")
                pieces[-1]["rows"].append(cells)
                continue
            if re.fullmatch(r"(?:Chapter|SECTION|Section)\s+[\dIVXL]+\.?", cells[0][1]) and len(cells) == 1:
                context, stack = cells[0][1], [m for m in stack if m[0] < cells[0][0]][:4]
                start(page_no)
                continue
            for x, text in cells:
                fresh = False
                while (m := MARKER.match(text)):
                    if m[0].strip() == text and re.fullmatch(r"\d{1,3}\.", text) and x > 200:
                        break
                    number = m[1].rstrip(".")
                    stack = [s for s in stack if s[0] < x - 3] + [(x, number)]
                    text, x, fresh = text[m.end():], x + 18, True
                    if not text:
                        break
                # A paragraph set back to the left closes the list above it and belongs to the outer number.
                if not fresh and stack and x < stack[-1][0] + 6 and pieces[-1]["text"].rstrip()[-1:] in ".;:)":
                    stack, fresh = [s for s in stack if s[0] < x - 6], True
                if fresh or not pieces or pieces[-1]["kind"] == "table":
                    start(page_no)
                pieces[-1]["text"] += text + " "
    for p in pieces:
        p["text"] = re.sub(r"\s+", " ", p["text"]).strip()
        if p["kind"] == "table":
            p["text"] = "\n".join(" | ".join(t for _, t in row) for row in p["rows"])
    return [p for p in pieces if p["text"]]


def code_table(rows: List[list]) -> Dict[str, List[str]]:
    """"1701.14.10 | Argentina; / Brazil" in several columns -> {code: [names]}."""
    cells = [(x, y, t) for y, row in enumerate(rows) for x, t in row]
    starts = sorted({x for x, n in Counter(x for x, _, t in cells if re.fullmatch(CODE, t)).items() if n > 2})
    result: Dict[str, str] = {}
    for left, right in zip(starts, starts[1:] + [10_000]):
        code = None
        for x, _, text in sorted((c for c in cells if left <= c[0] < right), key=lambda c: (c[1], c[0])):
            if re.fullmatch(CODE, text):
                code = text
            elif code:
                result[code] = f"{result.get(code, '')} {text}".strip()
    return {code: [n.strip() for n in names.split(";") if n.strip()] for code, names in result.items()}


def codes_in(text: str) -> List[str]:
    """Headings, subheadings and chapters the text names, with ranges as "2701-2709"."""
    found: List[str] = []
    for m in SCOPE.finditer(text):
        part = re.match(rf"(?:(?:{CODE}|\d{{1,2}}(?!\d)|[IVX]+\b)(?:\s*(?:,|or|and|through|to|–|-)\s*)*(?:(?:sub)?headings?\s+|chapters?\s+)?)+", text[m.end():])
        if not part:
            continue
        body = re.sub(r"\s*(?:through|–| to |-)\s*(?:(?:sub)?headings?\s+)?(?=\d)", "-", m[0] + part[0])
        kind = ""
        for word, code in re.findall(r"(chapter|section|heading)|(\d[\d.]*(?:-\d[\d.]*)?|\b[IVX]+\b)", body, re.I):
            if word:
                kind = "" if word.lower() == "heading" else word.lower() + " "
            else:
                found.append(code if re.match(r"\d{4}", code) else kind + code)
    found += re.findall(r"\d{4}\.\d{2}(?:\.\d{2}(?:\.?\d{2})?)?", text)
    # statistical numbers are printed 6203.43.1110, the schedule has 6203.43.11.10
    found = [re.sub(r"(\.\d{2})(\d{2})$", r"\1.\2", c.rstrip(".")) for c in found]
    return list(dict.fromkeys(c for c in found if not c.isdigit() or len(c) == 4))


def exclusion_codes(piece: dict, full: str) -> Dict[str, List[str]]:
    """What an exclusion takes out and where those goods go: "Headings 8501 to 8504 do not apply to goods of
    heading 8511" removes 8501-8504 and sends to 8511. Both stay empty when the sentence does not say."""
    m = TAGS["exclusion"].search(full)
    # a quota note bars a quantity or a country, not a classification
    if not m or TAGS["quota"].search(full):
        return {"removes": [], "goes_to": []}
    before = re.split(r"(?<=[a-z)]\.)\s|;", full[:m.start()])[-1]
    after = codes_in(re.split(r"(?<=[a-z\d)])\.\s+(?=[A-Z])", full[m.end():])[0])
    if re.search("classifi", m[0]):  # "... are not to be classified in heading 9401"
        named = re.match(r"\w*\s+(?:in|under|within) (?:(?:sub)?heading|chapter)s? \d[^:;(]*", full[m.end():])
        return {"removes": codes_in(named[0]) if named else [], "goes_to": []}
    this = re.search(r"\bthis (chapter|section)\b", before, re.I)
    if this:
        scope = piece["source"] if this[1].lower() == "chapter" else piece["context"].split(" / ")[0]
        return {"removes": [scope.lower() if this[1].lower() == "chapter" else scope.replace("SECTION", "section")], "goes_to": after}
    removes = codes_in(before)
    return {"removes": removes, "goes_to": after if removes else []}


def tag(piece: dict, countries: Callable[[str], List[str]], materials: Optional[re.Pattern] = None) -> dict:
    text = piece["text"]
    full = f"{piece['lead']} {text}".strip()
    return {
        **{k: piece[k] for k in ("source", "path", "context", "kind", "page", "lead", "text")},
        "tags": [name for name, pattern in TAGS.items()
                 # "does not, however, cover" is not an inclusion
                 if pattern.search(TAGS["exclusion"].sub("", full) if name == "inclusion" else full)],
        **exclusion_codes(piece, full),
        "hts_codes": codes_in(text),
        "origins": countries(text),
        "code_origins": code_table(piece["rows"]),
        "dates": DATE.findall(text),
        "materials": sorted({m.lower() for m in materials.findall(text)}) if materials else [],
    }


def read_pdf(path) -> List[list]:
    with pymupdf.open(path) as doc:
        pages = strip_headers([page_rows(page) for page in doc])
    # a chapter PDF continues with the tariff table, which comes from the JSON instead
    table = next((i for i, page in enumerate(pages) if any("Rates of Duty" in t and len(t) < 40 for _, cells in page[:4] for _, t in cells)), None)
    return pages[:table]
