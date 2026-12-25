"""What each program of extra duties in the schedule means, decided by a person and kept in the database.

The schedule prints duties that ended and never says "Section 232", so this cannot be read from it. A program is known by
the wording that opens its legal note, not by its number: renumbered it is still recognized, reworded or new it has to
be decided before the version can go live. duty_programs.json only fills the table when it is first created.
"""
import json
import re
from pathlib import Path
from typing import Dict, List

from sqlalchemy import text

KINDS = ("country", "section_232", "not_calculated", "ended")
FIRST = Path(__file__).with_suffix(".json")
FIRST_HEADINGS = FIRST.with_name("duty_headings.json")


def wording(opening: str) -> str:
    """The first words of a note without the codes, dates and lists of headings in them."""
    words = re.findall(r"[a-z]+", re.sub(r"\(\w{1,4}\)|<[^>]+>", " ", opening.lower()))
    return " ".join([w for w in words if w not in ("heading", "headings", "subheading", "subheadings", "and", "or", "through", "for")][:60])


def heading_key(heading: dict) -> str:
    """A Section 232 heading by its wording and rate: some differ only in the rate."""
    return f"{wording(heading['about'])} | {' '.join(filter(None, heading['general']))}"


def create_table(conn) -> None:
    if conn.scalar(text("SELECT to_regclass('duty_heading')")):
        return
    conn.execute(text("SELECT pg_advisory_xact_lock(9903)"))  # two servers may start at once
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS duty_program (wording text PRIMARY KEY, kind text NOT NULL, name text NOT NULL,
            certain text[] NOT NULL DEFAULT '{}', changed_at timestamptz NOT NULL DEFAULT now())
    """))
    conn.execute(text("ALTER TABLE duty_program ENABLE ROW LEVEL SECURITY"))  # closed to Supabase's public API
    conn.execute(text("""
        INSERT INTO duty_program (wording, kind, name, certain) VALUES (:wording, :kind, :name, :certain) ON CONFLICT DO NOTHING
    """), json.loads(FIRST.read_text(encoding="utf-8")))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS duty_heading (wording text PRIMARY KEY, needs text NOT NULL, usual boolean NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT now())
    """))
    conn.execute(text("ALTER TABLE duty_heading ENABLE ROW LEVEL SECURITY"))
    conn.execute(text("INSERT INTO duty_heading (wording, needs, usual) VALUES (:wording, :needs, :usual) ON CONFLICT DO NOTHING"),
                 json.loads(FIRST_HEADINGS.read_text(encoding="utf-8")))
    conn.commit()


def decisions(conn) -> Dict[str, dict]:
    create_table(conn)
    return {r["wording"]: dict(r) for table in ("SELECT wording, kind, name, certain FROM duty_program", "SELECT wording, needs, usual FROM duty_heading")
            for r in conn.execute(text(table)).mappings()}


def decide(conn, wording: str, kind: str, name: str, certain: List[str]) -> None:
    create_table(conn)
    conn.execute(text("""
        INSERT INTO duty_program (wording, kind, name, certain) VALUES (:w, :k, :n, :c)
        ON CONFLICT (wording) DO UPDATE SET kind = :k, name = :n, certain = :c, changed_at = clock_timestamp()
    """), {"w": wording, "k": kind, "n": name, "c": certain})
    conn.commit()


def decide_heading(conn, wording: str, needs: str, usual: bool) -> None:
    create_table(conn)
    conn.execute(text("""
        INSERT INTO duty_heading (wording, needs, usual) VALUES (:w, :n, :u)
        ON CONFLICT (wording) DO UPDATE SET needs = :n, usual = :u, changed_at = clock_timestamp()
    """), {"w": wording, "n": needs, "u": usual})
    conn.commit()


def headings_232(program: dict, name: str, decided: Dict[str, dict]) -> List[dict]:
    """The headings of a Section 232 note, each with its product codes and what a person said about it: `needs`, when it
    applies, and `usual`, the rate when nothing special is claimed. `needs` is None while nobody has decided."""
    found = []
    for h in program.get("options", []):
        if h["general"] == ["add", "0"] and "equal to or greater than" in h["description"]:
            continue  # the other half of "at least 15% in total"
        codes = [c for path in h["goods"] for c in program["lists"][path]]
        d = decided.get(heading_key(h), {})
        found.append({**h, "name": name, "goods": codes, "wording": heading_key(h), "needs": d.get("needs"), "usual": d.get("usual", False)})
    return found


def apply(schedule: dict, decided: Dict[str, dict]) -> dict:
    """The schedule with the duties and product lists that count. Versions loaded before this file have no `programs`,
    their duties and lists were chosen when they were loaded."""
    lists = {"section_232": {}, "not_calculated": {}}
    kinds, headings = {}, []
    for p in schedule.get("programs", []):
        d = decided.get(wording(p["opening"]), {})
        kinds[p["note"]] = d.get("kind")
        if d.get("kind") in lists:
            mine = headings_232(p, d["name"], decided) if d["kind"] == "section_232" else []
            headings += mine
            lists[d["kind"]].setdefault(d["name"], []).extend({c for h in mine for c in h["goods"]} or p["codes"])
    if "programs" not in schedule:
        lists["section_232"] = schedule["section_232"]
    return {**schedule, **lists, "certain": {d["name"]: d["certain"] for d in decided.values() if d.get("kind") == "section_232"},
            "headings_232": headings, "free_of_country_duty": schedule.get("free_of_country_duty", []),
            "duties": {c: kept for c, ds in schedule["duties"].items()
                       if (kept := [d for d in ds if "note" not in d or kinds.get(d["note"]) == "country"])}}


def review(schedule: dict, decided: Dict[str, dict]) -> dict:
    """The programs of a version with their decisions, and what is still open."""
    if "programs" not in schedule:
        return {"programs": [], "open": []}
    with_duty = {d["note"] for ds in schedule["duties"].values() for d in ds}
    programs, todo, listed = [], [], apply(schedule, decided)["section_232"]
    for p in schedule["programs"]:
        key = wording(p["opening"])
        d = decided.get(key)
        problem = None
        if not d:
            problem = "is new or reworded. Say what it is."
        elif d["kind"] == "country" and (bad := [u for u in schedule["unread"] if u["note"] == p["note"]]):
            problem = "names an origin that cannot be read: " + "; ".join(f"{u['code']} {u['origin'][:60]}" for u in bad[:5])
        elif d["kind"] == "country" and p["note"] not in with_duty and set(p["rates"]) != {"+0%"}:
            problem = "has no duty by country that can be read."
        elif d["kind"] == "section_232" and not listed[d["name"]]:
            problem = "has no product codes that can be read."
        if problem:
            todo.append(f"{d['name'] if d else p['note']} {problem}")
        mine = headings_232(p, d["name"], decided) if d and d["kind"] == "section_232" else []
        mine = [h for h in mine if h["goods"]]
        if new := [h["code"] for h in mine if h["needs"] is None]:
            todo.append(f"{d['name']}: say when {', '.join(new)} {'apply' if len(new) > 1 else 'applies'}.")
        programs.append({"rules": [{k: h[k] for k in ("code", "general", "description", "wording", "needs", "usual")} for h in mine],
                         "note": p["note"], "opening": p["opening"], "headings": p["headings"], "rates": p["rates"],
                         "codes": len(p["codes"]), "wording": key, "problem": problem,
                         **{k: (d or {}).get(k) for k in ("kind", "name", "certain")}})
    names = {p["name"] for p in programs}
    for key, d in decided.items():
        if d.get("kind", "ended") != "ended" and d["name"] not in names:
            problem = "is not in this version. If it was reworded, give the new one the same name. Else mark it as ended."
            todo.append(f"{d['name']} {problem}")
            programs.append({"note": None, "opening": key, "headings": [], "rates": [], "codes": 0, "rules": [], "problem": problem, **d})
    return {"programs": programs, "open": todo}
