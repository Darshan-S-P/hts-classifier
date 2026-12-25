"""Headings for an item: the closest rulings of US Customs, products in everyday words with the code Customs decided,
together with the search in the schedule. rulings.npz is made by offline/build_rulings.py.

shortcut: held in memory, about 50 MB; the headings of old rulings are kept while their subheading still exists,
rebuild the file after a change of the Harmonized System
"""
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

FILE = Path(__file__).resolve().parents[2] / "rulings" / "rulings.npz"
CLOSEST = 50
SHARPNESS = 20  # how much more a closer match counts, chosen on 600 rulings that were left out


@lru_cache
def _load():
    data = np.load(FILE)
    vectors = data["vectors"].astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return [dict(zip(("id", "year", "code", "subject", "about", "origin"), row)) for row in json.loads(data["rows"].tobytes())], vectors


def count() -> int:
    return len(_load()[0])


@lru_cache
def shipments() -> List[dict]:
    """Rulings of the last years on a plain product from one country, such as "a disc brake pad set" from India."""
    rows, _ = _load()
    last = max(int(r["year"]) for r in rows)
    return [{**r, "subject": s[0].upper() + s[1:]} for r in rows if r["origin"] and last - int(r["year"]) < 10
            and re.fullmatch(r"[A-Za-z][a-z’' -]{5,37}", s := re.sub(r"^(an?|the|certain) | from .*$", "", r["subject"], flags=re.I))]


def headings(vector: List[float], schedule: Dict[str, float]) -> List[Tuple[str, Optional[dict]]]:
    """(heading, its closest ruling) best first. `schedule`: heading -> similarity of its closest line in the schedule."""
    rows, vectors = _load()
    near = vectors @ np.array(vector, np.float32)
    best = np.argsort(-near)[:CLOSEST]
    votes, ruling = defaultdict(float), {}
    for i in best:
        heading = rows[i]["code"][:4]
        votes[heading] += float(np.exp(SHARPNESS * near[i]))
        ruling.setdefault(heading, rows[i])
    lines = {h: float(np.exp(SHARPNESS * s)) for h, s in schedule.items()}
    share = defaultdict(float)
    for source in (votes, lines):
        for h, v in source.items():
            share[h] += v / sum(source.values())
    return [(h, ruling.get(h)) for h in sorted(share, key=share.get, reverse=True)]
