"""Item description -> HTS code, in one model call. The steps are a LangGraph graph, so LangSmith shows the output of each.

1. The search in the customs rulings and the schedule gives the likely headings, the next ones by title only (no model).
2. The section and chapter notes that matter for those headings are looked up (no model).
3. The model reads the official outlines of those headings with those notes, picks the heading and lists the lines
   still possible. One is the answer. Several mean a fact such as price or size is missing, so it asks for it.
Only when the model names a heading whose outline it did not get, it is asked again with that outline.

Codes come only from the loaded schedule, never from the model's memory.
"""
import json
import re
from os.path import commonprefix
from typing import Callable, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

MAX_OPTIONS = 12
MAX_CALLS = 3
HEADINGS = 12          # likely headings whose outline the model gets to see
TITLES = 38            # the next likely ones, by title only
OUTLINE_CHARS = 60000  # their outlines together, the headings after that are shown in short

REFERENCE = re.compile(r"((?:additional U\.S\. |subheading )?note) (\d+)(?:\(\w+\))* (?:to|of) (this )?((?:section|chapter)(?: [IVX\d]+)?)")

PROMPT = """You are a US customs broker. Item: "{item}"

Rules: classify by what the finished article is (GRI 1), using the heading text and the notes. A heading that names the article beats a general one (GRI 3a). For mixed or composite goods use the material or part giving the essential character (GRI 3b). "Parts" headings are only for parts. Use "Other" only when no named line fits.

Below are the official outlines of likely headings, found by a text search that can miss the right one. Indented lines belong to the line above them. Lines without a code are group titles. Under some headings stands the closest product US Customs ruled on there.

{outlines}
{titles}{notes}
Find the final line for this item. Final lines have no coded line under them.
1. "article": what the finished item is, in tariff wording, and the form it is sold in. "expected": the 3 headings a customs broker would think of first for it, whether listed above or not.
2. "heading": the one heading that covers it. Compare the expected headings with all headings above, those shown by title too, apply the notes, and also think of headings not listed. A customs ruling on the same kind of article outweighs your own view of the heading. Compare its product with this item first: when they differ in what a heading names, it says nothing. It says nothing about the line. If the right one has no outline above, give its number and leave the rest empty.
3. "named": every line of that heading's outline that names this article or its kind. Prefer these over "Other" lines.
4. Go down that outline from the top. At each level read all lines and group titles side by side, and drop those the description rules out. "Other" is ruled out when a named line beside it fits.
5. "possible": the final lines left. Use only what the description says or what is always true of such an item, and convert units yourself. If a missing fact decides (price, size, weight, material, use, who it is for, organic or not), keep every line it could be.
   Drop lines for parts, special versions, sets or uses that the description would have mentioned.
6. "best": the one line from "possible" that is most likely.
7. "assumed": each fact the description does not state but "best" relies on, such as "not knitted" or "6 mm or more thick", with "otherwise": the final line that fits when that fact is different. Leave out what is always true of such an item.
8. "notes": the names of the legal notes above that decided the heading or the line, at most 3. Empty when none did.

Return only JSON: {{"article": "<text>", "expected": ["1234"], "heading": "1234", "alternative": "<second best heading, or empty>", "named": ["<code>"], "possible": ["<code exactly as written>"], "best": "<code>", "assumed": [{{"fact": "<text>", "otherwise": "<code>"}}], "notes": ["<name in brackets of each legal note that decided>"], "question": "<if several are possible, the missing fact as a question, else empty>", "reason": "<one or two sentences: why this heading, why this line>"}}"""


def digits(code: str) -> str:
    return re.sub(r"\D", "", code or "")


def written_code(value) -> str:
    """Digits of the code a reply starts with. Models append the description, which has numbers too."""
    match = re.search(r"\d[\d.]*", str(value or ""))
    return digits(match[0]) if match else ""


def parse_json(text: str) -> dict:
    text = re.sub(r"\\u(?![0-9a-fA-F]{4})", " ", text or "")  # models sometimes cut escapes short
    match = re.search(r"\{.*\}", text, re.S)
    try:
        value = json.loads(match[0]) if match else {}
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def under(prefix: str, hts_map: Dict[str, dict]) -> List[str]:
    """Codes at or below a prefix, in schedule order."""
    return [code for code in hts_map if digits(code).startswith(prefix)]


def lines_to(code: str, hts_map: Dict[str, dict]) -> List[str]:
    """The lines from below the heading down to the code, e.g. ["Of cotton", "Men's or boys':", "Men's (338)"]."""
    above = [code[:n] for n in (7, 10) if n < len(code) and code[:n] in hts_map]
    return [line for c in (*above, code) for line in (*hts_map[c].get("groups", []), hts_map[c]["description"])]


def full_text(code: str, hts_map: Dict[str, dict]) -> str:
    """e.g. "Of cotton: Men's or boys': Other T-shirts: Men's (338)"."""
    return ": ".join(line.rstrip(": ") for line in lines_to(code, hts_map))


def choices(codes: List[str], hts_map: Dict[str, dict]) -> List[dict]:
    """Options in schedule order. `path`: the lines that set each apart, `detail`: the rest of its official wording,
    `shared`: the lines above that all options have in common."""
    codes = sorted(codes, key=digits)
    paths = [lines_to(c, hts_map) for c in codes]
    everything = [lines_to(c, hts_map) for h in {digits(c)[:4] for c in codes} for c in under(h, hts_map)]
    shared = min(len(commonprefix(paths)), min(map(len, paths)) - 1)

    def plain(at: int, i: int) -> str:
        path = paths[at]
        line = _plain(path[i])
        if line.lower() != "other":
            return line
        beside = dict.fromkeys(_plain(p[i]) for p in everything if p[:i] == path[:i] and len(p) > i and p[i] != path[i])
        above = {_plain(p[i]) for p in paths[:at] if p[:i] == path[:i] and len(p) > i} if i >= shared else set()
        hidden = "; ".join(b if len(b) <= 100 else b[:99] + "…" for b in beside if b not in above)
        if above & beside.keys():
            return "None of the above" + (f", nor: {hidden}" if hidden else "")
        return f"None of these: {hidden}" if hidden else line

    options = []
    for at, path in enumerate(paths):
        end = next((n for n in range(shared + 1, len(path)) if sum(p[:n] == path[:n] for p in paths) == 1), len(path))
        options.append({"code": codes[at], "path": [plain(at, i) for i in range(shared, end)],
                        "detail": " › ".join(plain(at, i) for i in range(end, len(path))),
                        "shared": " › ".join(plain(at, i) for i in range(shared))})
    return options


def _plain(line: str) -> str:
    return re.sub(r" \(\d{3}\)", "", line).rstrip(": ")  # (338) is a textile quota category


def outline(codes: List[str], hts_map: Dict[str, dict]) -> str:
    lines, shown = [], []
    for code in codes:
        entry = hts_map[code]
        groups, indent = entry.get("groups", []), int(entry["indent"])
        shown = [g for g in shown if g[0] < indent]
        # shortcut: group rows sit one level apart above their code, which holds for the USITC export
        for level, text in enumerate(groups, indent - len(groups)):
            if (level, text) not in shown:
                shown = [g for g in shown if g[0] < level] + [(level, text)]
                lines.append(f"{'  ' * level}{text}")
        lines.append(f"{'  ' * indent}{code} {entry['description']}")
    return "\n".join(lines)


def heading_text(heading: str, hts_map: Dict[str, dict]) -> Optional[str]:
    codes = under(heading, hts_map)
    if not codes:
        return None
    covers = "; ".join(full_text(c, hts_map)[:120] for c in children(heading, hts_map))[:900]
    text = full_text(codes[0], hts_map)[:500]
    return f"{heading}: {text}" + (f" [covers: {covers}]" if covers else "")


def children(prefix: str, hts_map: Dict[str, dict]) -> List[str]:
    """The next codes below a prefix, whether 6, 8 or 10 digits."""
    result: List[str] = []
    for code in under(prefix, hts_map):
        if len(digits(code)) > len(prefix) and not (result and digits(code).startswith(digits(result[-1]))):
            result.append(code)
    return result


def legal_notes(headings: List[str], more: List[str], notes: List[dict]) -> List[dict]:
    """The section and chapter notes that matter for these headings. A note about other headings only is left out, and so is
    an exclusion that leads to none of the likely ones, unless a note that is used refers to it. Quota notes set no code."""
    def about(prefixes: List[str], codes: List[str]) -> bool:
        return any(c.startswith(p) or p.startswith(c) for p in prefixes for c in codes)

    blocks: Dict[str, List[dict]] = {}
    for n in notes:
        blocks.setdefault(n["block"], []).append(n)
    used, referred = {}, set()
    for block, pieces in blocks.items():
        if any({"quota", "rate_treatment"} & {*n["tags"]} or "restraints" in n["text"].lower() for n in pieces):  # textile trade restraints are quotas
            continue
        used[block] = [n for n in pieces if not n["removes"] or (about(n["removes"], headings) and (not n["goes_to"] or about(n["goes_to"], headings + more)))]
        names = [p for n in pieces for p in n["names"]]
        if not any(h.startswith(tuple(n["covers"])) for n in pieces if n["covers"] for h in headings) or (names and not about(names, headings)):
            continue
        referred.add(block)
        for n in used[block]:
            for kind, number, this, place in REFERENCE.findall(n["text"]):
                referred.add(f"{block.split(',')[0] if this else place[0].upper() + place[1:]}, {kind} {number}")
    found = []
    for block, kept in used.items():
        if block not in referred:
            continue
        # an opening line whose parts were all left out says nothing
        found += [n for n, after in zip(kept, [*kept[1:], None])
                  if not n["text"].endswith(":") or (after and after["name"].startswith(n["name"]) and after["name"] != n["name"])]
    return found


def ruled(ruling: dict) -> str:
    return f"{ruling['subject']} ({ruling['id']}, {ruling['year']})"


def prompt(item: str, headings: List[str], more: List[str], hts_map: Dict[str, dict], notes: List[dict], rulings: Dict[str, dict]) -> str:
    outlines, room = [], OUTLINE_CHARS
    for h in headings:
        example = f"\nCustoms ruled here on: {ruled(rulings[h])}. {rulings[h]['about']}" if rulings.get(h) else ""
        text = f"Heading {h}{example}\n{outline(under(h, hts_map), hts_map)}"
        room -= len(text)
        outlines.append(text if room >= 0 or not outlines else f"Heading {heading_text(h, hts_map)}{example}")
    rules, statistical = ("\n".join(f"[{n['name']}] {n['text']}" for n in notes if ("statistical" in n["name"]) == s) for s in (False, True))
    if statistical:
        rules += f"\nStatistical notes. They only choose between lines that share the first 8 digits, never a heading or subheading:\n{statistical}"
    titles = "\n".join(f"{h} {hts_map[h]['description'][:150]}" for h in more if h in hts_map)
    return PROMPT.format(item=item, outlines="\n\n".join(outlines), titles=f"\nOther possible headings, by title only:\n{titles}\n" if titles else "",
                         notes=f"\nThe legal notes of these headings' sections and chapters. They are law: their definitions, inclusions and exclusions win over the everyday meaning of a word and over your own knowledge.\n{rules}\n" if rules else "")


class Work(TypedDict, total=False):
    """What the steps pass on."""
    item: str
    rulings: Dict[str, Optional[dict]]  # heading -> closest customs ruling, best first
    headings: List[str]                 # with their outline
    more: List[str]                     # by title only
    given: List[dict]                   # legal notes
    answer: dict                        # what the model said
    calls: int
    reply: dict


def classify(item: str, hts_map: Dict[str, dict], ask: Callable[[str], str], search: Callable[[str], List[tuple]],
             notes: List[dict] = ()) -> dict:
    """`ask` sends a prompt to the model. `search` returns (heading, closest customs ruling or None) for a text, best first."""
    def find_headings(w: Work) -> Work:
        rulings = {h: r for h, r in search(w["item"]) if h < "98"}
        found = list(rulings)
        return {"rulings": rulings, "headings": found[:HEADINGS], "more": found[HEADINGS:HEADINGS + TITLES]}

    def find_notes(w: Work) -> Work:
        return {"given": legal_notes(w["headings"], w["more"], notes)}

    def ask_model(w: Work) -> Work:
        return {"answer": parse_json(ask(prompt(w["item"], w["headings"], w["more"], hts_map, w["given"], w["rulings"]))), "calls": w["calls"] + 1}

    def named(w: Work) -> List[str]:
        """The headings the model names that exist, its choice first."""
        return [h for h in (written_code(e)[:4] for e in (w["answer"].get("heading"), *(w["answer"].get("expected") or []))) if len(h) == 4 and h < "98" and under(h, hts_map)]

    def after_model(w: Work) -> str:
        heading = written_code(w["answer"].get("heading"))[:4]
        done = w["calls"] == MAX_CALLS or heading not in named(w) or (heading in w["headings"] and w["answer"].get("possible"))
        return "check_answer" if done else "add_headings"

    def add_headings(w: Work) -> Work:
        """The outline of the heading it chose was not shown: once more, with that outline first."""
        return {"headings": list(dict.fromkeys([*named(w), *w["headings"]]))[:6], "more": []}

    def check_answer(w: Work) -> Work:
        return {"reply": checked(w, hts_map)}

    graph = StateGraph(Work)
    for step in (find_headings, find_notes, ask_model, add_headings, check_answer):
        graph.add_node(step.__name__, step)
    graph.add_edge(START, "find_headings")
    graph.add_edge("find_headings", "find_notes")
    graph.add_edge("find_notes", "ask_model")
    graph.add_conditional_edges("ask_model", after_model, ["check_answer", "add_headings"])
    graph.add_edge("add_headings", "find_notes")
    graph.add_edge("check_answer", END)
    start = {"item": " ".join(item.split()).replace('"', "'"), "calls": 0}
    return graph.compile().invoke(start, {"run_name": "classify"})["reply"]


def checked(w: Work, hts_map: Dict[str, dict]) -> dict:
    """The model's answer against the schedule: a code, or a question with the lines still possible."""
    headings, rulings, answer = w["headings"], w["rulings"], w["answer"]
    heading = written_code(answer.get("heading"))[:4]
    if heading not in headings:
        return blocked("Which of these describes the item?" if headings else "Could you describe what the item is, what it is made of and what it is used for?",
                       [{"code": h, "path": [heading_text(h, hts_map)], "detail": "", "shared": ""} for h in headings])

    codes = under(heading, hts_map)
    assumed = [a for a in answer.get("assumed") or [] if isinstance(a, dict) and a.get("fact")]
    # a line that an assumption ruled out is still possible
    kept = {written_code(p) for p in [*(answer.get("possible") or []), *(a.get("otherwise") for a in assumed)]}
    possible = [c for c in codes if digits(c) in kept]
    best = next((c for c in possible if digits(c) == written_code(answer.get("best"))), "")
    if not possible:
        possible = children(heading, hts_map)
    if len(possible) > MAX_OPTIONS:  # offer the split they share, the next choice follows from there
        shared = commonprefix([digits(c) for c in possible])
        possible = children(shared[: len(shared) // 2 * 2], hts_map)
    while len(possible) == 1 and children(digits(possible[0]), hts_map):
        possible = children(digits(possible[0]), hts_map)
    cited = {str(c).strip("[] ") for c in answer.get("notes") or []}
    used: Dict[str, List[str]] = {}  # one note can stand in several pieces
    for n in w["given"]:  # the official text, only of notes the model was given
        if n["name"] in cited:
            used.setdefault(n["name"], [n["lead"]] if n["lead"] else []).append(n["text"])
    audit = {
        "headings_considered": headings, "heading": heading, "alternative_heading": answer.get("alternative") or "",
        "reasoning": str(answer.get("reason") or ""), "assumed": "; ".join(str(a["fact"]) for a in assumed),
        "model_calls": w["calls"], "ruling": ruled(rulings[heading]) if rulings.get(heading) else "",
        "notes": [{"name": name, "text": " ".join(texts)} for name, texts in used.items()],
    }
    if len(possible) == 1:
        return {"confidence": "high", "final_code": possible[0], "description": full_text(possible[0], hts_map), **audit}
    question = str(answer.get("question") or "") or "Which of these describes the item?"
    return {**blocked(question, choices(possible, hts_map)), "suggested_code": next((c for c in possible if best and digits(best).startswith(digits(c))), ""), **audit}


def without_model(headings: List[tuple], hts_map: Dict[str, dict]) -> dict:
    """The closest headings to choose from, build_question goes on from there. Never a final code: the first heading
    is wrong too often. `headings`: (heading, closest customs ruling or None), best first."""
    options = []
    for h, ruling in headings:
        if len(options) == MAX_OPTIONS or not (codes := under(h, hts_map)):
            continue
        covers = "; ".join(_plain(full_text(c, hts_map)) for c in children(digits(codes[0]), hts_map))
        example = f"Customs ruled here on: {ruled(ruling)}. " if ruling else ""
        options.append({"code": codes[0], "path": [_plain(hts_map[codes[0]]["description"])], "shared": "",  # some headings have no row of their own
                        "detail": example + (covers if len(covers) <= 200 else covers[:199] + "…")})
    return blocked("The AI is not available now, so pick the heading yourself. Which of these closest matches covers the item?", options)


def blocked(question: str, options: List[dict] = ()) -> dict:
    return {"confidence": "low", "final_code": "", "question": question, "options": list(options)}
