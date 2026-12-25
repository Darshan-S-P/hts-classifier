"""Score the running service against tests/data/classification_items.csv.

    APP_PASSWORD=... python tests/evaluate_classification.py [http://localhost:8000] [output.json]

Counts a digit level only when the checked code goes that deep. "offered" = asked the user and the
right code was among the options.
"""
import base64
import csv
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
login = "Basic " + base64.b64encode(f"x:{os.environ['APP_PASSWORD']}".encode()).decode()
out = Path(sys.argv[2]) if len(sys.argv) > 2 else None
rows, totals = [], {n: [0, 0] for n in (4, 6, 8, 10)}
answered = offered = suggested = 0

for item in csv.DictReader(open(Path(__file__).parent / "data/classification_items.csv", encoding="utf-8")):
    want = item["checked_code"].replace(".", "")
    request = urllib.request.Request(
        f"{base}/api/hts/classify_and_suggest",
        json.dumps({"message": item["description"]}).encode(),
        {"Content-Type": "application/json", "Authorization": login},
    )
    start = time.time()
    try:
        reply = json.load(urllib.request.urlopen(request, timeout=600))
    except Exception as e:
        reply = {"source": f"ERROR {e}"}
    got = (reply.get("final_code") or "").replace(".", "")
    options = [o.get("code", "") for o in reply.get("options") or []]
    answered += bool(got)
    hit = not got and any(o and (want.startswith(o) or o.startswith(want)) for o in (str(o).replace(".", "") for o in options))
    offered += hit
    best = (reply.get("suggested_code") or "").replace(".", "")
    suggested += bool(best) and best.startswith(want)
    for n, t in totals.items():
        if len(want) >= n:
            t[1] += 1
            t[0] += got[:n] == want[:n]
    depth = max((n for n in totals if got and got[:n] == want[:n]), default=0)
    result = f"right to {depth} digits" if got else "offered" if hit else "asked"
    rows.append({**item, "got": reply.get("final_code"), "options": options, "result": result, "error": reply.get("source"),
                 "seconds": round(time.time() - start, 1)})
    print(f"{item['description'][:46]:46} want {item['checked_code']:14} got {reply.get('final_code') or '-':14} "
          f"{result} {reply.get('suggested_code') or ''} ({len(options)} options, {reply.get('source') or 'ok'}, {rows[-1]['seconds']}s)", flush=True)
    if out:
        out.write_text(json.dumps(rows, indent=1), encoding="utf-8")

print(f"answered {answered}/{len(rows)}, asked with the right code offered {offered}, of those suggested first {suggested}")
print("  ".join(f"{n} digits: {a}/{b}" for n, (a, b) in totals.items()))
