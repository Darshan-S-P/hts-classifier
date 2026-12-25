"""Builds api/routers/map.json, the dotted world map of the opening screen.

    python offline/build_map.py countries-110m.json

Input: countries-110m.json of the npm package world-atlas (Natural Earth, public domain).
"""
import json
import sys
from pathlib import Path

import pycountry

COLUMNS, ROWS, TOP, BOTTOM = 96, 42, 80, -56
WASHINGTON = (-77, 38.9)


def place(lon: float, lat: float) -> list:
    return [round((lon + 180) / 360 * COLUMNS, 1), round((TOP - lat) / (TOP - BOTTOM) * ROWS, 1)]


def inside(lon: float, lat: float, rings: list) -> bool:
    odd = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                odd = not odd
    return odd


def center(rings: list) -> list:
    """Of the largest part, so that France is not drawn in the Atlantic."""
    best = (0, 0, 0)
    for ring in rings:
        parts = [(x1 * y2 - x2 * y1, x1 + x2, y1 + y2) for (x1, y1), (x2, y2) in zip(ring, ring[1:])]
        if abs(area := sum(p[0] for p in parts)) > abs(best[0]):
            best = (area, sum(a * x for a, x, _ in parts) / (3 * area), sum(a * y for a, _, y in parts) / (3 * area))
    return place(*best[1:])


def main(source: str) -> None:
    topology = json.loads(Path(source).read_text(encoding="utf-8"))
    (sx, sy), (tx, ty) = topology["transform"]["scale"], topology["transform"]["translate"]
    arcs = []
    for arc in topology["arcs"]:
        x = y = 0
        arcs.append([((x := x + dx) * sx + tx, (y := y + dy) * sy + ty) for dx, dy in arc])
    countries = []
    for g in topology["objects"]["countries"]["geometries"]:
        polygons = g["arcs"] if g["type"] == "MultiPolygon" else [g["arcs"]]
        rings = [[p for i in ring for p in (arcs[i] if i >= 0 else arcs[~i][::-1])] for polygon in polygons for ring in polygon]
        known = pycountry.countries.get(numeric=g.get("id") or "")
        countries.append((known.alpha_2 if known else "", rings))
    dots = {True: [], False: []}
    for row in range(ROWS):
        for column in range(COLUMNS):
            lon, lat = (column + .5) / COLUMNS * 360 - 180, TOP - (row + .5) / ROWS * (TOP - BOTTOM)
            here = next((code for code, rings in countries if inside(lon, lat, rings)), None)
            if here is not None:
                dots[here == "US"].append([column, row])
    out = {"columns": COLUMNS, "rows": ROWS, "land": dots[False], "us": dots[True], "to": place(*WASHINGTON),
           "centers": {code: center(rings) for code, rings in countries if code}}
    (Path(__file__).resolve().parents[1] / "api/routers/map.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(len(dots[False]), "dots of land,", len(dots[True]), "of the United States,", len(out["centers"]), "countries")


if __name__ == "__main__":
    main(sys.argv[1])
