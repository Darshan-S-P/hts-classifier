"""Load the current USITC release into the database as a draft version, then make it live.

    python -m api.services.schedule_update [--reload]

A version is one `document` row (meta: release, status draft/live/archived, checks, changes, schedule) with its
codes in `node` and its notes in `gn_content_chunks`. Nothing a user sees changes until activate().

shortcut: old versions are kept, about 250 MB each; delete archived ones when the vector search gets slow
"""
import json
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

from sqlalchemy import func, insert, text
from sqlmodel import select

from update_schedule import current_release, download

from ..database.combinedModel import CountryMaster, Document, GnChunkTag, GnContentChunk, GnTag, Node
from ..database.database import SessionLocal
from . import duty_programs, llm, notes_files
from .classifier import parse_json
from .embedding_service import embed
from .indices import IndexManager
from .notes_parser import TAGS, codes_in
from .tariff import origin_rules

RATES = ("general", "special", "other")
SUMMARY_FROM = 300  # characters; shorter pieces are read as they are
# without it every row with another empty field starts a new round trip: an hour to a database far away
ONE_BATCH = {"render_nulls": True}
SUMMARY_BATCH, SUMMARY_CHARS = 12, 7000  # a call; more text runs into the model's time limit

def step(text: str) -> None:
    print(text, flush=True)


def update(reload: bool = False) -> str:
    step("Looking up the current release")
    release = current_release()
    with SessionLocal() as db:
        document_id = db.scalar(
            select(func.max(Document.id)).where(Document.meta["release"].astext == release["description"]))
    if document_id is None or reload:
        document_id = load(release)
    return f"{release['description']}: {summarize(document_id)}"


# ── load ─────────────────────────────────────────────────────────────────────

def load(release: dict) -> int:
    step("Downloading the schedule")
    schedule = download(release)
    entries = schedule.pop("entries")
    with SessionLocal() as db:
        rows = db.exec(select(CountryMaster.country, CountryMaster.full_country_name, CountryMaster.iso_2a)).all()
    names = {n.strip().lower(): iso or name for name, full, iso in rows for n in (name, full) if n and len(n.strip()) > 3}

    step("Downloading the notes")
    with tempfile.TemporaryDirectory() as tmp:
        files = notes_files.note_names(entries)
        if missing := notes_files.download(Path(tmp), files):
            raise ValueError(f"USITC did not send: {', '.join(missing)}. Nothing was changed, try again later.")
        pieces, lost, find_countries, words = [], [], country_finder(names), materials(entries)
        for i, name in enumerate(files, 1):
            step(f"Reading the notes, {i} of {len(files)}")
            tagged, gone = notes_files.parse(Path(tmp), name, find_countries, words)
            pieces += tagged
            lost += gone
    checks = notes_files.check(pieces, lost, entries, set(names))
    checks.append(check_origins(pieces, {n.strip().lower(): iso for name, full, iso in rows for n in (name, full) if n and iso}))

    if not schedule["programs"]:
        checks.append({"result": "FAIL", "text": "No legal note behind an extra duty was found in chapter 99", "details": []})

    IndexManager.refresh()
    old_id = IndexManager.document_id
    kept, texts = search_texts(old_id, entries)
    vectors = {}
    codes = sorted(texts, key=lambda c: len(texts[c]))  # a batch is as slow as its longest text
    for i in range(0, len(codes), 32):
        step(f"Preparing the search, {i} of {len(codes)} new or changed codes")
        batch = codes[i:i + 32]
        vectors.update(zip(batch, embed([texts[c] for c in batch])))

    step("Saving")
    with SessionLocal() as db:  # one transaction: a version is there completely or not at all
        changes = compare(IndexManager.hts_json_map, entries, IndexManager.schedule,
                          duty_programs.apply(schedule, duty_programs.decisions(db.connection())))
        changes["notes"] = compare_notes(db, old_id, pieces)
        document = Document(source_name=release["description"], source_type="application/json", meta={
            "release": schedule["release"], "effective": schedule["effective"], "status": "draft",
            "codes": len(entries), "notes": len(pieces), "checks": checks, "changes": changes, "schedule": schedule})
        db.add(document)
        db.flush()
        db.execute(insert(Node).execution_options(**ONE_BATCH), [{
            "level": "HTS", "hts_code": e["htsno"], "text": e["description"], "chapter_no": int(e["htsno"][:2]),
            "level_id": f"HTS/{e['htsno']}", "extra_metadata": e, "document_id": document.id,
            "enriched_text": texts.get(e["htsno"]), "embedding": vectors.get(e["htsno"]),
        } for e in entries])
        db.execute(text("""
            UPDATE node n SET enriched_text = o.enriched_text, embedding = o.embedding FROM node o
            WHERE n.document_id = :new AND o.document_id = :old AND o.hts_code = n.hts_code AND n.hts_code = ANY(:kept)
        """), {"new": document.id, "old": old_id, "kept": kept})
        save_notes(db, document.id, pieces)
        db.commit()
        return document.id


def check_origins(pieces: List[dict], countries: dict) -> dict:
    try:
        rules = origin_rules([{**p, "path": p["path"] or ""} for p in pieces if p["source"].startswith("GN ")], countries)
    except ValueError as e:
        return {"result": "FAIL", "text": str(e), "details": []}
    if rules["unread"]:
        return {"result": "FAIL", "text": "Countries of a trade program could not be read", "details": rules["unread"]}
    lists: dict = {}
    for country, symbols in sorted(rules["programs"].items()):
        for s in symbols:
            lists.setdefault(s, []).append(country)
    ends = "".join(f". {s} ends {day}" for s, day in sorted(rules["until"].items()))
    return {"result": "PASS", "details": [f"{s}: {', '.join(lists[s])}" for s in sorted(lists)], "text": f"Column 2: {', '.join(sorted(rules['column2']))}. Trade agreements: "
            f"{', '.join(sorted(rules['agreements']))}. Lapsed: {', '.join(sorted(rules['lapsed'])) or 'none'}{ends}"}


def country_finder(names: dict) -> Callable[[str], List[str]]:
    pattern = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")\b", re.I)
    # "United States" stands in nearly every note and is never the origin meant
    return lambda t: sorted({names[m.lower()] for m in pattern.findall(t)} - {"US"})


def materials(entries: List[dict]) -> Optional[re.Pattern]:
    """The schedule's own material words: rows such as "Of cotton:" that stand under at least three headings."""
    seen = {}
    for e in entries:
        if int(e["htsno"][:2]) >= 25:  # before that "Of swine:" is an animal
            for line in (e["description"], *e["groups"]):
                if m := re.fullmatch(r"Of ((?!other)[a-z]+(?: [a-z]+)?):?", line):
                    seen.setdefault(m[1], set()).add(e["htsno"][:4])
    words = sorted((w for w, headings in seen.items() if len(headings) > 2), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.I) if words else None


def search_texts(old_id: Optional[int], entries: List[dict]) -> tuple:
    """(codes that keep their search text and vector, {code: search text} for new and changed ones).
    A code keeps them when its own wording and that of the lines above it did not change."""
    new = {e["htsno"]: e for e in entries}
    with SessionLocal() as db:
        rows = db.exec(select(Node.hts_code, Node.extra_metadata, Node.enriched_text)
                       .where(Node.document_id == old_id, Node.embedding.is_not(None))).all()
    old = {code: meta or {} for code, meta, _ in rows}
    titles = {}
    for code, _, enriched in rows:
        if enriched and enriched.startswith("Chapter: "):
            titles.setdefault(code[:2], Counter())[enriched.split(" | ")[0]] += 1

    def wording(source, code):
        lines = [source[c]["description"].strip() for n in (4, 7, 10, 13) if (c := code[:n]) in source and len(c) == n]
        # the first database load did not keep the lines without a code
        return lines, source[code].get("groups") if "groups" in old.get(code, {}) else None

    kept, texts = [], {}
    for code, e in new.items():
        if int(code[:2]) >= 98:
            continue  # not searched
        if code in old and wording(old, code) == wording(new, code):
            kept.append(code)
            continue
        parts = [titles[code[:2]].most_common(1)[0][0]] if code[:2] in titles else []
        if code[:4] != code and code[:4] in new:
            parts.append(f"Heading: {new[code[:4]]['description'].strip()}")
        if e["groups"]:
            parts.append(f"Group: {e['groups'][-1].strip()}")
        texts[code] = " | ".join([*parts, f"Description: {e['description'].strip()}"])
    return kept, texts


def save_notes(db, document_id: int, pieces: List[dict]) -> None:
    summaries = dict(db.exec(select(GnContentChunk.raw_text, GnContentChunk.summary).where(GnContentChunk.summary.is_not(None))).all())
    tags = dict(db.exec(select(GnTag.name, GnTag.id)).all())
    for name in TAGS:
        if name not in tags:
            tag = GnTag(name=name)
            db.add(tag)
            db.flush()
            tags[name] = tag.id
    ids = db.scalars(insert(GnContentChunk).returning(GnContentChunk.id, sort_by_parameter_order=True)
                     .execution_options(**ONE_BATCH), [{
        "document_id": document_id, "source": p["source"], "source_subdivision": p["path"], "raw_text": p["text"],
        "gn_number": int(p["source"][3:]) if re.fullmatch(r"GN \d+", p["source"]) else None,
        "applicable_hts_scope": ", ".join(p["hts_codes"]) or None, "summary": summaries.get(p["text"]),
        "structured_payload": {k: p[k] for k in ("context", "kind", "page", "lead", "removes", "goes_to", "hts_codes",
                                                 "origins", "code_origins", "dates", "materials")},
    } for p in pieces]).all()
    db.execute(insert(GnChunkTag), [{"chunk_id": i, "tag_id": tags[t]} for i, p in zip(ids, pieces) for t in p["tags"]])


# ── what changed ─────────────────────────────────────────────────────────────

def compare(old: dict, entries: List[dict], old_schedule: dict, schedule: dict) -> dict:
    """Against the version in use, so the list shows what would change for users."""
    new = {e["htsno"]: e for e in entries}
    both = [c for c in new if c in old]

    def line(source, code):
        return f"{code} {source[code]['description']}"

    duties = []
    before, after = old_schedule.get("duties", {}), schedule["duties"]
    for origin in sorted(before.keys() | after.keys()):
        a, b = ({json.dumps({k: v for k, v in d.items() if k != "note"}, sort_keys=True) for d in s.get(origin, [])} for s in (before, after))
        if a != b:
            duties.append(f"{origin}: " + ", ".join(sorted({json.loads(d)["code"] for d in a ^ b})))
    return {
        "added": [line(new, c) for c in new if c not in old],
        "removed": [line(old, c) for c in old if c not in new],
        "rates": [f"{c} {r}: {old[c][r] or 'none'} → {new[c][r] or 'none'}" for c in both for r in RATES
                  if (old[c][r] or "") != (new[c][r] or "")],
        "wording": [f"{c}: {old[c]['description']} → {new[c]['description']}" for c in both
                    if old[c]["description"] != new[c]["description"]],
        "chapter_99_duties": duties,
        "product_lists": [part for part in ("exemptions", "exclusions", "section_232", "not_calculated") if old_schedule.get(part, {}) != schedule[part]],
    }


def compare_notes(db, old_id: Optional[int], pieces: List[dict]) -> Optional[dict]:
    rows = db.exec(select(GnContentChunk.source, GnContentChunk.source_subdivision, GnContentChunk.raw_text)
                   .where(GnContentChunk.document_id == old_id)).all()
    if not rows:
        return None  # the first version with notes
    old, new = {tuple(r) for r in rows}, {(p["source"], p["path"], p["text"]) for p in pieces}
    return {name: [f"{s} {path}: {t[:300]}" for s, path, t in sorted(part)] for name, part in (("added", new - old), ("removed", old - new))}


# ── summaries ────────────────────────────────────────────────────────────────

PROMPT = """Summarize each of these US tariff schedule notes for a customs classifier.
Use one or two plain sentences a note. Keep every condition, exception, percentage and "not". Name only HTS codes the note names. Add nothing.
Answer with JSON only: {"<id>": "<summary>", ...}

"""


def to_summarize(document_id: int):
    """Long text only. Product rules of the trade agreements and statistical notes are looked up, not read."""
    context = GnContentChunk.structured_payload["context"].astext
    return select(GnContentChunk).where(
        GnContentChunk.document_id == document_id, GnContentChunk.summary.is_(None),
        GnContentChunk.structured_payload["kind"].astext == "text", func.length(GnContentChunk.raw_text) > SUMMARY_FROM,
        context.not_like("%tatistical%"), GnContentChunk.source.not_like("GSN%"),
        ~(GnContentChunk.source.like("GN %") & context.op("~*")("^(chapter|section) ")),
    ).order_by(GnContentChunk.id)


def summarize(document_id: int) -> str:
    """One model call for a batch of notes. A note whose text did not change already has its summary."""
    with SessionLocal() as db:
        chunks, done, bad = db.exec(to_summarize(document_id)).all(), 0, 0
        i = 0
        while i < len(chunks):
            step(f"Summarizing notes, {i} of {len(chunks)}")
            batch, size = {}, 0
            while i < len(chunks) and (not batch or len(batch) < SUMMARY_BATCH and size + len(chunks[i].raw_text) <= SUMMARY_CHARS):
                batch[str(chunks[i].id)] = chunks[i]
                size += len(chunks[i].raw_text)
                i += 1
            notes = {k: f"{c.structured_payload['lead']} {c.raw_text}".strip() for k, c in batch.items()}
            try:
                answer = parse_json(llm.ask(PROMPT + json.dumps(notes, ensure_ascii=False)))
            except llm.QuotaExceeded as e:
                step(str(e))
                break
            except RuntimeError as e:  # this batch failed, the next may work
                step(str(e))
                answer = {}
            good = {k: s.strip() for k, s in answer.items() if k in batch and isinstance(s, str) and s.strip()
                    and set(codes_in(s)) <= set(codes_in(notes[k]))}
            for k, summary in good.items():
                batch[k].summary = summary
            db.commit()
            done += len(good)
            bad = 0 if good else bad + 1
            if bad == 3:
                break
        left = len(chunks) - done
    return f"{done} notes summarized" + (f", {left} still without a summary. Run the update again to continue." if left else ".")


# ── versions ─────────────────────────────────────────────────────────────────

def versions() -> List[dict]:
    with SessionLocal() as db:
        decided = duty_programs.decisions(db.connection())
        rows = db.execute(text("""
            SELECT d.id, d.created_at, d.meta - 'schedule' AS meta, (d.meta->'schedule') - 'exemptions' - 'exclusions' AS schedule,
                   (SELECT count(summary) FROM gn_content_chunks WHERE document_id = d.id) AS summaries
            FROM document d WHERE d.meta ? 'schedule' ORDER BY d.id DESC
        """)).all()
    return [{"id": r.id, "loaded": r.created_at.isoformat(timespec="minutes"), "summaries": r.summaries, **r.meta,
             **duty_programs.review(r.schedule, decided)} for r in rows]


def activate(document_id: int) -> None:
    """Make a version live. An archived one can be made live again."""
    with SessionLocal() as db:
        found = db.execute(text("SELECT meta - 'schedule' FROM document WHERE id = :d AND meta ? 'schedule' FOR UPDATE"),
                           {"d": document_id}).scalar()
        if not found:
            raise LookupError("There is no such version.")
        if failed := [c["text"] for c in found["checks"] if c["result"] == "FAIL"]:
            raise ValueError(f"This version did not pass its checks: {'; '.join(failed)}")
        schedule = db.execute(text("SELECT meta->'schedule' FROM document WHERE id = :d"), {"d": document_id}).scalar()
        if todo := duty_programs.review(schedule, duty_programs.decisions(db.connection()))["open"]:
            raise ValueError(f"Extra duties to decide first: {' '.join(todo)}")
        db.execute(text("UPDATE document SET meta = jsonb_set(meta, '{status}', '\"archived\"') WHERE meta->>'status' = 'live'"))
        db.execute(text("UPDATE document SET meta = meta || jsonb_build_object('status', 'live', 'live_since', CAST(:t AS text)) WHERE id = :d"),
                   {"d": document_id, "t": datetime.now(timezone.utc).isoformat(timespec="minutes")})
        db.commit()


def discard(document_id: int) -> None:
    """Delete a draft. Live and archived versions stay."""
    with SessionLocal() as db:
        if not db.execute(text("SELECT 1 FROM document WHERE id = :d AND meta->>'status' = 'draft' FOR UPDATE"), {"d": document_id}).scalar():
            raise LookupError("There is no such draft.")
        for sql in ("DELETE FROM gn_chunk_tags WHERE chunk_id IN (SELECT id FROM gn_content_chunks WHERE document_id = :d)",
                    "DELETE FROM gn_content_chunks WHERE document_id = :d", "DELETE FROM node WHERE document_id = :d",
                    "DELETE FROM document WHERE id = :d"):
            db.execute(text(sql), {"d": document_id})
        db.commit()


if __name__ == "__main__":
    step(update("--reload" in sys.argv))
