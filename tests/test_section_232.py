from update_schedule import free_of_country_duty, note_headings, rate_232

NOTE = (
    "(a) These headings are mutually exclusive. (b) Headings 9903.82.02–9903.82.26 apply to the articles in the following lists. "
    "(i) Articles of steel: 7206 7304.11.00 (ii) Derivative steel articles: 7318.15.20 8431.20.00; 8479.90.8510 (iii) Machines: 8427.10.40 "
    "(c) Headings 9903.82.10 and 9903.82.11 apply to articles provided for in subdivision (b)(iii) of this note that do not meet the requirements "
    "of subdivision (e) of this note. (d) Heading 9903.82.33 sets forth the treatment of parts certified for use. Heading 9903.82.33 does not apply "
    "to the following: articles in subdivision (b)(i) of this note. (e) At least 85 percent of the steel."
)
DUTY = "The duty provided in the applicable subheading"


def test_headings_get_their_goods_and_origins():
    entries = {f"9903.82.{n}": {"description": d, "general": g, "other": "No change"} for n, d, g in (
        ("02", "Articles as provided for in subdivisions (b)(i)–(ii) of U.S. note 16", DUTY + " + 50%"),
        ("04", "Articles the product of the United Kingdom, as provided for in subdivisions (b)(i), (iii) and (e)", DUTY + " + 25%"),
        ("10", "Derivative articles as provided for in subdivision (c)", "15%"),
        ("22", "Articles the product of Japan, the Republic of Korea, or a member nation of the European Union, as provided for in subdivision (b)(iii)", "15%"),
        ("33", "Parts as provided for in subdivision (d)", DUTY + " + 25%"))}
    lists, headings = note_headings(list(entries), NOTE, entries, ["DE", "FR"])
    assert lists == {"(b)(i)": ["7206", "73041100"], "(b)(ii)": ["73181520", "84312000", "8479908510"], "(b)(iii)": ["84271040"]}
    assert [(h["code"][-2:], h["goods"], h["origins"]) for h in headings] == [
        ("02", ["(b)(i)", "(b)(ii)"], None), ("04", ["(b)(i)", "(b)(iii)"], ["GB"]), ("10", ["(b)(iii)"], None),
        ("22", ["(b)(iii)"], ["JP", "KR", "DE", "FR"]), ("33", [], None)]  # any product can be such a part


def test_rates():
    assert [rate_232(t) for t in (DUTY + " + 50%", "15%", "No change.", DUTY)] == [["add", "50"], ["at_least", "15"], ["add", "0"], ["add", "0"]]
    assert rate_232(DUTY + " + $21/kg")[0] is None


def test_only_the_named_headings_are_free_of_the_country_duty():
    text = ("(f) As provided in heading 9903.05.90, the additional duties imposed by headings 9903.05.20–9903.05.84 shall not apply to: (1) articles of aluminum "
            "in headings 9903.82.02 and 9903.82.04–9903.82.26; (2) vehicles in 9903.94.01, 9903.94.02 (as applied to the U.S. content of vehicles). (g) As provided")
    assert free_of_country_duty(text) == [{"from": "9903.05.20", "to": "9903.05.84", "headings": [
        ["9903.82.02", "9903.82.02"], ["9903.82.04", "9903.82.26"], ["9903.94.01", "9903.94.01"]]}]
