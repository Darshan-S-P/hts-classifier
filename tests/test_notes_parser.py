import re

from api.services.notes_parser import code_table, codes_in, join_cells, parse_pages, strip_headers, tag

HEADER = (30, [(137, "Harmonized Tariff Schedule of the United States Revision 24 (2026)")])


def parse(*pages, source="GN"):
    return [tag(p, lambda text: re.findall("Thailand|Brazil", text)) for p in
            parse_pages(strip_headers([[HEADER, *rows] for rows in pages]), source)]


def test_headers_go_and_numbering_follows_the_left_edge():
    pieces = parse(
        [(51, [(548, "GN p.27")]), (72, [(515, "USMCA")]), (90, [(218, "GENERAL NOTES")]),
         (101, [(47, "11."), (65, "United States-Mexico-Canada Agreement.")]),
         (120, [(65, "(h)"), (83, "First")]), (130, [(65, "(i)"), (83, "Letter i")]), (140, [(83, "(i)"), (101, "Roman i")])],
        # a rule "12." inside the note must not be read as General Note 12
        [(51, [(47, "GN p.28")]), (72, [(47, "USMCA")]), (101, [(101, "goes on")]),
         (120, [(47, "12."), (65, "A change to heading 2714 from any other heading, except from headings 2701 through 2709.")])],
    )
    assert [(p["source"], p["path"], p["text"].split(",")[0]) for p in pieces] == [
        ("GN 11", "", "United States-Mexico-Canada Agreement."), ("GN 11", "(h)", "First"), ("GN 11", "(i)", "Letter i"),
        ("GN 11", "(i)(i)", "Roman i goes on"), ("GN 11", "12", "A change to heading 2714 from any other heading")]
    assert pieces[-1]["tags"] == ["exception", "origin_rule"]
    assert pieces[-1]["hts_codes"] == ["2714", "2701-2709"]


def test_list_item_inherits_does_not_cover():
    pieces = parse(
        [(87, [(267, "CHAPTER 85")]), (149, [(523, "85-1")]), (159, [(47, "Notes")]),
         (180, [(47, "1."), (65, "This chapter does not cover:")]), (201, [(63, "(a)"), (81, "Articles of glass of heading 7011;")]),
         (220, [(47, "Additional U.S. Notes")]), (230, [(47, "1."), (65, 'The term "lamp" means a lamp other than of chapter 94.')])],
        [(90, [(47, "2."), (65, "More.")])], source="Chapter 85")
    item, us_note = pieces[1], pieces[2]
    assert (item["path"], item["tags"], item["hts_codes"]) == ("1(a)", ["exclusion"], ["7011"])
    assert us_note["context"] == "Additional U.S. Notes"
    assert us_note["tags"] == ["exception", "definition"]


def test_country_table_reads_down_each_column():
    rows = [[(80, "1701.12.05"), (134, "Bosnia;"), (245, "2005.10.00"), (299, "Thailand")],
            [(139, "Brazil"), (245, "2005.20.00"), (299, "Thailand")],
            [(80, "1701.12.10"), (134, "Brazil"), (245, "2005.59.00"), (299, "Thailand")],
            [(80, "1701.13.05"), (134, "Brazil")]]
    assert code_table(rows) == {"1701.12.05": ["Bosnia", "Brazil"], "1701.12.10": ["Brazil"], "1701.13.05": ["Brazil"],
                                "2005.10.00": ["Thailand"], "2005.20.00": ["Thailand"], "2005.59.00": ["Thailand"]}


def test_codes_ignore_sections_of_a_law():
    assert codes_in("section 319 of the Act, chapter 39 or 40, headings 8501 to 8504") == [
        "chapter 39", "chapter 40", "8501-8504"]


def exclusion(text, source="Chapter 85"):
    p = tag({"source": source, "path": "", "context": "Notes", "kind": "text", "page": 1, "lead": "", "text": text, "rows": []}, lambda t: [])
    return p["tags"], p["removes"], p["goes_to"]


def test_exclusion_says_what_is_removed_and_where_it_goes():
    assert exclusion("Heading 8419 does not, however, cover: Incubators (heading 8436)") == (["exclusion"], ["8419"], ["8436"])
    assert exclusion("Headings 8501 to 8504 do not apply to goods of heading 8511. Rectifiers stay in heading 8504.")[1:] == (["8501-8504"], ["8511"])
    assert exclusion("This chapter does not cover: Articles of heading 7011")[1:] == (["chapter 85"], ["7011"])
    assert exclusion("Goods of heading 9404 are not to be classified in heading 9401 or 9403 as parts") == (["exclusion"], ["9401", "9403"], [])


def test_exclusion_removes_nothing_when_unsure():
    assert exclusion("Goods which are not to be classified in any other heading: Correctors (other than of heading 9612)")[1:] == ([], [])
    assert exclusion("The aggregate quantity of cotton under subheading 5201.00.34; goods of Mexico shall not be permitted")[1:] == ([], [])
    assert exclusion("Weight of fabric excluding selvage") == (["exception"], [], [])


def test_title_at_top_of_page_and_paragraph_after_a_list():
    pieces = parse([(100, [(47, "Notes")]), (120, [(47, "1."), (65, "Goods:")]), (130, [(63, "(a)"), (81, "of glass;")]),
                    (140, [(65, "Heading 7011 comes first.")])],
                   [(65, [(47, "Statistical Notes")]), (90, [(47, "1."), (65, "Count pairs.")])], source="Chapter 85")
    assert [(p["context"], p["path"], p["text"]) for p in pieces] == [
        ("Notes", "1", "Goods:"), ("Notes", "1(a)", "of glass;"), ("Notes", "1", "Heading 7011 comes first."),
        ("Statistical Notes", "1", "Count pairs.")]


def test_superscript_stays_in_its_line():
    assert join_cells([(65, 90, "40 g/m"), (90.2, 93, "2"), (95, 140, "or more"), (300, 340, "Brazil")]) == [
        (65, "40 g/m2 or more"), (300, "Brazil")]


def test_statistical_numbers_and_mixed_lists():
    assert codes_in("chapters 54 and 55, heading 5601 or subheading 6203.43.1110; 746 watts") == [
        "chapter 54", "chapter 55", "5601", "6203.43.11.10"]
