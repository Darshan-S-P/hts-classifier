import os

import pytest

if not os.getenv("DATABASE_URL"):
    pytest.skip("needs the service's settings and database", allow_module_level=True)

from api.services.schedule_update import compare, country_finder, materials  # noqa: E402


def entry(code, text, general="", groups=()):
    return {"htsno": code, "description": text, "general": general, "special": "", "other": "", "groups": list(groups)}


def test_compare_lists_what_changes_for_users():
    old = {e["htsno"]: e for e in (entry("0101", "Horses"), entry("0102", "Cattle", "1%"), entry("0103", "Swine"))}
    new = [entry("0102", "Cattle", "2%"), entry("0103", "Live swine"), entry("0104", "Sheep")]
    lists = {"exemptions": {}, "exclusions": {}, "section_232": {}, "not_calculated": {}}
    changes = compare(old, new, {"duties": {"CN": [{"code": "A", "products": []}]}, **lists},
                      {"duties": {"CN": [{"code": "A", "products": ["0102"]}], "VN": [{"code": "B"}]}, **lists, "section_232": {"x": 1}})
    assert changes == {
        "added": ["0104 Sheep"], "removed": ["0101 Horses"], "rates": ["0102 general: 1% → 2%"],
        "wording": ["0103: Swine → Live swine"], "chapter_99_duties": ["CN: A", "VN: B"], "product_lists": ["section_232"]}


def test_countries_and_materials_come_from_the_data():
    assert country_finder({"brazil": "BR", "united states": "US"})("Between the United States and Brazil") == ["BR"]
    rows = [entry(f"{h}.10", "Of cotton:") for h in ("5201", "6109", "6203")] + [entry("6109.90", "Of silk")]
    assert materials(rows).findall("cotton and silk") == ["cotton"]
