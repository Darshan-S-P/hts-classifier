"""HTS code + origin -> duty.

Rates, Chapter 99 duties (update_schedule.py) and General Notes come from the schedule version in use. IndexManager loads them.
"""
import re
import unicodedata
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from itertools import zip_longest
from typing import Dict, List, Optional, Set, Tuple

import pycountry

NOT_INCLUDED = [
    "Section 232 duties on solar products, on parts an importer certifies for making or repairing vehicles, and the 200% on aluminum smelted or cast in Russia",
    "Antidumping and countervailing duties, quota and safeguard rates",
    "Merchandise processing and harbor maintenance fees",
]

_NUM = r"(\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s+(\d+)/(\d+))?"
_PERCENT = re.compile(rf"^{_NUM}\s*%$")
_SPECIFIC = re.compile(rf"^(\$?)\s*{_NUM}\s*(¢?)\s*(?:/\s*(.+)|(each))$")
_REF = re.compile(r"\b9903\.\d{2}\.\d{2}\b")
_DATE = r"([A-Z][a-z]+ \d{1,2}, \d{4})"

Component = Tuple[Decimal, str]  # (percent, "%") or (dollars, unit)


def clean(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip()


def _number(whole: str, top: Optional[str], bottom: Optional[str]) -> Decimal:
    value = Decimal(whole.replace(",", ""))
    return value + Decimal(top) / Decimal(bottom) if top else value


def parse_rate(text: str) -> Optional[List[Component]]:
    """'62¢/pr. + 13.7%' -> [(0.62, 'pr.'), (13.7, '%')]. None when it is not a plain sum."""
    text = clean(text).rstrip(".")
    if text.lower() == "free":
        return []
    parts: List[Component] = []
    for piece in (p.strip() for p in text.split("+")):
        if m := _PERCENT.match(piece):
            parts.append((_number(*m.groups()), "%"))
            continue
        m = _SPECIFIC.match(piece)
        unit = m and (m[6] or m[7])
        # sliding scales such as sugar's "less 0.02¢/kg for each degree"
        if not m or bool(m[1]) == bool(m[5]) or re.search(r"\b(less|over|for each)\b", unit):
            return None
        amount = _number(m[2], m[3], m[4])
        parts.append((amount if m[1] else amount / 100, unit))
    return parts


def resolve_country(name: str, countries: Dict[str, str]) -> Optional[str]:
    """Exact matches only: a fuzzy guess reads 'Korea' as North Korea."""
    key = (name or "").strip().lower()
    if key in countries:
        return countries[key]
    try:
        return pycountry.countries.lookup(key).alpha_2
    except LookupError:
        return {"uk": "GB", "north korea": "KP"}.get(key)


# Spellings of the General Notes that neither the country table nor pycountry knows
_SPELLINGS = {"cape verde": "CV", "bosnia and hercegovina": "BA", "west bank and gaza strip": "PS"}


def listed_countries(text: str, countries: Dict[str, str]) -> Tuple[Set[str], str]:
    """(countries of a printed list, words that are none). In a table, a name can go on in the next row of its column."""
    plain = lambda t: re.sub(r"\bst\. ", "saint ", unicodedata.normalize("NFKD", t.replace("’", "'")).encode("ascii", "ignore").decode().lower())
    names = {c.name: c.alpha_2 for c in pycountry.countries} | {c.common_name: c.alpha_2 for c in pycountry.countries if hasattr(c, "common_name")}
    names = {plain(n): c for n, c in {**names, **countries, **_SPELLINGS}.items()}
    # countries that no longer exist, such as the Netherlands Antilles, are no origin
    names = {plain(c.name): "" for c in pycountry.historic_countries} | names
    columns = zip_longest(*([cell.strip() for cell in row.split("|")] for row in text.split("\n")), fillvalue="")
    flat = plain(" ; ".join(" ".join(cell for cell in column if cell != "null") for column in columns))
    found: Set[str] = set()

    def take(m):
        found.add(names[m[1]])
        return " "

    known = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
    # a second name can follow in brackets: "Christmas Island (Australia)"
    rest = re.sub(rf"\b({known})(?!\w)(?: \((?:{known})\))?", take, re.sub(r"\s+", " ", flat))
    rest = re.sub(r"\b(?:the|and|of|republic|kingdom|union|federal|islamic|united|democratic)\b|\d/|[^a-z]", " ", rest)
    return found - {""}, " ".join(rest.split())


def _programs(notes: List[dict], countries: Dict[str, str], symbols: Set[str]) -> dict:
    """The trade programs whose note lists its countries, such as the CBERA. programs: country -> symbols.
    until: symbol -> last day. unread: words in the lists that are no known country, and symbols without a list."""
    programs: Dict[str, Set[str]] = {}
    until: Dict[str, date] = {}
    unread: List[str] = []
    seen: Set[str] = set()
    for n in notes:
        where = re.findall(r"(?:listed|enumerated) in subdivision (\(\S*\)) of this note", n["text"])
        mine = (set(re.findall(r"[“\"]([A-Z][+*]?)[”\"]", n["text"])) & symbols) - seen
        if not mine or not where:
            continue
        own = [p for p in notes if p["source"] == n["source"]]
        start = next((i for i, p in enumerate(own) if p["path"] in where and re.search(r"following .*countries", p["text"])), None)
        if start is None:
            continue
        path = own[start]["path"]
        seen |= mine
        parts = [own[start]["text"].rpartition(":")[2]]
        for p in own[start + 1:]:
            if p["path"] not in (path, "") or p["text"].rstrip().endswith("."):
                break
            if not re.match(r"\d/ ", p["text"]):
                parts.append(p["text"].partition("Associations of Countries")[0])  # their members are in the list too
        for part in parts:
            found, rest = listed_countries(re.sub(r"^\s*Independent Countries", "", part), countries)
            unread += [f"{n['source']}{path}: {rest}"] if rest else []
            for c in found:
                programs.setdefault(c, set()).update(mine)
        if ends := re.findall(rf"the close of {_DATE}", " ".join(p["text"] for p in own)):
            until.update(dict.fromkeys(mine, min(datetime.strptime(d, "%B %d, %Y").date() for d in ends)))
    return {"programs": programs, "until": until, "unread": unread}


def origin_rules(notes: List[dict], countries: Dict[str, str]) -> dict:
    """What the General Notes say about origins. `notes`: {source, path, text, origins}, in printed order.
    column2: countries of GN 3(b). agreements: country -> symbols, from the table in GN 3(c)(i) and the agreement's own
    note. lapsed: symbols of the programs whose note says that Congress has not renewed them. The rest: see _programs."""
    of = lambda source, path: [n["text"] for n in notes if (n["source"], n["path"]) == (source, path)]
    column2: Set[str] = set()
    for text in of("GN 3", "(b)"):
        found = [resolve_country(name.strip(), countries) for name in re.split(r"[|\n]", text)]
        if all(found):
            column2 |= set(found)

    symbol = r"[A-Z]{1,2}[+*]?"
    table = re.findall(rf"([^.]+?)\s*\.{{5,}}\s*({symbol}(?:(?:, | or ){symbol})*)(?=\s|$)", " ".join(of("GN 3", "(c)(i)")))
    programs = {name.split(":")[-1].strip(): set(re.findall(symbol, symbols)) for name, symbols in table}
    agreements: Dict[str, Set[str]] = {}
    for name, symbols in programs.items():
        if "United States" not in name or not re.search("Agreement|Free Trade Area", name):
            continue
        members = {s for s in symbols if pycountry.countries.get(alpha_2=s)}
        if not members:  # several countries: listed in the note that explains the symbol
            source = next((n["source"] for n in notes if re.search(rf"symbols? [“\"]{re.escape(min(symbols))}[”\"]", n["text"])), None)
            own = [n for n in notes if n["source"] == source]
            listed = [n for n in own if re.search(r"parties to the Agreement.*following countries:", n["text"])]
            members = {c for n in (listed or own)[:1] for c in n["origins"]}
        for c in members:
            agreements.setdefault(c, set()).update(symbols)

    stopped = {n["source"] for n in notes if "Congress has not renewed" in n["text"]}
    titles = " ".join(next(n["text"] for n in notes if n["source"] == s) for s in stopped)
    lapsed = {s for name, symbols in programs.items() if name in titles for s in symbols}
    if not column2 or not agreements or (stopped and not lapsed):
        raise ValueError("The countries in General Note 3 could not be read")
    others = set().union(*programs.values()) - set().union(*agreements.values())
    return {"column2": column2, "agreements": agreements, "lapsed": lapsed, **_programs(notes, countries, others)}


def special_rates(special: str) -> Dict[str, str]:
    """'Free (AU,BH) 2.75% (JP)' -> {'AU': 'Free', 'BH': 'Free', 'JP': '2.75%'}"""
    return {
        symbol.strip(): rate.strip()
        for rate, symbols in re.findall(r"([^()]+)\(([^()]*)\)", clean(special))
        for symbol in symbols.split(",")
    }


def _in_force(description: str, on: date) -> bool:
    def dates(prefix):
        return [datetime.strptime(d, "%B %d, %Y").date() for d in re.findall(rf"{prefix} {_DATE}", description)]

    return (
        all(on >= d for d in dates("on or after"))
        and all(on < d for d in dates("before"))
        and all(on <= d for d in dates("through"))
    )


def _refs_by_level(code: str, hts_map: dict):
    """Chapter 99 codes in the footnotes of the code, then of each parent."""
    parts = code.split(".")
    for i in range(len(parts), 0, -1):
        entry = hts_map.get(".".join(parts[:i])) or {}
        refs = [r for f in entry.get("footnotes") or [] for r in _REF.findall(f.get("value") or "")]
        if refs:
            yield list(dict.fromkeys(refs))


def _covers(products: List[str], code: str) -> bool:
    """True when the code, or the 10-digit codes under it, are on the list."""
    return any(code.startswith(p) or p.startswith(code) for p in products)


def _agreement_goods_exempt(duty: dict, country_has_agreement: bool, schedule: dict, hts_map: dict) -> bool:
    """A duty on all products of Canada excepts a heading "Articles the product of Canada": those entered under USMCA.
    Guatemala and others have such a heading too, but only for the products it lists: that is an exemption."""
    origin = re.search(r"rticles the product of (.+?),", duty["description"])
    if not (country_has_agreement and origin):
        return False
    with_list = {e["code"] for e in schedule["exemptions"]}
    text, same = duty["description"], f"Articles the product of {origin[1]},"
    refs = [(a, b or a) for a, b in re.findall(r"(\d{4}\.\d\d\.\d\d)(?:[–-](\d{4}\.\d\d\.\d\d))?", text)]
    return any(clean(e["description"]).startswith(same) for c, e in hts_map.items()
               if c not in with_list and any(a <= c <= b for a, b in refs))


def _is_for(alpha2: str, heading: Optional[dict]) -> bool:
    """True for a heading on "articles the product of" this country."""
    m = re.search(r"rticles the product of (?:the )?(.+?),", (heading or {}).get("description", "") + ",")
    return bool(m) and resolve_country(m[1], {}) == alpha2


def _section_232(code: str, alpha2: Optional[str], column2: bool, schedule: dict, on: date) -> Tuple[List[dict], List[str], bool]:
    """(the Section 232 headings this code can fall under, the lists whose duty cannot be worked out, whether the code
    alone is enough to say that one applies). At most one of the headings of a note is due."""
    code = code.replace(".", "")
    lists = [name for name, codes in schedule["section_232"].items() if _covers(codes, code)]
    is_certain = lambda name: code.startswith(tuple(schedule["certain"].get(name, ())))
    options, unclear = [], []
    for name in lists:
        mine, headings = [], [h for h in schedule["headings_232"] if h["name"] == name]
        for h in headings:
            origins = h["origins"]
            how, rate = h["column2"] if column2 else h["general"]
            if origins is not None and "?" not in origins and alpha2 not in origins and not (column2 and "column 2" in origins):
                continue
            if h["goods"] and not _covers(h["goods"], code) or code[:2] in h.get("not_chapters", ()) or (h.get("chapters") and code[:2] not in h["chapters"]):
                continue
            if not _in_force(h["description"], on) or (column2 and (how, rate) == ("add", "0") and h["general"] != ["add", "0"]):
                continue  # the rate is for column 1 origins only
            if "USMCA" in (h["needs"] or "") and "S" not in schedule["agreements"].get(alpha2, ()):
                continue
            mine.append({"code": h["code"], "name": name, "needs": h["needs"] or clean(h["description"]), "usual": h["usual"], "how": how,
                         "rate": Decimal(rate) if how else rate, "own": origins is not None,
                         # no goods or origin that can be read, a rate per kg or watt, or only some of the 10-digit codes
                         "unclear": not h["goods"] or h["needs"] is None or "?" in (origins or []) or "/" in str(rate)
                         or not any(code.startswith(g) for g in h["goods"])})
        usual = [o for o in mine if o["usual"]]
        if any(o["own"] for o in usual):  # a rate for this origin takes the place of the general one
            mine = [o for o in mine if not o["usual"] or o["own"]]
        if not headings or any(o["unclear"] for o in mine) or not any(o["usual"] for o in mine):
            unclear.append(name)
        else:
            options += [{**o, "certain": is_certain(name)} for o in mine]
    return options, unclear, any(is_certain(name) for name in lists)


def _pays_no_country_duty(heading: str, duty: str, schedule: dict) -> bool:
    return any(f["from"] <= duty <= f["to"] and any(a <= heading <= b for a, b in f["headings"]) for f in schedule["free_of_country_duty"])


def _additional_duties(code, alpha2, schedule, hts_map, on, preferred, warnings, heading_232: Optional[str] = None) -> List[dict]:
    """Section 301 and country duties for this origin, minus the listed exemptions and those the goods of this Section 232 heading do not pay."""
    agreements = schedule["agreements"].get(alpha2, set())
    code = code.replace(".", "")
    applied = []
    for duty in schedule["duties"].get(alpha2, []):
        heading = duty["code"]
        if not _in_force(duty["description"], on) or any(code.startswith(p) for p in duty.get("except", [])):
            continue
        if "products" in duty and not _covers(duty["products"], code):
            continue
        if any(len(p) > len(code) and p.startswith(code) for p in duty.get("products", []) + duty.get("except", [])):
            warnings.append(f"{heading} covers only some of the 10-digit codes under this one. Use the 10-digit code.")
        if duty.get("review"):
            warnings.append(f"{heading} adds {duty['rate']}% for some goods under this code. It is not included. Check its text: {clean(duty['description'])}")
            continue
        if "products" not in duty:  # a duty on everything from the country
            if heading_232 and _pays_no_country_duty(heading_232, heading, schedule):
                continue
            if preferred and _agreement_goods_exempt(duty, bool(agreements), schedule, hts_map):
                warnings.append(f"Goods that qualify for the trade agreement are exempt from {heading} ({duty['rate']}%). Without it that duty applies.")
                continue
            if preferred and "P" in agreements and "50" <= code[:2] <= "63":
                warnings.append("Textiles and apparel entered under CAFTA-DR may be exempt from the country duty.")
        exempt = False
        for e in schedule["exemptions"]:
            if e["from"] <= heading <= e["to"] and _covers(e["products"], code):
                if e["needs"] == "review" or any(len(p) > len(code) for p in e["products"] if p.startswith(code)):
                    warnings.append(f"Some goods under this code are exempt from {heading}. Check the text of {e['code']}.")
                elif e["needs"] is None or preferred:
                    exempt = True
        if not exempt:
            applied.append({**{k: duty[k] for k in ("code", "how", "description")}, "rate": Decimal(duty["rate"]), "listed": "products" in duty})

    listed = sorted((d for d in applied if d.pop("listed")), key=lambda d: d["rate"])
    if listed:
        # the lists of one country never overlap on a 10-digit code, so an 8-digit code gets the highest, not the sum
        applied = [d for d in applied if d not in listed[:-1]]
        for heading, products in schedule["exclusions"].items():
            if _is_for(alpha2, hts_map.get(heading)) and _covers(products, code) and _in_force(hts_map[heading]["description"], on):
                warnings.append(f"{heading} excludes some goods under this code from that duty. Check its text.")
    for name, codes in schedule["not_calculated"].items():
        if not codes or _covers(codes, code):
            warnings.append(f"Another extra duty may apply and is not included: {name}.")
    return applied


def _base_rate(alpha2, rates, code, hts_map, schedule, on, claim_preference, warnings) -> Tuple[str, str]:
    general, special, column2 = (clean(r) for r in rates)
    if alpha2 in schedule["column2"]:
        for refs in _refs_by_level(code, hts_map):
            for ref in refs:
                if _is_for(alpha2, hts_map.get(ref)) and (rate := clean(hts_map[ref].get("other"))):
                    return rate, f"Column 2, {ref}"
        if alpha2 in ("CU", "KP"):
            warnings.append("Imports from this country are generally embargoed.")
        return column2, "Column 2"

    if alpha2 and claim_preference and general.lower() != "free":
        by_symbol = special_rates(special)
        mine, lapsed = schedule["agreements"].get(alpha2, set()) | schedule["programs"].get(alpha2, set()), schedule["lapsed"]
        if (mine & lapsed) and (lapsed & by_symbol.keys()):
            warnings.append("GSP may cover this item, but it lapsed and Congress has not renewed it, so it was not applied.")
        ended = {s for s, last in schedule["until"].items() if on > last}
        for s in sorted(mine & ended & by_symbol.keys()):
            warnings.append(f"The {s} rate ({by_symbol[s]}) was not applied: by the loaded schedule that program ended on {schedule['until'][s]}. "
                            "Check whether Congress has renewed it.")
        offers = {s: by_symbol[s] for s in sorted(mine - lapsed - ended) if s in by_symbol}
        usable = {s: r for s, r in offers.items() if parse_rate(r) is not None}
        if usable:
            symbol = min(usable, key=lambda s: usable[s].lower() != "free")
            last = schedule["until"].get(symbol)
            warnings.append(f"The {symbol} rate applies only if the goods meet that program's origin rules." + (f" The program runs through {last}." if last else ""))
            if symbol.endswith("*"):  # shortcut: the excluded goods are not worked out, do it when GSP (a table by code) is renewed
                warnings.append(f"The * in {symbol} means that some goods or countries are excluded. Check that program's General Note.")
            return usable[symbol], symbol
        if offers:
            text = "; ".join(f"{s}: {r}" for s, r in offers.items())
            warnings.append(f"A preference may apply but was not calculated ({text}).")
    return general, "MFN"


def calculate(
    code: str,
    country: str,
    rates: Tuple[str, str, str],
    hts_map: dict,
    countries: Dict[str, str],
    schedule: dict,
    on: date,
    claim_preference: bool = True,
    customs_value: Optional[Decimal] = None,
    quantities: Optional[Dict[str, Decimal]] = None,
) -> dict:
    """Duty rate, plus the amount in USD when the value and quantities it needs are given."""
    warnings: List[str] = []
    alpha2 = resolve_country(country, countries)
    if not alpha2:
        warnings.append(f"Country of origin '{country}' was not recognized. The general rate is shown.")

    base, program = _base_rate(alpha2, rates, code, hts_map, schedule, on, claim_preference, warnings)
    # the country and China duties do not apply to column 2 origins
    column2 = program.startswith("Column 2")
    origin = "" if column2 else alpha2
    components = parse_rate(base)
    if components is None:
        warnings.append("This rate cannot be calculated automatically. Work it out from the rate text.")
    have = {k.strip().lower(): v for k, v in (quantities or {}).items()}

    def total(extras: List[dict]) -> dict:
        label = base if program == "MFN" else f"{base} ({program})"
        for d in extras:
            label += f" + {d['rate']}% ({d['code']})" if d["how"] == "add" else f", at least {d['rate']}% in total ({d['code']})"
        if components is None:
            return {"label": label, "percent": None, "duty_amount": None, "missing_inputs": []}
        added = [(d["rate"], "%") for d in extras if d["how"] == "add"]
        minimum = max((d["rate"] for d in extras if d["how"] == "at_least"), default=None)
        percent = amount = None
        if all(unit == "%" for _, unit in components):
            percent = max(sum((a for a, _ in components), Decimal(0)), minimum or 0) + sum(rate for rate, _ in added)
            if extras:
                label += f" = {percent.normalize():f}%"
        missing = sorted({u for _, u in components if u != "%" and u.lower() not in have})
        if customs_value is None and (added or minimum or any(u == "%" for _, u in components)):
            missing.insert(0, "customs_value")
        if not missing:
            def due(parts):
                return sum((a * customs_value / 100 if u == "%" else a * have[u.lower()] for a, u in parts), Decimal(0))

            amount = (max(due(components), due([(minimum, "%")]) if minimum else 0) + due(added)).quantize(Decimal("0.01"), ROUND_HALF_UP)
        return {"label": label, "percent": percent, "duty_amount": amount, "missing_inputs": missing}

    headings, unclear, certain = _section_232(code, alpha2, column2, schedule, on)
    options = []
    for h in headings:
        extras = _additional_duties(code, origin, schedule, hts_map, on, claim_preference, [], h["code"])
        due = [{k: h[k] for k in ("code", "how", "rate")} | {"description": f"Section 232: {h['needs']}"}] if h["how"] and h["rate"] else []
        part = {"label": h["rate"], "percent": None, "duty_amount": None, "missing_inputs": []}  # on a part of the value only
        options.append({**h, "extras": extras + due, **(total(extras + due) if h["how"] else part)})

    usual = [o for o in options if o["certain"] and o["usual"]]
    if certain and not unclear and usual:
        chosen = max(usual, key=lambda o: (o["how"] == "add", o["rate"]))
        extras = _additional_duties(code, origin, schedule, hts_map, on, claim_preference, warnings, chosen["code"])
        result = {k: chosen[k] for k in ("label", "percent", "duty_amount", "missing_inputs", "extras")}
        options = [o for o in options if o is not chosen]
    else:
        extras = _additional_duties(code, origin, schedule, hts_map, on, claim_preference, warnings)
        result = {**total(extras), "extras": extras}
        options = [o for o in options if o["label"] != result["label"]]  # those that change nothing
        if certain:
            result.update(label=f"{base} + Section 232 (not calculated)", percent=None, duty_amount=None, missing_inputs=[], extras=[])
            warnings.append("Section 232 applies to this code and cannot be calculated here, so no total is given.")
    if unclear:
        warnings.append(f"This code is on a Section 232 list ({', '.join(unclear)}). If the goods qualify, that duty is due and is not calculated "
                        "here. Check chapter 99, or use the 10-digit code if this one has 8 digits.")
    keep = ("code", "name", "needs", "label", "percent", "duty_amount")
    return {**result, "program": program, "base": base, "alpha2": alpha2, "warnings": warnings, "in_total": certain and bool(usual) and not unclear,
            "section_232": [{k: o[k] for k in keep} for o in options]}
