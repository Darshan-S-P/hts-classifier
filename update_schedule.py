"""Download the current US tariff schedule from USITC into data/schedule.json.

Run it when USITC publishes a revision: python update_schedule.py
Rates come from the JSON export. The product lists behind the Chapter 99 duties exist only in the
legal notes PDF, so they are parsed from its text. The checks at the end stop the write if USITC
changes the wording and a list comes out empty.
"""
import json
import re
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

import pymupdf
import pycountry

API = "https://hts.usitc.gov/reststop"
OUT = Path(__file__).parent / "data" / "schedule.json"

CODE = r"\d{4}\.\d{2}\.\d{2}(?:\.?\d{2})?"
HEADING = r"\d{4}\.\d{2}\.\d{2}"
FURNITURE = re.compile(
    r"Harmonized Tariff Schedule of the United States Revision \d+ \(\d{4}\)|Annotated for Statistical Reporting Purposes"
    r"|\bXXII\b\s+99 - III - \d+|99 - III - \d+|U\.S\. Notes \(con\.\)|\[Compiler.s note:[^\]]*\]"
)


def get(path: str) -> bytes:
    with urllib.request.urlopen(f"{API}/{path}", timeout=120) as r:
        return r.read()


def digits(codes):
    return sorted({c.replace(".", "") for c in codes})


def listed(segment: str):
    """Codes a legal paragraph covers, and the statistical codes it carves out with 'except'."""
    include, exclude = [], []
    for item in re.split(r";|\s\(?\d{1,2}[.)]\s(?=[A-Z])", segment):
        codes = [m for m in re.finditer(CODE, item) if not m[0].startswith("99")]
        if codes:
            # "except" before the first code is part of the product's name, or points at other headings
            carve = item.find("except", codes[0].end())
            for m in codes:
                (exclude if 0 <= carve < m.start() else include).append(m[0])
    return digits(include), digits(exclude)


def notes_text(pdf: bytes) -> str:
    text = " ".join(page.get_text(sort=True) for page in pymupdf.open(stream=pdf, filetype="pdf"))
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+", " ", FURNITURE.sub(" ", text))
    # the tables that follow the notes repeat every heading
    start = text.index("This subchapter contains the temporary modifications of the provisions")
    return text[start:]


def segment(text: str, start: str, end: str) -> str:
    m = re.search(start, text)
    if not m:
        raise SystemExit(f"Wording changed, not found in the Chapter 99 notes: {start}")
    stop = re.compile(end).search(text, m.end())
    return text[m.end() : stop.start() if stop else m.end() + 60000]


NEXT = (r"Notwithstanding U\.S\. note 1|\(\w+\) (?:For (?:the )?purposes of|Heading \d{4}\.|As provided in heading|"
        r"The U\.S\. ?Trade|The additional|\(i\) )")


def goods_of(heading: str, description: str, text: str) -> dict:
    """The products a country duty is limited to, {} when it covers everything from the country."""
    dotted = heading.replace(".", r"\.")
    start = rf"(?:[Hh]eading {dotted} applies to|duty under heading {dotted} are(?= the following products))"
    if not re.search(start, text):
        return {}
    body = segment(text, start, NEXT)
    include, exclude = listed(body)
    if re.match(r"\W*(?:\(?i\) )?(?:all |the following )?(?:products of|articles classifiable)", body):
        return {"products": include, "except": exclude}
    # limited to goods that need a look, such as "intermodal chassis": the codes stand in the description
    return {"products": listed(description)[0], "review": True}


def ended(description: str, on: date) -> bool:
    if re.search(r"provision (?:suspended|terminated)", description):
        return True
    dates = re.findall(r"(?:before|through) ([A-Z][a-z]+ \d{1,2}, \d{4})", description)
    return any(datetime.strptime(d, "%B %d, %Y").date() < on for d in dates)


def parse_notes(text: str, entries: dict, on: date) -> dict:
    exemptions = []
    for m in re.finditer(
        rf"As provided in heading ({HEADING}), the (?:additional )?dut(?:y|ies) imposed by headings? "
        rf"({HEADING})(?:[–-]({HEADING}))? shall not apply to", text
    ):
        body = text[m.end() :]
        stop = re.search(r"As provided in headings? \d{4}\.|\d{2}\. \(a\)", body)
        body = body[: stop.start() if stop else 60000]
        lead = re.split(CODE, body, maxsplit=1)[0]
        include, _ = listed(body)
        if include:
            listed_only = re.search(r"classifiable in the following (?:provisions|subheadings)", lead)
            exemptions.append({
                "code": m[1], "from": m[2], "to": m[3] or m[2], "products": include,
                # "review": exempt by use or description, a person has to check it
                "needs": "preference" if "entry is claimed under" in lead
                else None if listed_only and not re.search(r"civil aircraft|for use|textile", lead)
                else "review",
            })

    exclusions = {}
    for code, entry in entries.items():
        m = re.search(r"U\.S\. note (\d+)\((\w+)\).*each covered by an exclusion", entry["description"])
        if m and not ended(entry["description"], on) and re.search(r"through|before", entry["description"]):
            exclusions[code] = listed(segment(text, rf"\({m[2]}\) (?:\(i\) )?(?=The U\.S\. ?Trade)", rf"\({chr(ord(m[2][0]) + 1) * len(m[2])}\) (?:\(i\) )?The U| {int(m[1]) + 1}\. "))[0]

    return {"exemptions": exemptions, "exclusions": exclusions}


def cited_note(heading: str, description: str) -> str:
    """"9903/52": the legal note behind a duty, with the subchapter it stands in. The heading itself when it cites none."""
    m = re.search(r"(?<!dditional U\.S\. )(?<![Gg]eneral )\bnotes? (\d+)[^;]*? (?:to|of) (?:this )?subchapter", description)
    return f"{heading[:4]}/{m[1]}" if m else heading


ROMAN = "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split()
CODES = r"(?<![\d.])\d{4}(?:\.\d{2}(?:\.\d{2}(?:\.?\d{2})?)?)?(?![\d.]*\d)"


def subdivisions(body: str) -> dict:
    """"(c)(iv)" -> where that part of a legal note starts and ends. Two levels, in printed order."""
    starts, at, letters = [], 0, "abcdefghijklmnopqrstuvwxyz"
    for i, letter in enumerate(letters):
        m = re.compile(rf"(?:^| )\({letter}\) (?=[A-Z“])").search(body, at)
        if not m:
            break
        starts.append((f"({letter})", m.end()))
        at = m.end()
    parts = {}
    for (path, start), (_, end) in zip(starts, starts[1:] + [("", len(body))]):
        parts[path] = (start, end)
        for names in (ROMAN, [str(n) for n in range(1, 21)]):
            inner, at = [], start
            for name in names:
                # a list of goods has a title and then codes: "(iv) Derivative steel articles: 7216.91.0010"
                m = re.compile(rf" \({name}\) (?=[A-Z][^:;]{{3,250}}: \d{{4}})").search(body, at, end)
                if not m:
                    break
                inner.append((path + f"({name})", m.end()))
                at = m.end()
            for (p, s), (_, e) in zip(inner, inner[1:] + [("", end)]):
                parts[p] = (s, e)
    return parts


def cited_parts(words: str, lists: dict) -> list:
    """The lists of goods named in "subdivisions (c)(ii), (iv), (vi)–(viii) and (e)"."""
    found = []
    for phrase in re.findall(r"subdivisions? ((?:\(\w+\)|[–-]|, | and | or |and |, and )+)", words):
        parent, last = "", ""
        for dash, marks in re.findall(r"([–-]?)((?:\(\w+\))+)", phrase):
            path = marks if marks.count("(") > 1 or parent + marks not in lists else parent + marks
            parent = path[: path.index(")") + 1]
            names = list(lists)
            if dash and last in lists and path in lists:
                found += names[names.index(last) + 1 : names.index(path)]
            found += [p for p in names if p == path or p.startswith(path + "(")]
            last = path
    return list(dict.fromkeys(found))


def rate_232(text: str) -> list:
    """["add", "50"], ["at_least", "15"] for "15%" in total, ["add", "0"] when nothing is due, [None, words] when it is
    on a part of the value, by weight or by watt."""
    words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip(" .")
    if re.fullmatch(r"(?i)no change|the duty provided in the applicable subheading(?: \+ ?0%)?", words):
        return ["add", "0"]
    if m := re.fullmatch(r"(?i)the duty provided in the applicable subheading ?\+ ?([\d.]+)%", words):
        return ["add", m[1]]
    if m := re.fullmatch(r"([\d.]+)%", words):
        return ["at_least", m[1]]
    return [None, words]


def free_of_country_duty(text: str) -> list:
    """[{"from", "to": country duties, "headings": [[first, last]]}]: Section 232 headings whose goods do not pay them.
    Goods under other headings of the same note, such as little metal, do pay."""
    found = []
    for m in re.finditer(rf"additional dut(?:y|ies) imposed by headings? ({HEADING})(?:[–-]({HEADING}))? shall not apply to: \(1\) articles of aluminum", text):
        body = text[m.end() :]
        body = body[: re.search(r" \(\w+\) As provided|\d{2}\. \(a\)", body).start()]
        body = re.sub(rf"{HEADING} \(as applied to the U\.S\. content", "", body)
        found.append({"from": m[1], "to": m[2] or m[1], "headings": [[a, b or a] for a, b in re.findall(rf"(9903\.\d\d\.\d\d)(?:[–-]({HEADING}))?", body)]})
    return found


def note_headings(codes: list, body: str, entries: dict, eu: list) -> tuple:
    """(lists of goods in the note, every heading of the note with its rate, the lists it covers and its origins)."""
    lists = {}
    parts = subdivisions(body)
    for path, (start, end) in parts.items():
        if any(p.startswith(path + "(") for p in parts):
            continue
        run = re.search(rf": ((?:{CODES}[;,]? ?(?:and )?)+)", body[start:end])
        if run:
            lists[path] = digits(re.findall(CODES, run[1]))
    headings = []
    for code in codes:
        entry, said = entries[code], []
        words = entry["description"]
        for m in re.finditer(rf"[Hh]eadings? ((?:{HEADING}(?:, | and |, and |[–-])?)+) (?:apply|applies|sets? forth|provides?)\b", body):
            if any(a <= code <= (b or a) for a, b in re.findall(rf"({HEADING})(?:[–-]({HEADING}))?", m[1])):
                stop = next((e for p, (s, e) in parts.items() if p.count("(") == 1 and s <= m.start() + 5 < e), len(body))
                said.append(body[m.end() : stop])
        goods, chapters = cited_parts(words, lists), []
        # parts "certified for use" in vehicles: any product can be one, the lists there are what is left out
        any_product = any("not apply to the following" in t for t in said)
        if not goods and not any_product:  # the description names a part of the note that names the list
            options = [(g, t) for t in said
                       if (g := next((g for p in re.findall(r"subdivisions? (?:\([^.;]{0,60}?)?(?=[ ,.;]*(?:of|that|to|in|for|$))", t) if (g := cited_parts(p + " ", lists))), None))]
            if options:
                goods, text = min(options, key=lambda o: len(o[0]))
                if c := re.search(r"that are in chapters ([\d, or]+)", text):
                    chapters = re.findall(r"\d\d", c[1])
        origin = r"products? of (?!the United States)(.+?)(?:,? (?:as|with|when|where|under|provided|or where|classifi\w+|that)\b|,? the foregoing|[.:]|$)"
        m = re.search(origin, words) or next((m for t in said if (m := re.search(r"^[^.:]*? that are " + origin, t))), None)
        origins = None
        if "general note 3(b)" in words:
            origins = ["column 2"]
        elif m:
            names = [re.sub(r"^(?:of )?(?:any |a )?", "", n) for n in re.split(r", (?:and |or )?| and | or ", m[1]) if n]
            origins = [c for n in names for c in (eu if "European Union" in n else country_codes(n, eu) or ["?"])]
        without = re.search(r"[Ee]xcept for articles classifiable in chapters ([\d, or]+)", words)
        headings.append({"code": code, "general": rate_232(entry["general"]), "column2": rate_232(entry.get("other")),
                         "goods": [] if any_product else goods, "any_product": any_product, "origins": origins, "description": words,
                         **({"not_chapters": re.findall(r"\d\d", without[1])} if without else {}),
                         "about": " ".join(["For certified use:"] * any_product + [words] + [t[:200] for t in said]), **({"chapters": chapters} if chapters else {})})
    return lists, headings


def duty_programs(text: str, entries: dict) -> list:
    """Every legal note behind an extra duty: how it opens, its headings with a rate, and the product codes it names.
    What each one means is decided by a person, see api/services/duty_programs.py."""
    headings, of_note, eu = {}, {}, eu_members(text)
    for code, entry in entries.items():
        note = cited_note(code, entry["description"])
        plain = re.search(r"(?<!dditional )U\.S\. note (\d+)", entry["description"])  # some leave out "to this subchapter"
        of_note.setdefault(f"{code[:4]}/{plain[1]}" if note == code and plain else note, []).append(code)
        if rate_of(entry)[0] and (note != code or re.search("articles the product of", entry["description"], re.I)):
            headings.setdefault(note, []).append(code)
    known = {c[:4] for c in entries}
    programs = []
    for note, codes in headings.items():
        n, body = int(note.partition("/")[2] or 0), ""
        for m in re.finditer(rf"(?<=[ .\]]){n}\. (?=1/|\(a\)|[A-Z])", text) if n else ():
            # sub-points have the same numbers, the note itself soon names one of its headings
            named = re.findall(rf"({HEADING})(?:[–-]({HEADING}))?", text[m.end() : m.end() + 700])
            if any(a <= c <= (b or a) for a, b in named for c in codes):
                stop = re.compile(rf" (?:{'|'.join(str(n + i) for i in range(1, 9))})\. \(a\) ").search(text, m.end())
                body = text[m.end() : stop.start() if stop else m.end() + 60000]
                break
        found = re.findall(r"(?<![\d.])\d{4}\.\d{2}(?:\.\d{2}(?:\.?\d{2})?)?(?![\d.]*\d)", body)
        # some notes list whole headings (7601)
        found += [h for h in re.findall(r"(?<![\d.$/-])(?<!\d, )\d{4}(?![\d.]*\d)(?!:)", body) if h in known]
        lists, options = note_headings(of_note[note], body, entries, eu)
        programs.append({"lists": lists, "options": [o for o in options if o["goods"] or (o["origins"] and not o["any_product"])], "note": note, "opening": body[:600] or entries[codes[0]]["description"][:600], "headings": codes,
                         "rates": sorted({f"{'+' if how == 'add' else 'at least '}{rate}%" for how, rate in (rate_of(entries[c]) for c in codes)}),
                         "codes": [c for c in digits(found) if c[:2] < "98"]})
    return programs


def rate_of(entry: dict):
    text = re.sub(r"<[^>]+>", "", entry["general"] or "")
    if m := re.search(r"(?:\+|plus) ([\d.]+)%", text):
        return "add", m[1]
    if m := re.fullmatch(r"\s*([\d.]+)%\s*", text):
        return "at_least", m[1]  # "15%": total duty is topped up to this rate
    return None, None


def country_codes(name: str, eu: list) -> list:
    """[] when the name cannot be read."""
    name = {"Hong Kong, China": "Hong Kong", "Russia": "Russian Federation", "the Republic of Korea": "South Korea", "Türkiye": "TR"}.get(name, name).removeprefix("the ")
    if "European Union" in name:
        return eu
    try:
        return [pycountry.countries.lookup(name).alpha_2]
    except LookupError:
        parts = [country_codes(p, eu) for p in re.split(r", (?:and |or )?| and | or ", name)] if re.search(", | and | or ", name) else [[]]
        return [c for p in parts for c in p] if all(parts) else []


def eu_members(text: str) -> list:
    names = segment(text, r"member countries of the European Union[^:]{0,300}following: ", r"\.").split(",")
    members = [country_codes(re.sub(r" \(.*?\)", "", n.strip()), []) for n in names]
    if not all(members):
        raise SystemExit(f"EU members not recognized: {names}")
    return [m[0] for m in members]


def origin_duties(entries: dict, text: str, on: date) -> tuple:
    """(country -> additional duties, headings whose country cannot be read): every heading with a rate on
    "articles the product of" a country. Whether its program applies is decided later."""
    duties, unread, eu = {}, [], eu_members(text)
    for code, entry in entries.items():
        note = cited_note(code, entry["description"])
        how, rate = rate_of(entry)
        if not how or float(rate) == 0 or ended(entry["description"], on):
            continue
        m = re.search(r"(?:^|, )articles the product of (.+?),? (?:as provided|with an ad valorem)", entry["description"], re.I)
        # port cranes: only the note says from where
        m = m or re.search(rf"[Hh]eading {re.escape(code)} applies to [^:]*, that are: \(1\) products of ([\w ]+);", text)
        if not m:
            continue
        if not (countries := country_codes(m[1], eu)):
            unread.append({"code": code, "note": note, "origin": m[1]})
        goods = goods_of(code, entry["description"], text) if countries else {}
        for alpha2 in countries:
            duties.setdefault(alpha2, []).append({"code": code, "how": how, "rate": rate, "description": entry["description"], "note": note, **goods})
    return {c: sorted(ds, key=lambda d: "products" in d) for c, ds in duties.items()}, unread


def add_groups(export: list) -> None:
    """Rows such as "T-shirts:" have no code. Keep their text on the codes below them as `groups`."""
    above = []
    for e in export:
        above = [a for a in above if int(a["indent"]) < int(e["indent"])]
        if e.get("htsno"):
            e["groups"] = []
            for a in reversed(above):
                if a.get("htsno"):
                    break
                e["groups"].insert(0, a["description"])
        above.append(e)


def build(release: dict, export: list, pdf: bytes) -> dict:
    add_groups(export)
    entries = {e["htsno"]: e for e in export if e.get("htsno")}
    text, on = notes_text(pdf), datetime.strptime(release["releaseStartDate"], "%m/%d/%Y").date()
    duties, unread = origin_duties(entries, text, on)
    result = {
        "release": release["description"], "effective": release["releaseStartDate"], "entries": list(entries.values()),
        "duties": duties, "unread": unread, "free_of_country_duty": free_of_country_duty(text), "programs": duty_programs(text, entries), **parse_notes(text, entries, on),
    }
    empty = [d["code"] for ds in result["duties"].values() for d in ds if d.get("products") == []]
    empty += [k for k, v in result["exclusions"].items() if not v]
    if not result["free_of_country_duty"]:
        raise ValueError("Schedule not saved: which Section 232 goods are free of the country duties could not be read")
    if empty or len(entries) < 25000 or len(result["duties"]) < 60 or len(result["exemptions"]) < 20:
        raise ValueError(f"Schedule not saved, the parse looks incomplete. Empty lists: {empty}, codes: {len(entries)}, "
                         f"countries: {len(result['duties'])}, exemptions: {len(result['exemptions'])}")
    return result


def current_release() -> dict:
    return next(r for r in json.loads(get("releaseList")) if r["status"] == "current")


def download(release: dict) -> dict:
    return build(
        release,
        json.loads(get("exportList?from=0100&to=9999&format=JSON&styles=false")),
        get("file?release=currentRelease&filename=Chapter%2099"),
    )


if __name__ == "__main__":
    current = current_release()
    print("Downloading", current["description"])
    schedule = download(current)
    temp = OUT.with_suffix(".tmp")
    temp.write_text(json.dumps(schedule, ensure_ascii=False), encoding="utf-8")
    temp.replace(OUT)
    print(f"Saved {OUT}: {len(schedule['entries'])} codes, duties for {len(schedule['duties'])} origins")
