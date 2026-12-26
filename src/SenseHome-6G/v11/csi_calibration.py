"""Calibrate motion on train-only CSI and independently measured positions."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re

from rsi import validate_capture_splits
from sensing_experiment import load_capture_schedule, select_trial_capture, trial_attempts


def fit_threshold(pairs):
    """Maximize train sensitivity + specificity, preferring larger gaps on ties."""
    pairs = sorted(pairs)
    counts = Counter(label for _, label in pairs)
    if set(counts) != {True, False} or any(not math.isfinite(x) or x < 0 for x, _ in pairs):
        raise ValueError('Need both motion and quiet training examples with valid scores')
    seen = Counter()
    candidates = []
    for (value, label), (after, _) in zip(pairs, pairs[1:]):
        seen[label] += 1
        if value != after:
            # Integer objective avoids floating-point tie noise.
            benefit = seen[False] * counts[True] - seen[True] * counts[False]
            candidates.append((benefit, after - value, (after + value) / 2))
    if not candidates or max(candidates)[0] <= 0:
        raise ValueError('No informative positive motion threshold in training examples')
    return max(candidates)[2]


def score_motion(pairs, threshold):
    totals = Counter()
    for feature, label in pairs:
        totals['motion' if label else 'quiet'] += 1
        if feature is None:
            totals['missing'] += 1
        elif feature >= threshold:
            totals['tp' if label else 'fp'] += 1
        else:
            totals['fn' if label else 'tn'] += 1
    correct = totals['tp'] + totals['tn']
    balanced = ((totals['tp'] / totals['motion'] + totals['tn'] / totals['quiet']) / 2
                if totals['motion'] and totals['quiet'] else None)
    return {'total': totals['motion'] + totals['quiet'], 'correct': correct,
            'balanced_accuracy': balanced,
            **{key: totals[key] for key in ('motion', 'quiet', 'tp', 'tn', 'fp', 'fn', 'missing')}}


def read_profile(path, area, window_seconds):
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if (not isinstance(value, dict) or value.get('schema') != 'sensehome.csi_shape.v1'
            or value.get('area_id') != area or value.get('window_seconds') != window_seconds
            or value.get('reference') != 'home_assistant_position_sensor'
            or type(value.get('threshold')) not in (float, int) or not 0 < value['threshold'] < 2
            or type(value.get('channel')) is not int or not 1 <= value['channel'] <= 196
            or not re.fullmatch('[a-f0-9]{64}', str(value.get('training_digest', '')))):
        raise ValueError('Invalid calibration or room/window mismatch')
    return value


def calibrate(schedule, captures, window_seconds):
    plan, digest = load_capture_schedule(schedule)
    area = plan['trials'][0]['area_id']
    splits = {key: [] for key in ('train', 'calibration', 'blind', 'placement_challenge')}
    readings, channels, sensors, signatures = set(), set(), set(), []
    for trial in plan['trials']:
        sample, rejected = select_trial_capture(
            trial_attempts(captures.resolve(), trial), trial, digest,
            source='esp_csi_serial', window_seconds=window_seconds)
        if sample is None:
            raise ValueError(f"Missing usable recording {trial['trial_id']} {rejected[-1:]}")
        row, detail = sample
        position = detail['position_reference']
        if not position:
            raise ValueError('Each trial requires an independent HA position reading')
        key = (position['sensor'], position['captured_at_utc'])
        if key in readings:
            raise ValueError('Duplicate independent reference timestamps')
        readings.add(key)
        sensors.add(key[0])
        channel = detail['setup']['channel']
        if detail['observed_channel'] is not None and detail['observed_channel'] != channel:
            raise ValueError('Measured channel differs from capture metadata')
        channels.add(channel)
        splits[trial['split']].append(sample)
        if trial['split'] == 'train':
            signatures.append([row.sample_id, row.state, row.next_state, detail['raw_csi_sha256'],
                               detail['shape_score'], position])
    validate_capture_splits(area, splits.values())
    if len(channels) != 1 or len(sensors) != 1:
        raise ValueError('A local profile requires a single RF channel and reference sensor')

    def pairs(split, key):
        return [(detail[key], row.state != row.next_state) for row, detail in splits[split]]

    trained = [(x, y) for x, y in pairs('train', 'shape_score') if x is not None]
    if any(sum(label == value for _, label in trained) < 3 for value in (True, False)):
        raise ValueError('Insufficient labeled and usable CSI training windows')
    threshold = fit_threshold(trained)
    profile = dict(schema='sensehome.csi_shape.v1', area_id=area, channel=next(iter(channels)),
                   window_seconds=window_seconds, reference='home_assistant_position_sensor',
                   threshold=threshold, schedule_sha256=digest,
                   training_digest=hashlib.sha256(json.dumps(signatures, sort_keys=True).encode()).hexdigest())
    scores = {split: {'legacy': score_motion(pairs(split, 'motion_score'), 5.0),
                      'normalized': score_motion(pairs(split, 'shape_score'), threshold)}
              for split in splits if split != 'train'}
    return {'profile': profile, 'scores': scores, 'target': 'position changed from declared initial state',
            'training_used': len(trained), 'training_total': len(splits['train'])}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schedule', type=Path, required=True)
    parser.add_argument('--captures', type=Path, required=True)
    parser.add_argument('--window-seconds', type=float, default=2.0)
    parser.add_argument('--profile', type=Path, required=True, help='New candidate JSON file')
    args = parser.parse_args()
    try:
        result = calibrate(args.schedule, args.captures, args.window_seconds)
        with args.profile.open('x', encoding='utf8') as out:
            json.dump(result['profile'], out, indent=2, ensure_ascii=False)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
