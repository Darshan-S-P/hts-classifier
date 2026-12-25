from api.services.embedding_service import embed_query
from api.services.rulings import headings, shipments
from offline.build_rulings import origin, read, replaced

LETTER = """CLA-2-84:OT:RR:NC:1:102 Ms. A. Smith RE: The tariff classification of a laptop computer from Taiwan Dear Ms. Smith:
In your letter dated May 1, 2024, you requested a tariff classification ruling. The Model 5 is a portable computer. Heading 8543.70 was proposed.
The applicable subheading for the laptop will be 8471.30.0100, HTSUS, which provides for portable machines. The rate of duty will be free."""


def test_a_letter_gives_the_product_and_the_code_customs_decided():
    subject, product, codes = read(LETTER)
    assert subject == "a laptop computer" and "portable computer" in product and codes == ["8471300100"]
    assert replaced("x RE: Revocation of NY N123456; caps Dear Sir") == ["N123456"] and replaced(LETTER) == []


def test_everyday_words_find_the_heading():
    # the search in the schedule alone puts neither among its first 12
    for item, heading in (("Laptops for office use", "8471"), ("Cotton baseball cap with embroidered logo", "6505")):
        found = headings(embed_query(item), {"8472": 0.6, "9403": 0.59})
        assert heading in [h for h, _ in found[:12]], found[:12]
    assert dict(found)["6505"]["id"]


def test_shipments_are_plain_products_with_a_country():
    assert origin(LETTER) == "Taiwan" and origin("RE: The classification of a cap Dear Sir") == ""
    found = shipments()
    assert len(found) > 1000 and all(r["origin"] and " from " not in r["subject"] and not any(c.isdigit() for c in r["subject"]) for r in found)
