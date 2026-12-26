"""Independent two-class replay of 15 public ESP32 recordings. No device I/O."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean

from csi_calibration import fit_threshold, score_motion
from sensing import amplitude_scores


SOURCE = 'https://github.com/barnil/wifi-csi-activity-recognition/tree/a80a444cbec3736b232206b4d62b17b8288ee73e/dataset'


def recording(path):
    groups = defaultdict(list)
    previous = -1
    bad = valid = 0
    with path.open(encoding='utf-8-sig', newline='') as rows:
        for row in csv.DictReader(rows):
            timestamp = float(row['timestamp'])
            if not math.isfinite(timestamp) or timestamp < 0 or timestamp < previous:
                raise ValueError(f'Invalid clock in {path.name}')
            previous = timestamp
            data = row['csi_data'].split(',')
            if len(data) != 131 or data[0] != 'CSI' or data[2] != '128':
                bad += 1
                continue
            try:
                iq = [int(value) for value in data[7:]]  # discard the first 4 bytes
            except ValueError:
                bad += 1
                continue
            valid += 1
            groups[int(timestamp // 2)].append([math.hypot(x, y) for x, y in zip(iq[::2], iq[1::2])])
    # Drop only the last, incomplete time interval; never join recordings.
    scores = [amplitude_scores(groups[i]) if len(groups[i]) >= 4 else (None, None)
              for i in range(int(previous // 2))]
    if not scores:
        raise ValueError(f'No complete window for {path.name}')
    return scores, {'valid': valid, 'malformed': bad, 'windows': len(scores),
                    'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def select(scores, threshold, budget, rng, adaptive):
    indices = [i for i, value in enumerate(scores) if value is not None]
    if len(indices) < budget:
        raise ValueError('Insufficient observations for equal-budget comparison')
    rng.shuffle(indices)
    if not adaptive:
        return indices[:budget]
    # Reserve a third of the budget for random exploration. Balance both
    # sides of the classifier's boundary before requesting labels.
    chosen = indices[:budget // 3]
    remaining = sorted(indices[len(chosen):], key=lambda i: abs(scores[i] - threshold))
    for sign in (True, False):
        chosen += [i for i in remaining if (scores[i] >= threshold) == sign][:budget // 3]
    return (chosen + [i for i in remaining if i not in chosen])[:budget]


def benchmark(directory):
    sessions, samples, hashes = {}, defaultdict(list), set()
    for number in range(1, 6):
        for label in ('empty', 'standing', 'moving'):
            name = f'{label}_{number:02d}'
            rows, summary = recording(directory / (name + '.csv'))
            if summary['sha256'] in hashes:
                raise ValueError('Duplicate recording')
            hashes.add(summary['sha256'])
            sessions[name] = summary
            samples[number].extend((raw, shape, label == 'moving', name) for raw, shape in rows)
    training = [row for i in range(1, 5) for row in samples[i]]
    final = samples[5]

    def train(rows, feature=1):
        return fit_threshold((row[feature], row[2]) for row in rows if row[feature] is not None)

    def evaluate(rows, feature, threshold):
        return score_motion([(row[feature], row[2]) for row in rows], threshold)

    def compare(rows):
        return {name: dict(evaluate(rows, i, threshold), threshold=threshold)
                for name, i, threshold in (('legacy_5', 0, 5.0), ('fitted_amplitude', 0, train(training, 0)),
                                           ('fitted_shape', 1, train(training)))}

    runs = []
    for seed in range(32):
        results = {}
        for policy in ('frozen', 'random', 'adaptive'):
            rng = random.Random(seed)
            labeled = list(samples[1])
            threshold = train(labeled)
            if policy != 'frozen':
                for i in (2, 3, 4):
                    pool = samples[i]
                    chosen = select([row[1] for row in pool], threshold, 12, rng, policy == 'adaptive')
                    labeled.extend(pool[idx] for idx in chosen)
                    threshold = train(labeled)
            results[policy] = evaluate(final, 1, threshold)['correct']
        runs.append(results)
    return {'mode': 'external_esp32_replay', 'source': SOURCE, 'sessions': sessions,
            'labels': 'moving vs empty+standing', 'window_seconds': 2, 'stride_seconds': 2,
            'train_recordings': [1, 2, 3, 4], 'test_recordings': [5], 'test': compare(final),
            'by_recording': {name: compare([row for row in final if row[3] == name])
                             for name in sessions if name.endswith('_05')},
            'adaptive_threshold': {'initial': 1, 'pools': [2, 3, 4], 'labels_per_pool': 12, 'test': 5,
                                   'seeds': '0..31', 'test_windows_reused': len(final),
                                   'mean_correct': {key: mean(r[key] for r in runs) for key in runs[0]},
                                   'correct_by_seed': runs}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    data = json.dumps(benchmark(args.dataset), ensure_ascii=False, indent=2, allow_nan=False)
    if args.out:
        args.out.write_text(data + '\n', encoding='utf-8')
    else:
        print(data)
