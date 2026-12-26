"""Generate CSI trial order and evaluate captured trials and sensing policies."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
import re
import sqlite3
from tempfile import TemporaryDirectory

from evaluate_csi import evaluate_loaded_captures, load_capture
from rsi import ModelRegistry, validate_capture_splits
from sensing import ActionStateModel


_CONDITIONS = (
    ('open_full', 'closed', 'open', False),
    ('open_stop', 'closed', 'open', True),
    ('close_full', 'open', 'close', False),
    ('close_stop', 'open', 'close', True),
    ('hold_open', 'open', 'hold', False),
    ('hold_closed', 'closed', 'hold', False),
)


def capture_schedule(*, seed, area, prefix=''):
    if not isinstance(prefix, str) or (prefix and not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}', prefix)):
        raise ValueError('Schedule prefix must use up to 40 lowercase ASCII letters, digits, hyphens or underscores')
    rng = random.Random(seed)
    rows = []
    for batch, split in enumerate(('train', 'train', 'train', 'calibration',
                                   'calibration', 'blind', 'blind', 'placement_challenge'), 1):
        conditions = [(item, visibility) for item in _CONDITIONS for visibility in ('visible', 'occluded')]
        rng.shuffle(conditions)
        batch_id = f'{prefix}-round-{batch:02d}' if prefix else f'round-{batch:02d}'
        for order, ((condition, state, action, stop_early), visibility) in enumerate(conditions, 1):
            rows.append({
                'batch': batch_id, 'trial_id': f'{batch_id}-{order:02d}', 'split': split,
                'area_id': area, 'condition': condition, 'initial_state': state, 'action': action,
                'stop_early': stop_early, 'visibility': visibility, 'order': order,
            })
    return rows


def load_capture_schedule(schedule_path):
    schedule_bytes = schedule_path.read_bytes()
    schedule = json.loads(schedule_bytes.decode('utf-8-sig'))
    if (not isinstance(schedule, dict) or schedule.get('mode') != 'planned_schedule'
            or type(schedule.get('seed')) is not int or not isinstance(schedule.get('trials'), list)
            or not schedule['trials'] or not isinstance(schedule['trials'][0], dict)):
        raise ValueError('Expected a frozen schedule from the schedule command')
    trials = schedule['trials']
    area = trials[0].get('area_id')
    if (not isinstance(area, str) or not area.strip()
            or trials != capture_schedule(seed=schedule['seed'], area=area, prefix=schedule.get('prefix', ''))):
        raise ValueError('Trial assignments do not match the frozen schedule')
    return schedule, hashlib.sha256(schedule_bytes).hexdigest()


def trial_attempts(root, trial):
    batch = root / trial['batch']
    if batch.resolve() != batch:
        raise ValueError(f'{batch}: Expected the scheduled batch directory')
    trial_id = trial['trial_id']
    pattern = re.compile(re.escape(trial_id) + r'(?:\.attempt-([0-9]{3}))?\.(?:metadata\.json|(?:timestamps\.)?csv)')
    attempts = set()
    for path in batch.glob(trial_id + '.*'):
        if match := pattern.fullmatch(path.name):
            if match[1] is None or int(match[1]) >= 2:
                attempts.add(int(match[1] or 1))
    return [batch / (trial_id + (f'.attempt-{number:03d}' if number > 1 else '') + '.metadata.json')
            for number in sorted(attempts)]


def _load_scheduled_capture(manifest, trial, schedule_sha256, *, window_seconds, source):
    if manifest.resolve() != manifest:
        raise ValueError(f'{manifest}: Capture manifest must be in its scheduled batch directory')
    row, detail = load_capture(manifest, window_seconds=window_seconds, source=source)
    for field in ('trial_id', 'area_id', 'initial_state', 'action', 'visibility'):
        if detail[field] != trial[field]:
            raise ValueError(f'{manifest}: {field} does not match the frozen schedule')
    if detail['schedule'] != {'sha256': schedule_sha256, 'condition': trial['condition']}:
        raise ValueError(f'{manifest}: capture does not identify the frozen schedule and condition')
    label_sources = ('fixture',) if source == 'fixture' else (
        'operator_recorded_position', 'home_assistant_position_sensor')
    if detail['ground_truth_source'] not in label_sources:
        raise ValueError(f'{manifest}: expected ground truth source from {", ".join(label_sources)}')
    setup = detail['setup']
    if any(not isinstance(setup[key], str) or not setup[key].strip() for key in ('board', 'placement_notes')):
        raise ValueError(f'{manifest}: missing board or placement notes')
    if type(setup['channel']) is not int or not 1 <= setup['channel'] <= 196:
        raise ValueError(f'{manifest}: invalid channel')
    distance = setup['distance_cm']
    if type(distance) not in (int, float) or not 0 < distance <= 100000:
        raise ValueError(f'{manifest}: invalid distance')
    firmware = setup['firmware']
    if firmware is not None and (not isinstance(firmware, str) or not firmware.strip()):
        raise ValueError(f'{manifest}: invalid firmware identifier')
    detail['planned_condition'] = trial['condition']
    return row, detail


def select_trial_capture(manifests, trial, schedule_sha256, *, source, window_seconds):
    rejected = []
    for path in manifests:
        try:
            sample = _load_scheduled_capture(path, trial, schedule_sha256,
                                             source=source, window_seconds=window_seconds)
        except ValueError as exc:
            rejected.append({'manifest': str(path), 'reason': str(exc)})
        else:
            return sample, rejected
    return None, rejected


def capture_progress(schedule_path, captures_path, *, source, window_seconds):
    schedule, schedule_sha256 = load_capture_schedule(schedule_path)
    root = captures_path.resolve()
    statuses = ('ready', 'missing', 'needs_retry')
    counts = dict.fromkeys(statuses, 0)
    batches = {}
    next_trial = None
    for trial in schedule['trials']:
        manifests = trial_attempts(root, trial)
        sample, rejected = select_trial_capture(manifests, trial, schedule_sha256,
                                                source=source, window_seconds=window_seconds)
        if sample is not None:
            status = 'ready'
        else:
            status = 'needs_retry' if manifests else 'missing'
        summary = dict(trial, status=status, selected_manifest=sample[1]['manifest'] if sample else None,
                       rejected_attempts=rejected)
        batch = batches.setdefault(trial['batch'], {'batch': trial['batch'], 'split': trial['split'],
                                                   'counts': dict.fromkeys(statuses, 0), 'trials': []})
        batch['counts'][status] += 1
        batch['trials'].append(summary)
        counts[status] += 1
        if next_trial is None and status != 'ready':
            next_trial = summary
    return {'mode': 'capture_progress', 'capture_source': source, 'schedule_sha256': schedule_sha256,
            'window_seconds': window_seconds, 'counts': counts, 'next_trial': next_trial,
            'batches': list(batches.values())}


def capture_report(schedule_path, captures_path, *, source, window_seconds,
                   database, baseline_version, candidate_version, operator, max_model_ms):
    schedule, schedule_sha256 = load_capture_schedule(schedule_path)
    trials = schedule['trials']
    area = trials[0]['area_id']
    root = captures_path.resolve()
    captures = {split: [] for split in ('train', 'calibration', 'blind', 'placement_challenge')}
    batch_setup = {}
    retried_trials = {}
    label_counts = Counter()
    for trial in trials:
        sample, rejected = select_trial_capture(trial_attempts(root, trial), trial, schedule_sha256,
                                                source=source, window_seconds=window_seconds)
        if sample is None:
            reason = rejected[-1]['reason'] if rejected else f"{trial['trial_id']}: capture is missing"
            raise ValueError(reason)
        _, detail = sample
        label_counts[detail['ground_truth_source']] += 1
        if rejected:
            retried_trials[trial['trial_id']] = {'selected_manifest': detail['manifest'], 'rejected_attempts': rejected}
        setup = detail['setup']
        setups = batch_setup.setdefault(trial['batch'], [])
        if setup not in setups:
            setups.append(setup)
        captures[trial['split']].append(sample)

    train, fixed, blind, challenge = captures.values()
    validate_capture_splits(area, (train, fixed, blind, challenge))
    report = {
        'mode': 'offline_capture_report',
        'capture_source': source,
        'ground_truth_source': next(iter(label_counts)) if len(label_counts) == 1 else 'mixed',
        'ground_truth_source_counts': dict(label_counts),
        'trial_conditions_source': 'frozen_schedule',
        'trial_setup_source': 'capture_metadata',
        'area_id': area,
        'schedule_seed': schedule['seed'],
        'schedule_prefix': schedule.get('prefix', ''),
        'schedule_sha256': schedule_sha256,
        'batch_setup': batch_setup,
        'retried_trials': retried_trials,
        'trials_by_split': {name: len(samples) for name, samples in captures.items()},
        'csi': evaluate_loaded_captures(train, blind, window_seconds=window_seconds),
        'placement_challenge': evaluate_loaded_captures(train, challenge, window_seconds=window_seconds),
    }

    def evaluate_candidate(path):
        registry = ModelRegistry(path)
        current = registry.report()['areas'].get(area)
        active_version = current['active_version'] if current else baseline_version
        if active_version == candidate_version:
            raise ValueError('Candidate version must differ from the current baseline')
        if current is None:
            registry.initialize(area, baseline_version, train, operator=operator, window_seconds=window_seconds)
        return registry.evaluate(area, candidate_version, train, fixed, blind, challenge,
                                 max_model_ms=max_model_ms, window_seconds=window_seconds)

    if database is None:
        with TemporaryDirectory() as temporary:
            report['rsi'] = evaluate_candidate(Path(temporary) / 'models.sqlite')
        report['rsi']['storage'] = 'temporary'
    else:
        if source != 'esp_csi_serial':
            raise ValueError('A persistent registry requires ESP-CSI serial captures')
        report['rsi'] = evaluate_candidate(database)
        report['rsi']['storage'] = 'persistent'
    return report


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


def _paired_batches(fixed, candidate, samples):
    """Report matched gains and losses; do not count adjacent windows as independent."""
    batches = {}
    gains = losses = 0
    for row, detail in samples:
        args = row.state, row.action, row.csi_status
        a = fixed.predict(*args)['predicted_state'] == row.next_state
        b = candidate.predict(*args)['predicted_state'] == row.next_state
        gains += b and not a
        losses += a and not b
        name = detail['batch']
        batches[name] = batches.get(name, 0) + int(b) - int(a)
    return {'gains': gains, 'losses': losses, 'change_correct': gains - losses,
            'batch_deltas': list(batches.values()), 'positive_batches': sum(x > 0 for x in batches.values()),
            'negative_batches': sum(x < 0 for x in batches.values())}


def _diverse_order(order, priorities, budget):
    # Spread the first labels across distinct contexts before spending more
    # on one high-uncertainty situation. Break ties using the seeded shuffle.
    groups = {}
    for index in order:
        groups.setdefault(priorities[index][1], []).append(index)
    ranked = sorted(groups.values(), key=lambda g: priorities[g[0]][0], reverse=True)
    return [index for _, index in sorted(
        ((rank, index) for group in ranked for rank, index in enumerate(group)),
        key=lambda pair: pair[0])[:budget]]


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
    trial_ids, capture_hashes, batches, references = set(), set(), set(), set()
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
            ref = detail.get('position_reference')
            if detail.get('source') == 'esp_csi_serial' and not ref:
                raise ValueError('Drift comparison requires an independent position sensor')
            if ref:
                reading = (ref['sensor'], ref['captured_at_utc'])
                if reading in references:
                    raise ValueError('Duplicate position reference')
                references.add(reading)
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
        adaptive_indices = _diverse_order(order, priorities, budget)
        for index in adaptive_indices:
            _, group, estimate = priorities[index]
            adaptive_seen[group] += 1
            adaptive_errors[group] += estimate != pool[index][0].next_state
        # Identical recency policy for both arms. Keep initial support for
        # unobserved contexts, retain only the latest two labeled rounds.
        fixed_rows = seed_rows + fixed_rows[len(seed_rows):][-budget:] + [pool[i][0] for i in fixed_indices]
        adaptive_rows = seed_rows + adaptive_rows[len(seed_rows):][-budget:] + [pool[i][0] for i in adaptive_indices]
        fixed = ActionStateModel(stage['name'] + '-fixed', fixed_rows)
        adaptive = ActionStateModel(stage['name'] + '-adaptive', adaptive_rows)
        report.append({
            'name': stage['name'],
            'paired_adaptive_vs_fixed': _paired_batches(fixed, adaptive, holdout),
            'selected': {name: [pool[index][0].sample_id for index in indices] for name, indices in
                         (('fixed', fixed_indices), ('adaptive', adaptive_indices))},
            'scores': {name: _score_model(model, holdout) for name, model in
                       (('frozen', frozen), ('fixed', fixed), ('adaptive', adaptive))},
        })
    return {
        'mode': 'offline_drift_comparison', 'area_id': area, 'seed': seed,
        'update_policy': 'initial_plus_two_latest_rounds', 'sampling': 'risk_uncertainty_context_coverage',
        'independent_position_readings': len(references),
        'paired_final_adaptive_vs_fixed': _paired_batches(fixed, adaptive, final),
        'paired_final_adaptive_vs_frozen': _paired_batches(frozen, adaptive, final),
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
    schedule.add_argument('--prefix', default='', help='Unique identifier for a new collection round')
    progress = commands.add_parser('capture-progress', help='Find the next incomplete trial without scoring')
    progress.add_argument('--schedule', type=Path, required=True)
    progress.add_argument('--captures', type=Path, required=True)
    progress.add_argument('--window-seconds', type=float, default=2.0)
    progress.add_argument('--fixture', action='store_true', help='Inspect explicitly marked test fixtures')
    captures = commands.add_parser('capture-report')
    captures.add_argument('--schedule', type=Path, required=True, help='Frozen output of the schedule command')
    captures.add_argument('--captures', type=Path, required=True, help='Root containing the scheduled batch directories')
    storage = captures.add_mutually_exclusive_group()
    storage.add_argument('--fixture', action='store_true', help='Rehearse with explicitly marked test fixtures')
    storage.add_argument('--db', type=Path, help='Persist the evaluation to a local RSI registry')
    captures.add_argument('--baseline-version', default='state-action')
    captures.add_argument('--candidate-version', default='state-action-csi')
    captures.add_argument('--operator', default='capture-report', help='Recorded if a baseline is initialized')
    captures.add_argument('--max-model-ms', type=float, default=10.0)
    captures.add_argument('--window-seconds', type=float, default=2.0)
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
            report = {'seed': args.seed, 'mode': 'planned_schedule', 'prefix': args.prefix,
                      'trials': capture_schedule(seed=args.seed, area=args.area, prefix=args.prefix)}
        elif args.command == 'capture-progress':
            report = capture_progress(args.schedule, args.captures, source='fixture' if args.fixture else 'esp_csi_serial',
                                      window_seconds=args.window_seconds)
        elif args.command == 'capture-report':
            report = capture_report(
                args.schedule, args.captures, source='fixture' if args.fixture else 'esp_csi_serial',
                window_seconds=args.window_seconds, database=args.db, baseline_version=args.baseline_version,
                candidate_version=args.candidate_version, operator=args.operator, max_model_ms=args.max_model_ms,
            )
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
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
