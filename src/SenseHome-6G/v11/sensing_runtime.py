"""Room-scoped, read-only CSI observations for the web and MCP interfaces."""

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3

from rsi import ModelRegistry
from sensing import observe_csi, run_demo


MAX_OBSERVATION_AGE_SECONDS = 30


def _utc(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (OverflowError, ValueError):
        return None


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


def _replay_report(path, area):
    path = Path(path)
    manifest = _read_json(path.with_suffix('.metadata.json'))
    trial = manifest.get('trial', {}) if isinstance(manifest, dict) and manifest.get('raw_csv') == path.name else {}
    if not isinstance(trial, dict):
        trial = {}
    if manifest and not area:
        area = trial.get('room') or None
    try:
        with path.open(encoding='utf-8-sig') as file:
            result = observe_csi(file, source='replay')
    except (OSError, ValueError):
        result = observe_csi((), source='replay')
    timestamp = manifest.get('started_at_utc') if trial else None
    return dict(result, area_id=area, observed_at=timestamp if _utc(timestamp) else None)


def _live_reports(source):
    path = Path(source)
    files = sorted(path.glob('*.json')) if path.is_dir() else [path]
    reports = {}
    for file in files:
        value = _read_json(file)
        if (not isinstance(value, dict) or value.get('source') != 'live'
                or value.get('status') not in ('motion', 'quiet', 'missing')
                or not isinstance(value.get('area_id'), str) or not value['area_id'].strip()
                or _utc(value.get('observed_at')) is None):
            continue
        quality = value.get('quality')
        frames = quality.get('valid_frames') if isinstance(quality, dict) else None
        discarded = quality.get('discarded_frames') if isinstance(quality, dict) else None
        ratio = quality.get('valid_ratio') if isinstance(quality, dict) else None
        if (type(frames) is not int or frames < 0 or type(discarded) is not int or discarded < 0
                or type(ratio) not in (int, float) or not 0 <= ratio <= 1
                or (value['status'] != 'missing' and (frames < 4 or ratio < 0.5))):
            continue
        score = value.get('motion_score')
        report = {key: value[key] for key in ('source', 'status', 'area_id', 'observed_at')}
        report['quality'] = {'valid_frames': frames, 'discarded_frames': discarded, 'valid_ratio': ratio}
        report['motion_score'] = score if type(score) in (int, float) and math.isfinite(score) else None
        context = value.get('action_context')
        if isinstance(context, dict):
            expected = ('initial_state', 'action', 'window_seconds', 'started_at')
            if set(expected) <= context.keys():
                report['action_context'] = {key: context[key] for key in expected}
        reports['live_' + file.stem] = report
    return reports


def _post_action_context(observation):
    context = observation.get('action_context') or {}
    start = _utc(context.get('started_at'))
    window = context.get('window_seconds')
    if (start is None or type(window) not in (int, float) or not 0 < window <= 600
            or context.get('initial_state') not in ('open', 'closed', 'partial')
            or context.get('action') not in ('open', 'close', 'hold', 'stop')):
        return None
    elapsed = (_utc(observation['observed_at']) - start).total_seconds()
    return context if abs(elapsed - window) <= 0.05 else None


def sensing_report(*, replay=None, replay_area=None, observations=None, versions=None, demo=False):
    """Read configured local CSI inputs, or show the isolated synthetic fixture."""
    if demo and replay is None and observations is None and versions is None:
        return run_demo()
    report = {
        'mode': 'software_replay' if demo else 'local_sensing',
        'csi': {},
        'wm': {'predictions': []},
        'rsi': {'history': []},
    }
    if replay is not None:
        report['csi']['replay'] = _replay_report(replay, replay_area)
    if observations is not None:
        report['csi'].update(_live_reports(observations))
    now = datetime.now(timezone.utc)
    areas = {row['area_id'] for row in report['csi'].values() if row['source'] == 'live'}
    for key, row in report['csi'].items():
        if row['source'] != 'live':
            continue
        elapsed = (now - _utc(row['observed_at'])).total_seconds()
        if not 0 <= elapsed <= MAX_OBSERVATION_AGE_SECONDS:
            report['csi'][key] = dict(row, status='unknown', observation_status='stale')
    if versions is not None and Path(versions).is_file():
        try:
            registry = ModelRegistry(versions, readonly=True)
            report['rsi'] = registry.report()
            predictions = []
            for area in sorted(areas):
                observation = select_observation(report, area, now=now)
                context = _post_action_context(observation) if observation['status'] in ('motion', 'quiet') else None
                area_model = report['rsi']['areas'].get(area)
                if context is not None and area_model is not None:
                    prediction = registry.predict(area, context['initial_state'], context['action'],
                                                  observation['status'], window_seconds=context['window_seconds'],
                                                  expected_version=area_model['active_version'])
                    if prediction is not None:
                        predictions.append(dict(prediction, source='live', area_id=area,
                                                observed_at=observation['observed_at'],
                                                scope='post_action_state_inference'))
            report['wm']['predictions'] = predictions
        except (ValueError, OSError, sqlite3.Error):
            report['rsi']['status'] = 'unavailable'
    return report


def select_observation(report, area_id, *, now=None, max_age_seconds=MAX_OBSERVATION_AGE_SECONDS):
    """Return a same-room observation, or an explicit quality/provenance outcome."""
    readings = report.get('csi', {})
    live = [
        (observed_at, value) for value in readings.values()
        if value.get('area_id') == area_id and value.get('source') == 'live'
        and (observed_at := _utc(value.get('observed_at'))) is not None
    ]
    if live:
        recorded, latest = max(live, key=lambda pair: pair[0])
        elapsed = ((now or datetime.now(timezone.utc)) - recorded).total_seconds()
        if latest.get('observation_status') == 'stale' or not 0 <= elapsed <= max_age_seconds:
            return dict(latest, status='unknown', observation_status='stale')
        return dict(latest, status='unknown', observation_status='missing') if latest['status'] == 'missing' else latest
    if report.get('mode') == 'software_replay':
        replay = readings.get('replay')
        if replay and replay.get('area_id') == area_id:
            if replay['status'] == 'missing':
                return dict(replay, status='unknown', observation_status='missing')
            return replay
    if report.get('mode') == 'offline_fixture' and 'motion' in readings:
        return dict(readings['motion'], area_id=area_id)
    return {'status': 'unknown', 'source': 'unavailable', 'area_id': area_id,
            'observation_status': 'missing', 'observed_at': None}
