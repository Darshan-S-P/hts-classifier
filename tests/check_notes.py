"""Check the notes parser and data/schedule.json against the current USITC files. No model calls.

    python tests/check_notes.py [folder]

Downloads the PDFs (about 90 MB) into the folder, or a temporary one; files already there are reused, so
use a new folder for a new release. FAIL = broken, exit code 1. REVIEW = a person should look.
"""
import csv
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from api.services import notes_files  # noqa: E402
from update_schedule import current_release  # noqa: E402

# Code that classifies items must not contain HTS codes: they change with every revision.
NO_CODES = ["api/services/classifier.py", "api/services/notes_parser.py", "api/routers/api_hts.py"]


def main(folder: Path) -> bool:
    schedule = json.loads((ROOT / "data/schedule.json").read_text(encoding="utf-8"))
    release = current_release()["description"]
    names = notes_files.note_names(schedule["entries"])
    missing = notes_files.download(folder, names)
    parsed = [notes_files.parse(folder, n, lambda text: [], None) for n in names if n not in missing]
    with open(ROOT / "offline/country_master.csv", encoding="utf-8") as f:
        known = {n.lower() for row in csv.DictReader(f) for n in (row["country"], row["full_country_name"])}
    literal = [f"{f}:{n}: {line.strip()[:90]}" for f in NO_CODES
               for n, line in enumerate((ROOT / f).read_text(encoding="utf-8").splitlines(), 1)
               if re.search(r"\b\d{4}\.\d{2}\b", line.split("#")[0])]
    results = [
        {"result": "PASS" if schedule["release"] == release else "FAIL",
         "text": f"schedule.json is {schedule['release']}, USITC has {release}", "details": []},
        {"result": "FAIL" if missing else "PASS", "text": f"{len(names) - len(missing)} of {len(names)} PDFs downloaded", "details": missing},
        *notes_files.check([p for pieces, _ in parsed for p in pieces], [x for _, lost in parsed for x in lost], schedule["entries"], known),
        {"result": "REVIEW" if literal else "PASS", "text": "no HTS codes written into the classification code", "details": literal},
    ]
    for r in results:
        print(f"{r['result']:6}", r["text"])
        for d in r["details"][:15]:
            print("         ", d)
        if len(r["details"]) > 15:
            print(f"          ... and {len(r['details']) - 15} more")
    return any(r["result"] == "FAIL" for r in results)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        Path(sys.argv[1]).mkdir(parents=True, exist_ok=True)
        sys.exit(main(Path(sys.argv[1])))
    with tempfile.TemporaryDirectory() as tmp:
        sys.exit(main(Path(tmp)))
