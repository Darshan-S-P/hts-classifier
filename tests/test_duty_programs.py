from datetime import date

from api.services.duty_programs import apply, review, wording
from update_schedule import cited_note, duty_programs, origin_duties

EU = "member countries of the European Union shall include the following: Austria, Czechia (Czech Republic)."
METAL = "(a) Except as provided in heading {h}, headings {h} and {h} provide the ordinary customs duty treatment of articles of steel of heading 7206 or 7326.90.86 in 2025."
ALL = "(a) Heading {h} imposes additional duties on imports of all products of Brazil."
METALS, BRAZIL = (wording(t.format(h="9903.82.02")) for t in (METAL, ALL))
DECIDED = {
    METALS: {"wording": METALS, "kind": "section_232", "name": "metals", "certain": ["72"]},
    BRAZIL: {"wording": BRAZIL, "kind": "country", "name": "Brazil", "certain": []},
}


def release(metal="9903.82.02", metal_note=16, brazil="9903.05.01", brazil_note=20, opening=METAL):
    def entry(rate, text):
        return {"general": f"The duty provided in the applicable subheading + {rate}%", "description": text}

    entries = {
        "7206.10.00": entry(0, "Steel"), "7326.90.86": entry(0, "Other"),
        metal: entry(50, f"Articles of steel, as provided for in U.S. note {metal_note} to this subchapter"),
        brazil: entry(25, f"Articles the product of Brazil, as provided for in U.S. note {brazil_note} to this subchapter"),
    }
    text = f"{EU} {metal_note}. {opening.format(h=metal)} {brazil_note}. {ALL.format(h=brazil)}"
    duties, unread = origin_duties(entries, text, date(2026, 12, 22))
    return {"duties": duties, "unread": unread, "programs": duty_programs(text, entries)}


def test_a_renumbered_program_is_recognized():
    for version in (release(), release("9905.10.01", 7, "9907.20.01", 8)):
        used = apply(version, DECIDED)
        assert review(version, DECIDED)["open"] == []
        assert used["section_232"] == {"metals": ["7206", "73269086"]} and used["certain"] == {"metals": ["72"]}
        assert [d["rate"] for d in used["duties"]["BR"]] == ["25"]


def test_what_nobody_decided_stops_the_version():
    reworded = release(opening="(a) Headings {h} and {h} lay down a national security duty on steel of heading 7206.")
    assert [t.split(" ", 1)[1][:20] for t in review(reworded, DECIDED)["open"]] == ["is new or reworded. ", "is not in this versi"]
    assert apply(reworded, DECIDED)["section_232"] == {}
    key = review(reworded, DECIDED)["programs"][0]["wording"]
    assert review(reworded, {**DECIDED, key: {**DECIDED[METALS], "wording": key}})["open"] == []  # same name: the reworded one


def test_ended_programs_are_not_applied():
    ended = {**DECIDED, BRAZIL: {**DECIDED[BRAZIL], "kind": "ended"}}
    assert apply(release(), ended)["duties"] == {} and review(release(), ended)["open"] == []


def test_quota_notes_are_no_extra_duty():
    assert cited_note("0402.10.10", "Described in additional U.S. note 10 to this chapter") == "0402.10.10"
    assert cited_note("9903.82.18", "of a country in general note 3(b), as provided for in U.S. note 16 to this subchapter") == "9903/16"
