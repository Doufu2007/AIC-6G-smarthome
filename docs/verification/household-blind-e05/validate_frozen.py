"""Check a new household annotation CSV offline before E05 evaluation."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys
import unicodedata


HERE = Path(__file__).resolve().parent
V11 = HERE.parents[2] / 'src' / 'SenseHome-6G' / 'v11'
sys.path.insert(0, str(V11))

from evaluate_household import read_annotations, read_cases  # noqa: E402


def normalized(text):
    return re.sub(r'[\s。.!?！？,，;；]+', '', unicodedata.normalize('NFKC', text)).casefold()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('annotations', type=Path)
    args = parser.parse_args()
    try:
        cases, digest = read_annotations(args.annotations)
        prior, _ = read_annotations(HERE.parent / 'household-blind-120-baseline'
                                    / 'final' / 'household_annotations_blind_120.csv')
        for path in (V11 / 'examples').glob('household_*.jsonl'):
            source, _ = read_cases(path)
            prior.extend(source)
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))

    seen = {normalized(case['text']) for case in prior}
    duplicates = []
    for case in cases:
        text = normalized(case['text'])
        if text in seen:
            duplicates.append(case['id'])
        seen.add(text)
    if duplicates:
        parser.error('原话与旧语料或本表其他记录重复的 ID ' + ', '.join(duplicates))

    print(json.dumps(dict(cases=len(cases), sha256=digest,
                          by_category=Counter(case['category'] for case in cases),
                          by_expected_status=Counter(case['status'] for case in cases)),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
