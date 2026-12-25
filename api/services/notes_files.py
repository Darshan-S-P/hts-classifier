"""The USITC note PDFs of the current release: download, parse and check them. No model calls."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import pymupdf

from update_schedule import get

from .notes_parser import page_rows, parse_pages, read_pdf, tag

HEADER = re.compile(r"Harmonized Tariff Schedule of the United States Revision|Annotated for Statistical Reporting|\bGN p\.\d")
TITLE = re.compile(r"(?:additional u\.s\. |subheading |statistical )?notes?:?", re.I)
NOT = re.compile(r"\b(?:headings?|chapter|section|subheadings?)\b[^.;:]{0,60}\b(?:does|do) not\b[^.;:]{0,25}\b(?:cover|include|apply)", re.I)


def note_names(entries: List[dict]) -> List[str]:
    """shortcut: no chapter 98 and 99 notes, their notes stand between the tables; add when the parser reads those"""
    chapters = sorted({int(e["htsno"][:2]) for e in entries if e["htsno"] and int(e["htsno"][:2]) < 98})
    return ["General Notes"] + [f"Chapter {c}" for c in chapters]


def download(folder: Path, names: List[str]) -> List[str]:
    """Save each PDF in the folder unless it is there. Returns the names that failed."""
    def one(name):
        path = folder / f"{name}.pdf"
        for attempt in range(4):
            if path.exists():
                return None
            try:
                data = get(f"file?release=currentRelease&filename={name.replace(' ', '%20')}")
                if data.startswith(b"%PDF"):
                    path.write_bytes(data)
                    return None
            except OSError:
                pass
            time.sleep(2 * (attempt + 1))
        return name
    with ThreadPoolExecutor(4) as pool:
        return [n for n in pool.map(one, names) if n]


def parse(folder: Path, name: str, countries: Callable[[str], List[str]], materials: Optional[re.Pattern]) -> Tuple[List[dict], List[str]]:
    """The tagged pieces of one PDF, and what got lost on the way."""
    source, path = "GRI" if name == "General Notes" else name, folder / f"{name}.pdf"
    pages = read_pdf(path)
    pieces = parse_pages(pages, source)
    with pymupdf.open(path) as doc:
        titles = [line.rstrip(":") for page in list(doc)[:len(pages)] for _, cells in page_rows(page)
                  if TITLE.fullmatch(line := " ".join(t for _, t in cells))]
    known = {p["context"].split(" / ")[-1] for p in pieces}
    lost = [f"{name}: title \"{t}\"" for t in dict.fromkeys(titles) if source != "GRI" and t not in known]

    def letters(text):
        return len(re.sub(r"\W", "", text))
    # Numbers are kept in "path", not in the text, so a little is always missing from the text.
    printed, kept = sum(letters(t) for page in pages for _, cells in page for _, t in cells), sum(letters(p["text"]) for p in pieces)
    if kept < 0.9 * printed:
        lost.append(f"{name}: {kept / printed:.0%} of the text kept")
    return [tag(p, countries, materials) for p in pieces], lost


def check(pieces: List[dict], lost: List[str], entries: List[dict], known_countries: set) -> List[dict]:
    """[{result: PASS|FAIL|REVIEW, text, details}]. FAIL = broken, REVIEW = a person should look."""
    results = []

    def report(ok, text, details=(), review=False):
        results.append({"result": "PASS" if ok else "REVIEW" if review else "FAIL", "text": text, "details": [] if ok else list(details)})

    entries = [e for e in entries if e["htsno"]]
    headings = {e["htsno"][:4] for e in entries}
    report(not lost, f"text and note titles kept, {len(pieces)} pieces", lost)
    leaks = [f"{p['source']} p.{p['page']}: {p['text'][:80]}" for p in pieces if HEADER.search(p["text"])]
    report(not leaks, "no page headers in the text", leaks)

    numbers = sorted({int(p["source"][3:]) for p in pieces if re.fullmatch(r"GN \d+", p["source"])})
    gaps = sorted(set(range(1, max(numbers, default=0))) - set(numbers))
    report(bool(numbers) and not gaps, f"General Notes found: {len(numbers)}, up to {max(numbers, default=0)}",
           [f"not found: {gaps}"], review=bool(numbers))

    # The JSON marks codes with GSP country exclusions "A*"; General Note 4 lists the same codes in a table.
    marked = {e["htsno"][:10] for e in entries if re.search(r"\bA\*", e["special"] or "")}
    table = {c: names for p in pieces if p["source"] == "GN 4" for c, names in p["code_origins"].items()}
    apart = [f"{c} only in the JSON" for c in sorted(marked - set(table))] + [f"{c} only in the PDF" for c in sorted(set(table) - marked)]
    report(not apart, f"GSP table: {len(marked & set(table))} of {len(marked)} codes match the JSON", apart, review=len(apart) < 0.01 * len(marked))
    unknown = sorted({n for names in table.values() for n in names if n.lower() not in known_countries})
    report(not unknown, "GSP table country names are in the country list", unknown, review=True)

    missed = [f"{p['source']} {p['path']}: {p['text'][:90]}" for p in pieces if NOT.search(p["text"]) and "exclusion" not in p["tags"]]
    report(not missed, "every \"heading/chapter ... does not ... cover/include/apply\" is an exclusion", missed)
    listed = [p for p in pieces if re.search(r"does not cover:$", p["lead"])]
    wrong = [f"{p['source']} {p['path']}" for p in listed if "exclusion" not in p["tags"]]
    report(bool(listed) and not wrong, f"{len(listed)} items under \"does not cover:\" are exclusions", wrong)
    strange = sorted({f"{p['source']} {p['path']}: {c}" for p in pieces if p["source"].startswith("Chapter")
                      for c in p["hts_codes"] for h in re.findall(r"(?:^|-)(\d{4})", c) if h not in headings})
    report(not strange, "headings named in chapter notes exist", strange, review=True)
    return results
