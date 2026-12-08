"""Generate CSI trial order and score paired active-query policies."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import random

from evaluate_csi import load_capture
from sensing import ActionStateModel


_CONDITIONS = (
    ('open_full', 'closed', 'open', False),
    ('open_stop', 'closed', 'open', True),
    ('close_full', 'open', 'close', False),
    ('close_stop', 'open', 'close', True),
    ('hold_open', 'open', 'hold', False),
    ('hold_closed', 'closed', 'hold', False),
)


def capture_schedule(*, seed, area):
    rng = random.Random(seed)
    rows = []
    for batch, split in enumerate(('train', 'train', 'train', 'calibration',
                                   'calibration', 'blind', 'blind', 'placement_challenge'), 1):
        conditions = [(item, visibility) for item in _CONDITIONS for visibility in ('visible', 'occluded')]
        rng.shuffle(conditions)
        for order, ((condition, state, action, stop_early), visibility) in enumerate(conditions, 1):
            rows.append({
                'batch': f'round-{batch:02d}', 'trial_id': f'round-{batch:02d}-{order:02d}', 'split': split,
                'area_id': area, 'condition': condition, 'initial_state': state, 'action': action,
                'stop_early': stop_early, 'visibility': visibility, 'order': order,
            })
    return rows


def compare_queries(rows, *, budget, deadline_ms, threshold, seed):
    """Replay the same measured trials; query state is a separate input from truth."""
    if (not rows or type(budget) is not int or not 0 <= budget <= len(rows)
            or type(deadline_ms) not in (int, float) or not math.isfinite(deadline_ms) or deadline_ms <= 0
            or type(threshold) not in (int, float) or not 0 <= threshold <= 1):
        raise ValueError('Invalid paired trial set or query budget')
    ids = set()
    states = {'open', 'closed', 'partial'}
    allowed = states | {'unknown'}
    for row in rows:
        trial_id = row.get('trial_id')
        if not isinstance(trial_id, str) or not trial_id.strip() or trial_id in ids:
            raise ValueError('Trial IDs must be unique')
        ids.add(trial_id)
        confidence, query_ms = row.get('confidence'), row.get('query_ms')
        if (row.get('truth') not in states or row.get('baseline_state') not in allowed
                or row.get('query_state') not in allowed or type(query_ms) not in (int, float)
                or not math.isfinite(query_ms) or query_ms < 0
                or (confidence is not None and (type(confidence) not in (int, float) or not 0 <= confidence <= 1))):
            raise ValueError(f'Invalid measured trial {trial_id}')

    def score(selected):
        results = []
        for index, row in enumerate(rows):
            requested = index in selected
            timed_out = requested and row['query_ms'] > deadline_ms
            estimate = row['query_state'] if requested and not timed_out else row['baseline_state']
            results.append({
                'trial_id': row['trial_id'], 'prediction': estimate, 'queried': requested,
                'query_timed_out': timed_out, 'correct': estimate == row['truth'],
                'elapsed_extra_ms': min(row['query_ms'], deadline_ms) if requested else 0,
            })
        count = len(results)
        return {
            'count': count, 'correct': sum(item['correct'] for item in results),
            'wrong': sum(not item['correct'] and item['prediction'] != 'unknown' for item in results),
            'abstain': sum(item['prediction'] == 'unknown' for item in results),
            'used_queries': len(selected), 'timeout_queries': sum(item['query_timed_out'] for item in results),
            'extra_p95_ms': sorted(item['elapsed_extra_ms'] for item in results)[math.ceil(0.95 * count) - 1],
            'trials': results,
        }

    fixed = set(random.Random(seed).sample(range(len(rows)), budget))
    adaptive = set()
    for index, row in enumerate(rows):
        if len(adaptive) >= budget:
            break
        confidence = row.get('confidence')
        if row['baseline_state'] == 'unknown' or confidence is None or confidence < threshold:
            adaptive.add(index)
    return {'budget': budget, 'deadline_ms': deadline_ms, 'threshold': threshold, 'seed': seed,
            'baseline': score(set()), 'fixed': score(fixed), 'adaptive': score(adaptive)}


def _score_model(model, samples):
    correct = wrong = abstain = 0
    for row, _ in samples:
        estimate = model.predict(row.state, row.action, row.csi_status)['predicted_state']
        correct += estimate == row.next_state
        wrong += estimate not in ('unknown', row.next_state)
        abstain += estimate == 'unknown'
    return {'total': len(samples), 'correct': correct, 'wrong': wrong, 'abstain': abstain}


def compare_drift_rounds(training, rounds, final, *, area, budget, seed):
    """Compare equal-label-budget drift strategies using unique real capture batches."""
    if (not isinstance(area, str) or not area.strip() or type(budget) is not int or budget < 1
            or len(rounds) < 3 or not training or not final):
        raise ValueError('Supply an area, a positive label budget, and at least three drift rounds')
    names = set()
    splits = [training, final]
    for stage in rounds:
        name, pool, holdout = (stage[key] for key in ('name', 'pool', 'holdout'))
        if (not isinstance(name, str) or not name.strip() or name in names
                or len(pool) < budget or not holdout):
            raise ValueError('Every drift round needs unique name, sufficient pool and independent holdout')
        names.add(name)
        splits.extend((pool, holdout))
    trial_ids, capture_hashes, batches = set(), set(), set()
    for samples in splits:
        split_batches = set()
        for row, detail in samples:
            if detail['area_id'] != area:
                raise ValueError('Capture area does not match the drift experiment')
            batch = detail['batch']
            capture = detail['raw_csi_sha256']
            if batch in batches:
                raise ValueError('A capture batch cannot appear in different drift splits')
            if row.sample_id in trial_ids or capture in capture_hashes:
                raise ValueError('Duplicate drift trial ID or raw capture content')
            trial_ids.add(row.sample_id)
            capture_hashes.add(capture)
            split_batches.add(batch)
        batches.update(split_batches)

    rng = random.Random(seed)
    seed_rows = [row for row, _ in training]
    frozen = ActionStateModel('frozen', seed_rows)
    fixed_rows, adaptive_rows = seed_rows.copy(), seed_rows.copy()
    fixed = adaptive = frozen
    adaptive_errors = Counter()
    adaptive_seen = Counter()
    report = []
    for stage in rounds:
        pool, holdout = stage['pool'], stage['holdout']
        order = list(range(len(pool)))
        rng.shuffle(order)
        fixed_indices = order[:budget]
        priorities = {}
        for index in order:
            row, detail = pool[index]
            context = (row.state, row.action, row.csi_status)
            prediction = adaptive.predict(*context)
            group = (*context, detail.get('visibility', 'unknown'))
            risk = (adaptive_errors[group] + 1) / (adaptive_seen[group] + 2)
            uncertainty = 1 - (prediction['confidence'] or 0)
            priorities[index] = (risk + uncertainty, group, prediction['predicted_state'])
        adaptive_indices = sorted(order, key=lambda index: priorities[index][0], reverse=True)[:budget]
        for index in adaptive_indices:
            _, group, estimate = priorities[index]
            adaptive_seen[group] += 1
            adaptive_errors[group] += estimate != pool[index][0].next_state
        fixed_rows.extend(pool[index][0] for index in fixed_indices)
        adaptive_rows.extend(pool[index][0] for index in adaptive_indices)
        fixed = ActionStateModel(stage['name'] + '-fixed', fixed_rows)
        adaptive = ActionStateModel(stage['name'] + '-adaptive', adaptive_rows)
        report.append({
            'name': stage['name'],
            'selected': {name: [pool[index][0].sample_id for index in indices] for name, indices in
                         (('fixed', fixed_indices), ('adaptive', adaptive_indices))},
            'scores': {name: _score_model(model, holdout) for name, model in
                       (('frozen', frozen), ('fixed', fixed), ('adaptive', adaptive))},
        })
    return {
        'mode': 'offline_drift_comparison', 'area_id': area, 'seed': seed,
        'label_budget_per_round': budget, 'rounds': report,
        'final': {name: _score_model(model, final) for name, model in
                  (('frozen', frozen), ('fixed', fixed), ('adaptive', adaptive))},
    }


def _drift_report(plan_path, *, budget, seed, window_seconds):
    plan = json.loads(plan_path.read_text(encoding='utf-8-sig'))

    def captures(paths):
        if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
            raise ValueError('Expected an array of manifest paths')
        return [load_capture(plan_path.parent / path, window_seconds=window_seconds) for path in paths]

    rounds = [{'name': stage['name'], 'pool': captures(stage['pool']), 'holdout': captures(stage['holdout'])}
              for stage in plan['rounds']]
    report = compare_drift_rounds(captures(plan['train']), rounds, captures(plan['final']),
                                 area=plan['area_id'], budget=budget, seed=seed)
    return dict(report, window_seconds=window_seconds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    schedule = commands.add_parser('schedule')
    schedule.add_argument('--area', required=True)
    queries = commands.add_parser('compare-queries')
    queries.add_argument('--trials', type=Path, required=True, help='JSON array of independently measured trials')
    queries.add_argument('--budget', type=int, required=True)
    queries.add_argument('--deadline-ms', type=float, required=True)
    queries.add_argument('--threshold', type=float, required=True)
    drift = commands.add_parser('compare-drift')
    drift.add_argument('--plan', type=Path, required=True, help='JSON plan pointing to complete capture manifests')
    drift.add_argument('--budget', type=int, required=True, help='Label budget for both update policies per round')
    drift.add_argument('--window-seconds', type=float, default=2.0)
    for command in (schedule, queries, drift):
        command.add_argument('--seed', type=int, required=True)
    args = parser.parse_args()
    try:
        if args.command == 'schedule':
            report = {'seed': args.seed, 'mode': 'planned_schedule',
                      'trials': capture_schedule(seed=args.seed, area=args.area)}
        elif args.command == 'compare-queries':
            rows = json.loads(args.trials.read_text(encoding='utf-8-sig'))
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise ValueError('Expected an array of measured trial objects')
            report = compare_queries(rows, budget=args.budget, deadline_ms=args.deadline_ms,
                                     threshold=args.threshold, seed=args.seed)
        else:
            report = _drift_report(args.plan, budget=args.budget, seed=args.seed,
                                   window_seconds=args.window_seconds)
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
