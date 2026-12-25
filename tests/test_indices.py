import os
import uuid

import pytest
from sqlalchemy import text

if not os.getenv("DATABASE_URL"):
    pytest.skip("needs a database", allow_module_level=True)

from api.database.database import engine  # noqa: E402
from api.services.indices import IndexManager, _legal_notes  # noqa: E402


def test_an_item_is_worked_out_once():
    assert IndexManager.refresh()
    item, calls = f"Test item {uuid.uuid4()}", []

    def work(reply):
        return lambda: calls.append(1) or reply

    assert IndexManager.once(item, "a", work({"heading": ""})) == {"heading": ""}  # a failed reply is not kept
    assert IndexManager.once(item, "a", work({"heading": "6109", "model_calls": 1}))["model_calls"] == 1
    assert IndexManager.once(f" {item.upper()} ", "a", work({})) == {"heading": "6109", "model_calls": 0}
    assert IndexManager.once(item, "b", work({"heading": "6110"}))["heading"] == "6110"
    assert len(calls) == 3
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM answer WHERE item = :i"), {"i": item.lower()})


def test_sections_become_their_chapters():
    def note(source, context="", removes=(), goes_to=()):
        return source, "1(a)", "Goods.", {"context": context, "removes": list(removes), "goes_to": list(goes_to)}, ["exclusion"]

    found = _legal_notes([note("Chapter 5", "Additional U.S. Notes", removes=["chapter 5"], goes_to=["section XI", "4115", "7102-7104"]),
                          note("Chapter 50", "SECTION XI / Notes"), note("Chapter 53", "SECTION XII")])
    assert [(n["removes"], n["goes_to"]) for n in found] == [(["05"], ["50", "51", "52", "4115", "7102", "7103", "7104"]), ([], [])]
    assert [(n["name"], n["block"], n["covers"]) for n in found] == [
        ("Chapter 5, additional U.S. note 1(a)", "Chapter 5, additional U.S. note 1", ["05"]), ("Section XI, note 1(a)", "Section XI, note 1", ["50", "51", "52"])]
