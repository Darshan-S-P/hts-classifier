"""The live schedule version, kept in memory."""
import hashlib
import json
import re
import threading
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import text

from ..database.database import engine
from . import duty_programs, rulings
from .tariff import origin_rules

_loading = threading.Lock()


class IndexManager:
    document_id: Optional[int] = None         # schedule version in use, node.document_id
    decided_at: Any = None                    # last change to the duty_program table
    schedule: Dict[str, Any] = {}             # release, date, Chapter 99 duties and origin rules
    hts_json_map: Dict[str, Any] = {}         # HTS code -> its row in the USITC export
    notes: List[dict] = []                    # section and chapter notes, see _legal_notes
    countries: Dict[str, str] = {}            # country name -> ISO alpha-2

    @classmethod
    def refresh(cls) -> bool:
        """Load the live version if another one was made live since. False when there is none.
        shortcut: a new server loads about 12 MB from the database, keep it in a file when that costs too much"""
        with _loading, engine.connect() as conn:
            if cls.document_id is None:
                duty_programs.create_table(conn)
            live, decided_at = conn.execute(text("""
                SELECT (SELECT id FROM document WHERE meta->>'status' = 'live'), 
                       (SELECT greatest((SELECT max(changed_at) FROM duty_program), (SELECT max(changed_at) FROM duty_heading)))
            """)).one()
            if live is None or (live, decided_at) == (cls.document_id, cls.decided_at):
                return live is not None
            schedule = duty_programs.apply(conn.scalar(text("SELECT meta->'schedule' FROM document WHERE id = :d"), {"d": live}),
                                           duty_programs.decisions(conn))
            rows = conn.scalars(text("SELECT metadata FROM node WHERE document_id = :d ORDER BY id"), {"d": live}).all()
            notes = _legal_notes(conn.execute(text("""
                SELECT source, source_subdivision, raw_text, structured_payload,
                       (SELECT array_agg(t.name) FROM gn_chunk_tags ct JOIN gn_tags t ON t.id = ct.tag_id WHERE ct.chunk_id = c.id)
                FROM gn_content_chunks c WHERE document_id = :d AND source LIKE 'Chapter%' ORDER BY id
            """), {"d": live}).all())
            countries: Dict[str, str] = {}
            for name, full_name, iso in conn.execute(
                text("SELECT country, full_country_name, iso_2a FROM country_master WHERE iso_2a IS NOT NULL")
            ):
                for n in filter(None, (name, full_name)):
                    countries.setdefault(n.strip().lower(), iso)
            general_notes = [dict(r._mapping) for r in conn.execute(text("""
                SELECT source, coalesce(source_subdivision, '') AS path, raw_text AS text,
                       coalesce(structured_payload->'origins', '[]') AS origins
                FROM gn_content_chunks WHERE document_id = :d AND source LIKE 'GN %' ORDER BY id
            """), {"d": live})]
            schedule.update(origin_rules(general_notes, countries))
            conn.execute(text("CREATE TABLE IF NOT EXISTS answer (key text PRIMARY KEY, item text NOT NULL, reply jsonb NOT NULL, created_at timestamptz DEFAULT now())"))
            conn.execute(text("ALTER TABLE answer ENABLE ROW LEVEL SECURITY"))  # closed to Supabase's public API, like the others
            conn.commit()
            cls.hts_json_map = {e["htsno"]: e for e in rows}
            cls.notes = notes
            cls.schedule, cls.countries = schedule, countries
            cls.document_id, cls.decided_at = live, decided_at
        return True

    @classmethod
    def once(cls, item: str, how: str, work: Callable[[], dict]) -> dict:
        """The stored answer for this item, else the one `work` gives. A new schedule or another `how` starts afresh."""
        item = " ".join(item.lower().split())
        key = hashlib.sha256(f"{cls.document_id}\n{how}\n{item}".encode()).hexdigest()
        with engine.connect() as conn:
            if stored := conn.scalar(text("SELECT reply FROM answer WHERE key = :k"), {"k": key}):
                return {**stored, "model_calls": 0}
        reply = work()
        if reply.get("heading"):  # not the replies that failed
            with engine.begin() as conn:
                conn.execute(text("INSERT INTO answer (key, item, reply) VALUES (:k, :i, CAST(:r AS jsonb)) ON CONFLICT DO NOTHING"),
                             {"k": key, "i": item, "r": json.dumps(reply)})
        return reply

    @classmethod
    def headings(cls, vector: List[float]) -> List[tuple]:
        """(heading, closest customs ruling or None), best first, from the rulings and the live schedule."""
        with engine.connect() as conn:
            lines = conn.execute(text("""
                SELECT left(hts_code, 4) AS heading, max(1 - (embedding <=> CAST(:v AS vector))) AS near FROM node
                WHERE document_id = :d AND embedding IS NOT NULL AND hts_code < '98' GROUP BY 1 ORDER BY 2 DESC LIMIT 50
            """), {"d": cls.document_id, "v": str(vector)}).all()
        return rulings.headings(vector, {r.heading: r.near for r in lines})

    @classmethod
    def get_rates_with_traversal(cls, hts_code: str) -> tuple:
        """General, special and column 2 rate of the code, or of the closest line above it that has one."""
        parts = hts_code.split(".")
        for i in range(len(parts), 0, -1):
            entry = cls.hts_json_map.get(".".join(parts[:i]), {})
            if (entry.get("general") or "").strip() not in ("", "N/A"):
                return entry["general"], entry.get("special") or "", entry.get("other") or ""
        return "N/A", "N/A", "N/A"


def _legal_notes(rows: List[Any]) -> List[dict]:
    """Every piece of the section and chapter notes, in printed order. `covers`: the chapters it is written for,
    `names`: the codes it is about, `removes` and `goes_to`: which goods it sends where. All as code prefixes."""
    # a section starts at the chapter its title is printed in and ends where the next one starts
    starts = {m[1]: int(source.split()[1]) for source, _, _, p, _ in rows if (m := re.match(r"SECTION ([IVX]+)", (p or {}).get("context") or ""))}

    def prefixes(scopes: List[str]) -> List[str]:
        found = []
        for scope in scopes or []:
            if m := re.fullmatch(r"(\d{4})-(\d{4})", scope):
                found += [f"{h:04}" for h in range(int(m[1]), int(m[2]) + 1)]
            elif re.match(r"\d{4}", scope):
                found.append(re.sub(r"\D", "", scope))
            elif m := re.fullmatch(r"chapter (\d+)", scope):
                found.append(m[1].zfill(2))
            elif (m := re.fullmatch(r"section ([IVX]+)", scope)) and m[1] in starts:
                end = min((c for c in starts.values() if c > starts[m[1]]), default=98)
                found += [f"{c:02}" for c in range(starts[m[1]], end)]
        return found

    notes = []
    for source, number, raw, p, tags in rows:
        *section, title = ((p or {}).get("context") or "").split(" / ")
        if "note" not in title.lower():
            continue  # the titles of sections and chapters
        place = section[0].replace("SECTION", "Section") if section else source
        kind = re.sub("s$", "", title.lower()).replace("u.s.", "U.S.")
        notes.append({"name": f"{place}, {kind} {number or ''}".strip(), "block": f"{place}, {kind} {re.split('[(]', number or '')[0]}".strip(),
                      "lead": p.get("lead") or "", "text": raw, "tags": tags or [], "covers": prefixes([place[0].lower() + place[1:]]),
                      "names": prefixes(p.get("hts_codes")), "removes": prefixes(p.get("removes")), "goes_to": prefixes(p.get("goes_to"))})
    return notes
