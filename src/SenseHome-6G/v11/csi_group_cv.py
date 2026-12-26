"""Cross-recording stress test. Consumes only the 15 pinned public recordings."""
import argparse
from collections import Counter
import hashlib
from itertools import permutations
import json
from pathlib import Path
from random import Random
from statistics import mean

from csi_public import SOURCE, recording, select
from csi_calibration import fit_threshold, score_motion

GROUPS = (1, 2, 3, 4, 5)
POLICIES = ('frozen', 'random', 'adaptive')
BUDGET = 12
REFERENCE = Path(__file__).resolve().parents[3] / 'docs/verification/esp32_public_replay.json'


def load_sessions(directory):
    reference = json.loads(REFERENCE.read_text(encoding='utf8'))
    if reference['source'] != SOURCE:
        raise ValueError('Source revision changed')
    scores, hashes = {}, {}
    for group in GROUPS:
        scores[group] = []
        for label in ('empty', 'standing', 'moving'):
            name = f'{label}_{group:02d}'
            path = directory / (name + '.csv')
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in hashes.values() or reference['sessions'][name]['sha256'] != digest:
                raise ValueError(f'Duplicate or unverified recording {name}')
            hashes[name] = digest
            rows, summary = recording(path)
            if summary['sha256'] != digest:
                raise ValueError('Recording changed during scoring')
            scores[group].extend((shape, label == 'moving') for _, shape in rows)
    return scores, hashes


def fit_training(training, order, seed, budget=BUDGET):
    """The held-out group must be absent. Selection gets features, never labels."""
    if len(order) != 4 or len(set(order)) != 4 or set(training) != set(order):
        raise ValueError('Use exactly four distinct training groups')
    initial = [row for row in training[order[0]] if row[0] is not None]
    start = fit_threshold(initial)
    thresholds = {'frozen': start}
    for policy in POLICIES[1:]:
        rng = Random(seed)
        threshold = start
        labeled = initial.copy()
        for batch in order[1:]:
            pool = training[batch]
            chosen = select([x for x, _ in pool], threshold, budget, rng, policy == 'adaptive')
            if len(chosen) != budget or len(set(chosen)) != budget:
                raise ValueError('Inconsistent annotation budget')
            labeled.extend(pool[i] for i in chosen)
            threshold = fit_threshold(labeled)
        thresholds[policy] = threshold
    return thresholds


def aggregate(rows):
    return {k: mean(r[k] for r in rows) for k in rows[0]}


def evaluate_fold(groups, test, seeds=32):
    if set(groups) != set(GROUPS) or test not in groups:
        raise ValueError('Need all five sessions')
    training = {k: groups[k] for k in GROUPS if k != test}
    # Finish every fit before scoring. No picking the best permutation or seed.
    fitted = [(order, fit_training(training, order, seed))
              for order in permutations(training) for seed in range(seeds)]
    held = groups[test]
    metrics = {p: [] for p in POLICIES}
    paired = {p: Counter() for p in POLICIES[:-1]}
    starts = {g: [] for g in training}
    for order, thresholds in fitted:
        scores = {p: score_motion(held, t) for p, t in thresholds.items()}
        for p, value in scores.items():
            metrics[p].append(value)
        starts[order[0]].append({p: scores[p]['balanced_accuracy'] for p in POLICIES})
        for p, counts in paired.items():
            delta = scores['adaptive']['balanced_accuracy'] - scores[p]['balanced_accuracy']
            counts['win' if delta > 1e-12 else 'loss' if delta < -1e-12 else 'tie'] += 1
    return dict(held_out=test, windows=len(held), repeated_runs=len(fitted),
                metrics={p: aggregate(values) for p, values in metrics.items()},
                mean_balanced_accuracy_by_initial_group={str(k): aggregate(v) for k, v in starts.items()},
                adaptive_paired_balanced_accuracy=paired)


def benchmark(directory):
    samples, hashes = load_sessions(directory)
    folds = [evaluate_fold(samples, i) for i in GROUPS]
    comparison = {}
    for baseline in POLICIES[:-1]:
        deltas = [f['metrics']['adaptive']['balanced_accuracy'] -
                  f['metrics'][baseline]['balanced_accuracy'] for f in folds]
        comparison[baseline] = dict(mean_delta=mean(deltas), minimum_delta=min(deltas),
                                    maximum_delta=max(deltas), positive_folds=sum(x > 1e-12 for x in deltas),
                                    negative_folds=sum(x < -1e-12 for x in deltas))
    return dict(schema='sensehome.csi.group_cv.v1', source=SOURCE, sha256=hashes,
                target='moving versus empty or standing, 2 s nonoverlapping windows',
                scope='Repeated cross-validation on previously available recordings. No new household or drift claims.',
                budget_per_pool=BUDGET, frozen_uses_extra_labels=False, seed_range=[0, 31],
                training_orders_per_fold=24, unique_test_windows=sum(f['windows'] for f in folds),
                macro_averages={p: aggregate([f['metrics'][p] for f in folds]) for p in POLICIES},
                adaptive_vs=comparison, folds=folds)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    report = benchmark(args.directory)
    result = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.out:
        with args.out.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(result + '\n')
        print(report['macro_averages'])
        print(report['adaptive_vs'])
    else:
        print(result)
