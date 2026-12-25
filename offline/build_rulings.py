"""Builds rulings/rulings.npz: what US Customs decided for real products, read from the official ruling letters.

    python offline/build_rulings.py cross_rulings.json     (about 10 minutes, needs data/schedule.json)

Input: a list of {ruling_id, date, original_ruling_text}, for example the copy of rulings.cbp.gov at
huggingface.co/datasets/orlandowhite/hts-cross-rulings. Only the letters are used, not the texts added by others.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CODE = re.compile(r"(?<![\d.])\d{4}\.\d\d(?:[. ]?\d\d(?:[. ]?\d\d)?)?(?!\d)")
SUBJECT = re.compile(r"\bRE ?[:;] ?([^:]{8,700}?)(?=,? (?:Dear|DEAR|Gentlemen|To Whom|TO:?)\b)")
DECIDES = re.compile(r"applicable (?:tariff )?(?:sub)?heading|(?:is|are|be) (?:properly )?classifi(?:ed|able)|falls? within|provided for (?:in|under)", re.I)
DECISION = re.compile(r"The applicable (?:sub)?heading|The applicable tariff|ISSUE ?:|HOLDING ?:|LAW AND ANALYSIS")
# sentences about the letter and its samples, not about the product
OFFICE = re.compile(r"[^.]*\b(?:samples?|ruling|letter|submitted|retained|returned|request|requested)\b[^.]*\b(?:returned|retained|requested|submitted|provided|included|enclosed|request|letter|office)\b[^.]*\. ?")


def digits(code: str) -> str:
    return re.sub(r"\D", "", code)


def read(letter: str):
    """(subject, product, codes decided) or None."""
    letter = re.sub(r"\s+", " ", letter)
    if not (m := SUBJECT.search(letter)):
        return None
    subject = re.sub(r"^(?:The )?(?:tariff )?(?:classification|status)(?: and [^.]*?)? of ", "", m[1], flags=re.I)
    subject = re.sub(r"(?<=[a-z]),? from [A-Z][^.;]{0,150}$", "", subject).strip(" .;")
    body = letter[m.end():]
    holding = re.search(r"\bHOLDING ?:", body)
    says = body[holding.end():] if holding else body
    codes = [digits(c[0]) for c in CODE.finditer(says) if DECIDES.search(says[max(0, c.start() - 350):c.start()])]
    asked = re.search(r"(?:classification|binding|tariff|requested|request)[^.]{0,200}\. ", body)
    product = DECISION.split(body[asked.end():] if asked else body)[0][:700].strip()
    return subject, product, list(dict.fromkeys(codes))


def origin(letter: str) -> str:
    """The country the subject line names: "a laptop computer from Taiwan"."""
    m = SUBJECT.search(re.sub(r"\s+", " ", letter))
    named = m and re.search(r"(?<=[a-z]),? from ((?:the )?[A-Z][^.;,]{2,40})$", m[1].strip(" .;"))
    return named[1] if named else ""


def replaced(letter: str) -> list:
    """Numbers of the rulings that this one revokes, modifies or reconsiders."""
    m = SUBJECT.search(re.sub(r"\s+", " ", letter))
    if not m or not re.search("revo|modif|reconsider", m[1], re.I):
        return []
    return [x.upper() for x in re.findall(r"\b[A-Z]?\d{5,6}\b", m[1])]


def main(source: str) -> None:
    from api.services.embedding_service import embed

    codes_now = {digits(e["htsno"]) for e in json.loads((ROOT / "data/schedule.json").read_text(encoding="utf-8"))["entries"]}
    subheadings = {c[:6] for c in codes_now if c < "98"}
    letters = json.loads(Path(source).read_text(encoding="utf-8"))
    gone = {n for r in letters for n in replaced(str(r["original_ruling_text"]))}
    kept, texts = [], []
    for r in letters:
        found = read(str(r["original_ruling_text"]))
        if not found or r["ruling_id"].split()[-1].upper() in gone:
            continue
        subject, product, codes = found
        codes = [c for c in codes if c[:6] in subheadings]
        if len({c[:4] for c in codes}) == 1:  # one product, and its subheading still exists
            about = OFFICE.sub("", product)[:300].strip()
            kept.append([r["ruling_id"], str(r["date"])[-4:], codes[0], subject[:160], about, origin(str(r["original_ruling_text"]))])
            texts.append(f"{subject[:200]}. {about}".strip())
    order = sorted(range(len(kept)), key=lambda i: len(texts[i]))  # a batch is as slow as its longest text
    vectors = np.zeros((len(kept), 384), np.float32)
    for i in range(0, len(order), 32):
        vectors[order[i:i + 32]] = embed([texts[j] for j in order[i:i + 32]])
    save(kept, vectors)


def save(kept: list, vectors: np.ndarray) -> None:
    rows = np.frombuffer(json.dumps(kept, ensure_ascii=False).encode(), np.uint8)
    (ROOT / "rulings").mkdir(exist_ok=True)
    np.savez_compressed(ROOT / "rulings/rulings.npz", rows=rows, vectors=np.round(vectors * 256).clip(-127, 127).astype(np.int8))
    print(len(kept), "rulings,", len({k[2][:4] for k in kept}), "headings")


if __name__ == "__main__":
    main(sys.argv[1])
