"""Compare curtain state predictions using completed CSI trial captures."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
from itertools import zip_longest
import json
import math
from pathlib import Path
import re
from time import perf_counter

from sensing import (POSITION_WINDOW_GRACE_SECONDS, ActionStateModel, OfflineModelTrial, Transition,
                     curtain_position_state, observe_csi)


_STATES = {'open', 'closed', 'partial'}
_ACTIONS = {'open', 'close', 'hold', 'stop'}
_TIMING_COLUMNS = ['frame_index', 'sequence', 'captured_at_utc', 'elapsed_seconds', 'phase']


def _sidecar(manifest, name):
    if (not isinstance(name, str) or not name or Path(name).name != name
            or Path(name).suffix.lower() != '.csv'):
        raise ValueError('Expected a sibling CSV filename')
    path = (manifest.parent / name).resolve()
    if path.parent != manifest.parent:
        raise ValueError('Expected a sibling CSV filename')
    return path


def _elapsed(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('Invalid elapsed time')
    return value


def _position_reference(sensor, start, observed, window_seconds):
    try:
        initial = datetime.fromisoformat(start['captured_at_utc'])
        captured = datetime.fromisoformat(observed['captured_at_utc'])
        position = observed['position_pct']
        if (not isinstance(sensor, str) or not re.fullmatch(r'sensor\.[a-z0-9_]+', sensor)
                or initial.utcoffset() is None or captured.utcoffset() is None
                or curtain_position_state(position) != observed['state']):
            raise ValueError('Inconsistent sensor or position')
        wall_delta = (captured - initial).total_seconds()
        elapsed_delta = round(observed['elapsed_seconds'] - start['elapsed_seconds'], 6)
        if (abs(wall_delta - elapsed_delta) > 0.01
                or not window_seconds <= wall_delta <= window_seconds + POSITION_WINDOW_GRACE_SECONDS):
            raise ValueError('Reading timestamp outside evaluation window')
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('Independent position sensor evidence does not match the trial label and action window') from exc
    return {'sensor': sensor, 'position_pct': position, 'captured_at_utc': captured.astimezone(timezone.utc).isoformat()}


def _load_transition(manifest, window_seconds, source):
    try:
        metadata = json.loads(manifest.read_text(encoding='utf-8-sig'))
        if metadata['source'] != source:
            raise ValueError(f'Expected capture source {source}')
        if metadata['capture_status'] != 'complete' or metadata['label_status'] != 'complete':
            raise ValueError('Capture or ESP-CSI labels are incomplete')
        trial = metadata['trial']
        trial_id = trial['trial_id']
        initial, action, truth = trial['initial_state'], trial['action'], trial['ground_truth_state']
        if not isinstance(trial_id, str) or not trial_id.strip():
            raise ValueError('Expected a trial ID')
        if initial not in _STATES or action not in _ACTIONS or truth not in _STATES:
            raise ValueError('Expected known curtain states and a supported action')
        events = metadata['events']
        start = [event for event in events if event['kind'] == 'action_started']
        observed = [event for event in events if event['kind'] == 'ground_truth_observed']
        if len(start) != 1 or len(observed) != 1:
            raise ValueError('Expected one action marker and one ground truth marker')
        if observed[0].get('state') != truth:
            raise ValueError('The ground truth marker differs from the trial label')
        begin = _elapsed(start[0]['elapsed_seconds'])
        observed_at = _elapsed(observed[0]['elapsed_seconds'])
        duration = _elapsed(metadata['duration_seconds'])
        end = round(begin + window_seconds, 6)
        if not begin < end <= observed_at <= duration:
            raise ValueError('Independent ground truth must be recorded at or after the action window ends, within capture')
        position_reference = None
        if metadata.get('ground_truth_source') == 'home_assistant_position_sensor':
            position_reference = _position_reference(metadata.get('position_sensor'), start[0], observed[0],
                                                     window_seconds)
        raw_path = _sidecar(manifest, metadata['raw_csv'])
        timing_path = _sidecar(manifest, metadata['timestamps_csv'])
        if raw_path == timing_path:
            raise ValueError('Expected distinct raw and timestamp CSV files')
        frame_count = metadata['frame_count']
        if type(frame_count) is not int or frame_count < 0:
            raise ValueError('Invalid manifest frame count')
        if frame_count == 0:
            raise ValueError('Capture contains no CSI frames')

        window = []
        previous = count = 0
        raw_sha256 = hashlib.sha256()
        with raw_path.open(encoding='utf-8-sig') as raw, \
                timing_path.open(encoding='utf-8-sig', newline='') as timings:
            timestamps = csv.DictReader(timings, strict=True)
            if timestamps.fieldnames != _TIMING_COLUMNS:
                raise ValueError('Unexpected timestamp CSV columns')
            for count, (raw_line, timing) in enumerate(zip_longest(raw, timestamps), 1):
                if raw_line is None or timing is None:
                    raise ValueError('Raw and timestamp row counts differ')
                raw_sha256.update(raw_line.encode('utf-8'))
                parts = next(csv.reader([raw_line]))
                if (len(parts) < 2 or parts[0] != 'CSI_DATA' or None in timing
                        or timing['frame_index'] != str(count) or timing['sequence'] != parts[1]):
                    raise ValueError('Frame index or sequence does not match the raw CSV')
                at = _elapsed(float(timing['elapsed_seconds']))
                if not previous <= at <= duration:
                    raise ValueError('Frame times are out of order or outside capture')
                previous = at
                if begin <= at <= end:
                    window.append(raw_line)
        if count != frame_count:
            raise ValueError('CSV row count differs from the manifest frame count')
    except (csv.Error, OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'{manifest}: {exc}') from exc

    observation = observe_csi(window)
    transition = Transition(trial_id, initial, action, observation['status'], truth)
    return transition, {
        'trial_id': trial_id, 'manifest': str(manifest), 'batch': str(manifest.parent),
        'raw_csi_sha256': raw_sha256.hexdigest(),
        'source': metadata['source'], 'visibility': trial.get('visibility'),
        'schedule': metadata.get('schedule'), 'ground_truth_source': metadata.get('ground_truth_source'),
        'position_reference': position_reference,
        'setup': {key: trial.get(key) for key in ('board', 'channel', 'distance_cm', 'placement_notes')}
        | {'firmware': metadata.get('firmware')},
        'area_id': trial.get('room'),
        'initial_state': initial, 'action': action, 'ground_truth_state': truth,
        'action_window_seconds': [begin, end], 'ground_truth_observed_at_seconds': observed_at,
        'window_frames': len(window),
        'shape_score': observation.get('shape_score'), 'motion_score': observation.get('motion_score'),
        'observed_channel': observation.get('channel'),
        'csi_status': observation['status'], 'csi_quality': observation['quality'],
    }


def load_capture(manifest, *, window_seconds=2.0, source='esp_csi_serial'):
    """Load one trial and its provenance for the evaluator or local version store."""
    if not 0.000001 <= _elapsed(window_seconds) <= 600:
        raise ValueError('Action window must be between one microsecond and 600 seconds')
    if source not in ('esp_csi_serial', 'fixture'):
        raise ValueError('Unsupported capture source')
    return _load_transition(Path(manifest).resolve(), round(window_seconds, 6), source)


def _model_report(predict, samples):
    predictions = []
    correct = abstain = wrong = 0
    elapsed = []
    for row in samples:
        started = perf_counter()
        prediction = predict(row.state, row.action, row.csi_status)
        elapsed.append((perf_counter() - started) * 1000)
        predicted = prediction['predicted_state']
        correct += predicted == row.next_state
        abstain += predicted == 'unknown'
        wrong += predicted not in ('unknown', row.next_state)
        predictions.append({'trial_id': row.sample_id, **prediction})
    total = len(samples)
    return {'correct': correct, 'total': len(samples), 'abstain': abstain,
            'wrong': wrong, 'coverage': (total - abstain) / total, 'accuracy': correct / total,
            'prediction_p95_ms': sorted(elapsed)[math.ceil(total * 0.95) - 1],
            'predictions': predictions}


def _target_prediction(state, action, _csi_status):
    target = {'open': 'open', 'close': 'closed', 'hold': state}.get(action, 'unknown')
    return {'predicted_state': target}


def _paired_report(samples, baseline, candidate):
    pairs = []
    for row, before, after in zip(samples, baseline['predictions'], candidate['predictions'], strict=True):
        pairs.append({
            'area_id': row['area_id'], 'batch': row['batch'], 'trial_id': row['trial_id'],
            'visibility': row['visibility'] or 'unknown',
            'truth': row['ground_truth_state'], 'csi_status': row['csi_status'],
            'baseline': before['predicted_state'], 'candidate': after['predicted_state'],
        })

    def summary(rows):
        baseline_only = candidate_only = both = missing = 0
        for row in rows:
            before, after = (row[key] == row['truth'] for key in ('baseline', 'candidate'))
            baseline_only += before and not after
            candidate_only += after and not before
            both += before and after
            missing += row['csi_status'] == 'missing'
        return {
            'count': len(rows), 'baseline_only_correct': baseline_only,
            'candidate_only_correct': candidate_only, 'both_correct': both,
            'neither_correct': len(rows) - baseline_only - candidate_only - both,
            'missing_csi': missing, 'delta_accuracy': (candidate_only - baseline_only) / len(rows),
        }

    return {
        'unit': 'action_trial',
        'all': summary(pairs),
        'visibility': {key: summary([row for row in pairs if row['visibility'] == key])
                       for key in sorted({row['visibility'] for row in pairs})},
        'batches': [{'batch': key, 'trial_count': len(rows), **summary(rows)}
                    for key in sorted({row['batch'] for row in pairs})
                    if (rows := [row for row in pairs if row['batch'] == key])],
        'trials': pairs,
    }


def evaluate_captures(train_manifests, holdout_manifests, *, window_seconds=2.0):
    if not 0.000001 <= _elapsed(window_seconds) <= 600:
        raise ValueError('Action window must be between one microsecond and 600 seconds')
    window_seconds = round(window_seconds, 6)
    train_paths = [Path(path).resolve() for path in train_manifests]
    holdout_paths = [Path(path).resolve() for path in holdout_manifests]
    if not train_paths or not holdout_paths:
        raise ValueError('Both train and holdout require capture manifests')
    if {path.parent for path in train_paths} & {path.parent for path in holdout_paths}:
        raise ValueError('A capture batch directory cannot appear in both splits')

    splits, transitions = {}, {}
    seen = set()
    seen_captures = set()
    for split, manifests in (('train', train_paths), ('holdout', holdout_paths)):
        samples = []
        for path in manifests:
            row, detail = load_capture(path, window_seconds=window_seconds)
            if row.sample_id in seen:
                raise ValueError(f'Duplicate trial ID: {row.sample_id}')
            capture_hash = detail['raw_csi_sha256']
            if capture_hash in seen_captures:
                raise ValueError(f'The same raw CSI content appears in multiple trials: {path}')
            seen.add(row.sample_id)
            seen_captures.add(capture_hash)
            samples.append((row, detail))
        transitions[split] = samples
    return evaluate_loaded_captures(transitions['train'], transitions['holdout'],
                                    window_seconds=window_seconds)


def evaluate_loaded_captures(train_samples, holdout_samples, *, window_seconds):
    """Score two capture splits after validation by the calling workflow."""
    splits, transitions = {}, {}
    for split, samples in (('train', train_samples), ('holdout', holdout_samples)):
        rows, details = zip(*samples, strict=True)
        transitions[split] = rows
        splits[split] = {'trials': len(rows), 'usable_csi': sum(row.csi_status != 'missing' for row in rows),
                         'samples': list(details)}

    train, holdout = transitions['train'], transitions['holdout']
    baseline = ActionStateModel('state_action', train, use_csi=False)
    candidate = ActionStateModel('state_action_csi', train)
    trial = OfflineModelTrial(baseline, holdout)
    result = trial.evaluate_candidate(candidate)
    if result['eligible']:
        trial.promote(candidate.version)
        trial.rollback()
    models = {'target_state': _model_report(_target_prediction, holdout)}
    models.update({model.version: _model_report(model.predict, holdout) for model in (baseline, candidate)})
    return {
        'mode': 'offline_capture_evaluation', 'prediction_scope': 'post_action_state_inference',
        'window_seconds': window_seconds, 'splits': splits,
        'models': models,
        'paired': _paired_report(splits['holdout']['samples'], models[baseline.version], models[candidate.version]),
        'rsi': {'scope': 'offline_version_trial', 'history': trial.history,
                'active_version': trial.active_version},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', nargs='+', type=Path, required=True, help='training manifest files')
    parser.add_argument('--holdout', nargs='+', type=Path, required=True, help='holdout manifest files')
    parser.add_argument('--window-seconds', type=float, default=2.0,
                        help='fixed CSI window after the action marker (default: 2 seconds)')
    args = parser.parse_args()
    try:
        report = evaluate_captures(args.train, args.holdout, window_seconds=args.window_seconds)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
