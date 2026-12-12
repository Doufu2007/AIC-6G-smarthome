# -*- coding: utf-8 -*-
"""Format-only validation via the project reader. No evaluation is run."""
import sys
from collections import Counter
from pathlib import Path

V11 = Path(__file__).resolve().parents[4] / "src" / "SenseHome-6G" / "v11"
BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(V11))

from evaluate_household import read_annotations  # noqa: E402

for rel in (
    "final/household_annotations_blind_120.csv",
    "reviews/review_A_on_B.csv",
    "reviews/review_B_on_A.csv",
):
    path = BASE / rel
    cases, digest = read_annotations(path)
    statuses = Counter(case["status"] for case in cases)
    print(rel)
    print("  rows:", len(cases), "sha256:", digest)
    print("  statuses:", dict(sorted(statuses.items())))
print("FORMAT_OK")
