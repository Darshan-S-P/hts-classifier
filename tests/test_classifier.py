import json

from api.services.classifier import children, choices, classify, legal_notes, outline, parse_json, without_model


def row(code, indent, text, groups=()):
    return {"htsno": code, "indent": str(indent), "description": text, "groups": list(groups)}


HTS = {e["htsno"]: e for e in [
    row("6109", 0, "T-shirts, singlets, tank tops, knitted:"),
    row("6109.10.00", 1, "Of cotton"),
    row("6109.10.00.12", 4, "Men's", ["Men's or boys':", "Other T-shirts:"]),
    row("6109.10.00.18", 4, "Men's", ["Men's or boys':", "Tank tops:"]),
    row("6109.90.10.00", 1, "Of man-made fibers"),
]}


def run(*answers, item="shirt", found=("6109.10.00.12",), notes=(), ruling=None):
    replies, prompts = iter(answers), []

    def ask(prompt):
        prompts.append(prompt)
        return next(replies)

    return {**classify(item, HTS, ask, lambda text: [(h[:4], ruling) for h in found], list(notes)), "prompts": prompts}


def test_outline_keeps_group_titles():
    text = outline(list(HTS), HTS)
    assert text.count("Men's or boys':") == 1  # shared group is written once
    assert text.index("Tank tops:") < text.index("6109.10.00.18")
    assert children("6109", HTS) == ["6109.10.00", "6109.90.10.00"]


def test_final_code_question_and_bad_replies():
    done = run('```json\n{"heading": "6109", "reason": "a \\u00 b", "possible": ["6109100012 Mens, under 10 kg"]}\n```')
    assert done["final_code"] == "6109.10.00.12" and "Other T-shirts" in done["description"]
    assert done["model_calls"] == len(done["prompts"]) == 1

    asked = run('{"heading": "6109", "possible": ["6109.10.00.12", "6109.10.00.18"], "best": "6109.10.00.18", "question": "Tank top or T-shirt?"}')
    assert asked["question"] == "Tank top or T-shirt?"
    assert [o["code"] for o in asked["options"]] == ["6109.10.00.12", "6109.10.00.18"]
    assert asked["suggested_code"] == "6109.10.00.18" and asked["final_code"] == ""

    # invented codes and broken replies end in a question, never in a code
    invented = run('{"heading": "6109", "possible": ["8517.13.00.00"]}')
    assert invented["final_code"] == "" and len(invented["options"]) == 2
    for reply in ("sorry", "", '{"heading": "9999", "possible": ["9999.10"]}'):
        assert run(reply)["final_code"] == ""
    assert run("", found=())["options"] == []
    assert parse_json("[1]") == {}


def test_heading_the_search_missed_is_read_in_a_second_call():
    done = run('{"heading": "6109"}', '{"heading": "6109", "possible": ["6109.90.10.00"]}', found=())
    assert done["final_code"] == "6109.90.10.00" and done["model_calls"] == 2
    assert "6109.90.10.00" not in done["prompts"][0] and "6109.90.10.00" in done["prompts"][1]


def test_an_assumption_becomes_a_question():
    asked = run('{"heading": "6109", "possible": ["6109.10.00.12"], "best": "6109.10.00.12",'
                ' "assumed": [{"fact": "not a tank top", "otherwise": "6109.10.00.18"}, "odd"]}')
    assert asked["final_code"] == "" and asked["suggested_code"] == "6109.10.00.12" and asked["assumed"] == "not a tank top"
    assert [o["code"] for o in asked["options"]] == ["6109.10.00.12", "6109.10.00.18"]


def test_the_model_is_asked_three_times_at_most():
    done = run('{"heading": "6109"}', '{"heading": "6109"}', '{"heading": "6109"}', found=())
    assert done["model_calls"] == 3 and done["final_code"] == "" and len(done["options"]) == 2


def note(number, text, names=(), removes=(), goes_to=(), tags=(), covers=("39",)):
    return {"name": f"Chapter 39, note {number}", "block": f"Chapter 39, note {number.split('(')[0]}", "lead": "", "text": text, "tags": list(tags),
            "covers": list(covers), "names": list(names), "removes": list(removes), "goes_to": list(goes_to)}


def test_only_notes_that_matter_for_the_likely_headings_are_used():
    out = {"removes": ["39"]}
    notes = [note("1", "This chapter does not cover:", **out), note("1(a)", "to rubber", goes_to=["40"], **out), note("1(b)", "to toys", goes_to=["95"], **out),
             note("2", "This chapter does not cover:", **out), note("2(a)", "to wood", goes_to=["44"], **out),
             note("3", "a definition"), note("4", "about 3917", names=["3917"]), note("5", "about 3926.90", names=["392690"]),
             note("6", "a quota", tags=["quota"]), note("8", '"subject to cotton restraints" means'), note("7", "another chapter", covers=["40"])]
    assert [n["text"] for n in legal_notes(["3926", "8708"], ["4016"], notes)] == ["This chapter does not cover:", "to rubber", "a definition", "about 3926.90"]


def test_a_note_that_a_used_note_refers_to_is_used_too():
    notes = [note("1", "wood", names=["44"]), note("2", "as under note 1(a) to this chapter and note 5 to chapter 82"), note("3", "steel", names=["72"]),
             {**note("5", "tools", covers=["82"]), "block": "Chapter 82, note 5"}, {**note("6", "knives", covers=["82"]), "block": "Chapter 82, note 6"}]
    assert [n["text"] for n in legal_notes(["3926"], [], notes)] == ["wood", notes[1]["text"], "tools"]


def test_the_model_sees_the_customs_ruling_and_statistical_notes_apart():
    ruling = {"id": "NY N1", "year": "2024", "code": "6109100012", "subject": "a men's T-shirt", "about": "It has short sleeves."}
    counts = {**note("1", "for counting", covers=["61"]), "name": "Chapter 61, statistical note 1"}
    found = run('{"heading": "6109", "possible": ["6109.10.00.12"], "best": "6109.10.00.12"}', ruling=ruling, notes=[counts, note("2", "the law", covers=["61"])])
    assert "a men's T-shirt (NY N1, 2024). It has short sleeves." in found["prompts"][0] and found["ruling"] == "a men's T-shirt (NY N1, 2024)"
    assert found["prompts"][0].index("the law") < found["prompts"][0].index("Statistical notes.") < found["prompts"][0].index("for counting")


def test_only_notes_the_model_was_given_are_quoted():
    shirts = {**note("6", "Babies' garments", covers=["61"]), "name": "Chapter 61, note 6", "block": "Chapter 61, note 6"}
    found = run('{"heading": "6109", "possible": ["6109.10.00.12"], "best": "6109.10.00.12", "notes": ["[Chapter 61, note 6]", "Chapter 61, note 99"]}', notes=[shirts, {**shirts, "text": "up to 86 cm"}])
    assert found["notes"] == [{"name": "Chapter 61, note 6", "text": "Babies' garments up to 86 cm"}]


def test_choices_lead_with_what_sets_them_apart():
    shirts = {e["htsno"]: e for e in [
        row("6109", 0, "T-shirts:"),
        row("6109.10.00", 1, "Of cotton"),
        row("6109.10.00.12", 4, "Men's (338)", ["Men's or boys':", "Other T-shirts:"]),
        row("6109.10.00.18", 4, "Men's (338)", ["Men's or boys':", "Tank tops:"]),
        row("6109.90", 1, "Of other textile materials:"),
        row("6109.90.10", 2, "Of man-made fibers"),
        row("6109.90.10.07", 3, "Men's (638)"),
        row("6109.90.80", 2, "Other"),
        row("6109.90.80.10", 3, "Men's (838)"),
    ]}

    def shown(*codes):
        return [(o["path"], o["detail"]) for o in choices(list(codes), shirts)]

    other = "Of other textile materials"
    assert shown("6109.90.80.10", "6109.10.00.12", "6109.90.10.07") == [
        (["Of cotton"], "Men's or boys' › Other T-shirts › Men's"),
        ([other, "Of man-made fibers"], "Men's"), ([other, "None of the above"], "Men's")]
    # a line that is not offered is named, what all options share is left out
    assert shown("6109.10.00.12", "6109.90.80.10")[1] == ([other], "None of these: Of man-made fibers › Men's")
    assert shown("6109.10.00.12", "6109.10.00.18") == [(["Other T-shirts"], "Men's"), (["Tank tops"], "Men's")]
    assert {o["shared"] for o in choices(["6109.10.00.12", "6109.10.00.18"], shirts)} == {"Of cotton › Men's or boys'"}
    assert shown("6109.10.00.12") == [(["Men's"], "")]


def test_without_the_model_the_user_picks_a_heading():
    hts = {**HTS, "7223.00": row("7223.00", 0, "Wire of stainless steel:"), "7223.00.10": row("7223.00.10", 1, "Round wire")}
    ruling = {"id": "NY N1", "year": "2024", "code": "6109100012", "subject": "a cotton T-shirt"}
    reply = without_model([("6109", ruling), ("9999", None), ("7223", None)], hts)
    assert reply["final_code"] == "" and [o["code"] for o in reply["options"]] == ["6109", "7223.00"]
    assert reply["options"][0]["path"] == ["T-shirts, singlets, tank tops, knitted"]
    assert reply["options"][0]["detail"] == "Customs ruled here on: a cotton T-shirt (NY N1, 2024). Of cotton; Of man-made fibers"
