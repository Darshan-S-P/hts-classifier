from datetime import date
from decimal import Decimal as D

import pytest

from api.services.tariff import calculate, listed_countries, origin_rules, parse_rate, resolve_country, special_rates

DUTY = "The duty provided in the applicable subheading"
HTS = {
    "7601.10.30": {"footnotes": [{"value": "See 9903.90.08."}]},
    "9903.05.93": {"description": "Articles the product of Canada, as provided for in subdivision (g)"},
    "9903.06.06": {"description": "Articles the product of Guatemala, as provided for in subdivision (k)"},
    "9903.88.69": {"description": "Effective on or after June 15, 2024 and through January 9, 2027, articles the product of China"},
    "9903.90.08": {"general": "", "other": "35%", "description": "Articles the product of the Russian Federation, as provided for in U.S. note 30(a)"},
}


def rule(code, rate, how="add", **kw):
    return {"code": code, "rate": rate, "how": how, "description": "", **kw}


def s232(code, general, goods, needs="", **kw):
    return {"code": f"9903.82.{code}", "name": "metals", "general": general, "column2": kw.pop("column2", general), "goods": goods, "origins": None,
            "description": "", "needs": needs, "usual": needs == "", **kw}


SCHEDULE = {
    "duties": {
        "CN": [
            rule("9903.05.31", "12.5"),
            rule("9903.88.03", "25", products=["85444290"]),
            rule("9903.88.03", "25", products=["94017100"]),
            rule("9903.88.15", "7.5", products=["94017100"]),
            rule("9903.88.15", "7.5", products=["63079098"], **{"except": ["6307909870"]}),
            {**rule("9903.91.07", "50", products=["6307909870"]), "description": "on or after January 1, 2027"},
        ],
        "VN": [rule("9903.05.84", "12.5")],
        "CA": [{**rule("9903.05.29", "10"), "description": "Except for products described in headings 9903.05.85–9903.05.93, articles the product of Canada, as"}],
        "GT": [{**rule("9903.05.40", "10"), "description": "Except for products described in headings 9903.05.85–9903.05.92 and 9903.06.06, articles the product of Guatemala, as"}],
        "FR": [rule("9903.05.39", "10", "at_least")],
        "RU": [rule("9903.05.66", "12.5")],
    },
    "exemptions": [
        {"code": "9903.05.86", "from": "9903.05.20", "to": "9903.05.84", "products": ["09011100"], "needs": None},
        {"code": "9903.05.89", "from": "9903.05.20", "to": "9903.05.84", "products": ["39269099"], "needs": "review"},
        {"code": "9903.06.06", "from": "9903.05.40", "to": "9903.05.40", "products": ["6109"], "needs": "preference"},
    ],
    "exclusions": {"9903.88.69": ["8544429090"]},
    "section_232": {"metals": ["7601", "8544"]},
    "certain": {"metals": ["76"]},
    "headings_232": [
        s232("02", ["add", "50"], ["7601"]),
        s232("06", ["add", "10"], ["7601", "8544"], needs="US metal"),
        s232("09", ["add", "25"], ["8544"]),
        s232("22", ["at_least", "15"], ["8544"], origins=["JP"], column2=["add", "0"]),
        s232("03", ["add", "0"], ["7601", "8544"], needs="Little metal", not_chapters=["76"]),
        s232("01", ["add", "0"], ["7601"], needs="No metal"),
        s232("67", ["add", "200"], [], origins=["RU"], needs=None),
    ],
    "free_of_country_duty": [{"from": "9903.05.20", "to": "9903.05.84", "headings": [["9903.82.02", "9903.82.02"], ["9903.82.04", "9903.82.26"]]}],
    "not_calculated": {"quartz": ["6810"]},
    "column2": {"CU", "RU"},
    "programs": {"JM": {"E", "A"}, "KE": {"D"}},
    "until": {"D": date(2026, 12, 31)},
    "agreements": {"AU": {"AU"}, "JP": {"JP"}, "CA": {"S", "S+"}, "CR": {"P", "P+"}, "GT": {"P", "P+"}},
    "lapsed": {"A", "A+", "A*"},
}
COUNTRIES = {"taiwan": "TW", "russia": "RU"}
CABLE = ("2.6%", "Free (A,AU,E,P,S) 1% (JP)", "35%")


def duty(country, code="8544.42.90.90", rates=CABLE, on=date(2026, 12, 22), **kw):
    return calculate(code, country, rates, HTS, COUNTRIES, SCHEDULE, on, **kw)


def test_origin_picks_the_right_column():
    expected = {
        "China": "40.1", "Hong Kong": "2.6", "Taiwan": "2.6", "Taiwan, Province of China": "2.6", "Cuba": "35",
        "Australia": "0", "Canada": "0", "Costa Rica": "0", "Jamaica": "0", "Japan": "1", "Vietnam": "15.1", "France": "10",
        "nowhere": "2.6",
    }
    assert {c: duty(c)["percent"] for c in expected} == {c: D(p) for c, p in expected.items()}
    assert duty("Australia", claim_preference=False)["percent"] == D("2.6")
    russia = duty("Russia", code="7601.10.30", rates=("2.6%", "", "18.5%"))
    assert (russia["base"], russia["extras"], russia["percent"]) == ("35%", [], None)


def test_section_301_lists():
    masks = lambda code, **kw: duty("China", code=code, rates=("7%", "", "40%"), **kw)["percent"]
    assert masks("6307.90.98.91") == 27  # 7 + 12.5 + 7.5
    assert masks("6307.90.98.70") == D("19.5")  # carved out of 9903.88.15, 9903.91.07 not started
    assert masks("6307.90.98.70", on=date(2027, 1, 1)) == D("69.5")
    assert duty("China", code="9401.71.00", rates=("Free", "", "40%"))["percent"] == D("37.5")
    assert any("9903.88.69" in w for w in duty("China")["warnings"])


def test_country_duty_exemptions():
    assert duty("Vietnam", code="0901.11.00", rates=("Free", "", "Free"))["percent"] == 0
    r = duty("Vietnam", code="3926.90.99", rates=("5.3%", "", "80%"))
    assert r["percent"] == D("17.8") and any("9903.05.89" in w for w in r["warnings"])
    assert duty("Canada", claim_preference=False)["percent"] == D("12.6")
    shirt = dict(code="6109.10.00", rates=("16.5%", "Free (P)", "90%"))
    assert duty("Guatemala", **shirt)["percent"] == 0
    assert duty("Guatemala", claim_preference=False, **shirt)["percent"] == D("26.5")
    assert duty("Guatemala")["percent"] == 10  # not on the list of 9903.06.06, so the country duty stays


def test_section_232_on_metals_is_in_the_total():
    metal = dict(code="7601.10.30", rates=("2.6%", "", "18.5%"), customs_value=D(1000))
    r = duty("Vietnam", **metal)  # no country duty on these goods
    assert r["duty_amount"] == D("526.00") and r["in_total"]
    assert [(o["needs"], o["duty_amount"]) for o in r["section_232"]] == [
        ("US metal", D("126.00")), ("No metal", D("151.00"))]  # those without metal do pay the country duty
    russia = duty("Russia", **metal)  # its 200% names no product codes, so nothing is guessed
    assert russia["percent"] is None and russia["duty_amount"] is None and "Section 232" in russia["label"]


def test_section_232_that_depends_on_the_goods():
    totals = lambda country: {o["code"][-2:]: o["percent"] for o in duty(country)["section_232"]}
    assert duty("Vietnam")["percent"] == D("15.1") and not duty("Vietnam")["in_total"]
    assert totals("Vietnam") == {"09": D("27.6"), "06": D("12.6")}  # little metal changes nothing, so it is not shown
    assert totals("Japan") == {"22": 15, "06": 11}  # its own rate takes the place of the 25%
    assert totals("China")["09"] == D("52.6")  # section 301 stays on top
    assert totals("Cuba") == {"09": 60, "06": 45}


def test_a_heading_nobody_decided_sets_no_total():
    undecided = {**SCHEDULE, "headings_232": [s232("02", ["add", "50"], ["7601"], needs=None)]}
    r = calculate("7601.10.30", "Vietnam", ("2.6%", "", "18.5%"), HTS, COUNTRIES, undecided, date(2026, 12, 22), customs_value=D(1000))
    assert r["duty_amount"] is None and not r["in_total"]


def test_amounts():
    assert duty("China", customs_value=D(1000))["duty_amount"] == D("401.00")
    assert duty("France", customs_value=D(1000))["duty_amount"] == D("100.00")
    shoes = dict(code="6402.19.50", rates=("62¢/pr. + 13.7%", "", "$1.58/pr. + 66%"))
    r = duty("Kenya", **shoes)
    assert (r["percent"], r["duty_amount"], r["missing_inputs"]) == (None, None, ["customs_value", "pr."])
    assert duty("Kenya", customs_value=D(500), quantities={"pr.": D(100)}, **shoes)["duty_amount"] == D("130.50")
    assert duty("France", customs_value=D(5000), quantities={"pr.": D(1)}, **shoes)["duty_amount"] == D("685.62")


def test_parsing():
    assert parse_rate("Free") == []
    assert parse_rate("$1.034/kg +17%") == [(D("1.034"), "kg"), (D(17), "%")]
    assert parse_rate("14.5¢/m<sup>2</sup>") == [(D("0.145"), "m2")]
    assert parse_rate("22 1/2%") == [(D("22.5"), "%")]
    for text in ("", "4.8% on the case", "1.46¢/kg less 0.02¢/kg for each degree under 100 degrees", "See 9822.05.20"):
        assert parse_rate(text) is None, text
    assert special_rates("Free (A*, AU)2.8% (JP)") == {"A*": "Free", "AU": "Free", "JP": "2.8%"}
    assert resolve_country("Korea", {}) is None


def test_partial_and_ended_rules():
    crane = dict(code="8426.19.00", rates=("Free", "", "35%"))
    schedule = {**SCHEDULE, "duties": {"CN": [rule("9903.91.14", "100", products=["84261900"], review=True)]}}
    r = calculate("8426.19.00", "China", crane["rates"], HTS, COUNTRIES, schedule, date(2027, 1, 15))
    assert r["percent"] == 0 and any("9903.91.14 adds 100%" in w for w in r["warnings"])
    assert not any("9903.88.69" in w for w in duty("China", on=date(2027, 1, 10))["warnings"])  # the exclusion is over


def test_origin_rules_come_from_the_general_notes():
    def note(source, path, text, origins=()):
        return {"source": source, "path": path, "text": text, "origins": list(origins)}

    notes = [
        note("GN 3", "(b)", "Column 2 shall apply to the following countries:"),
        note("GN 3", "(b)", "Cuba | North Korea\nRussia"),
        note("GN 3", "(c)(i)", "Programs are as follows: Generalized System of Preferences........A, A* or A+ United States-Chile Free Trade "
             "Agreement.........CL Agreement on Trade in Civil Aircraft......C Dominican Republic-Central America-United States Free Trade "
             "Agreement Implementation Act..........P or P+ United States-Mexico-Canada Agreement......S or S+"),
        note("GN 4", "", "Products of Countries Designated for the Generalized System of Preferences (GSP)"),
        note("GN 4", "(a)", "The following countries are designated: Independent Countries"),
        note("GN 4", "(a)", "Fiji | Congo\nCôte d'Ivoire | (Kinshasa)"),
        note("GN 4", "", "1/ Congress has not renewed the effectiveness of the GSP program. Non-Independent Countries"),
        note("GN 4", "", "Christmas Island | Associations of Countries\n(Australia) | Atlantis"),
        note("GN 4", "(c)", 'The symbol "A" indicates that a country listed in subdivision (a) of this note is eligible.'),
        note("GN 4", "(d)", "in effect through the close of December 31, 2020."),
        note("GN 11", "", "United States-Mexico-Canada Agreement.", ["CA", "MX"]),
        note("GN 11", "(a)", 'followed by the symbol "S" or "S+"'),
        note("GN 29", "", "Dominican Republic-Central America", ["DO"]),
        note("GN 29", "(a)", "followed by the symbol “P” or “P+”"),
        note("GN 29", "(a)(iii)", "“parties to the Agreement” refer to the following countries: Costa Rica", ["CR", "DO"]),
    ]
    p, s = {"P", "P+"}, {"S", "S+"}
    assert origin_rules(notes, {**COUNTRIES, "congo (kinshasa)": "CD"}) == {
        "column2": {"CU", "KP", "RU"}, "agreements": {"CL": {"CL"}, "CR": p, "DO": p, "CA": s, "MX": s}, "lapsed": {"A", "A*", "A+"},
        "programs": {c: {"A"} for c in ("FJ", "CD", "CI", "CX")}, "until": {"A": date(2020, 12, 31)}, "unread": []}
    assert listed_countries("Kenya | Netherlands\nAtlantis | Antilles 1/", COUNTRIES) == ({"KE"}, "atlantis")
    for broken in (notes[2:], notes[:2] + notes[3:]):
        with pytest.raises(ValueError):
            origin_rules(broken, COUNTRIES)


def test_a_program_stops_on_its_last_day():
    rates = ("10%", "Free (D)", "35%")
    assert duty("Kenya", rates=rates, on=date(2026, 12, 31))["program"] == "D"
    r = duty("Kenya", rates=rates, on=date(2027, 1, 1))
    assert r["program"] == "MFN" and any("ended on 2026-12-31" in w for w in r["warnings"])

