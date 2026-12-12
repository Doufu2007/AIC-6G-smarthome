# -*- coding: utf-8 -*-
import csv
import json
import re
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
EXAMPLES = BASE.parents[2] / "src" / "SenseHome-6G" / "v11" / "examples"


def norm(value):
    value = unicodedata.normalize("NFKC", value)
    return re.sub(r"[\s。.!?！？,，;；]+", "", value)


ours = {}
with (BASE / "final" / "household_annotations_blind_120.csv").open(
        encoding="utf-8-sig", newline="") as stream:
    for row in csv.DictReader(stream):
        ours[norm(row["text"])] = row["id"]

for name in ("household_holdout_v1.jsonl", "household_development_cases.jsonl"):
    path = EXAMPLES / name
    hits = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        key = norm(obj.get("text", ""))
        if key in ours:
            hits.append((ours[key], obj.get("id"), obj.get("text")))
    print(name, "exact normalized hits:", len(hits))
    for hit in hits:
        print("  ", hit)
