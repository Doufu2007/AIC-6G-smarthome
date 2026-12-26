"""Room-scoped, read-only CSI observations for the web and MCP interfaces."""

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time

from platform_execution import HAError
from rsi import ModelRegistry
from sensing import POSITION_WINDOW_GRACE_SECONDS, curtain_position_state, observe_csi, run_demo


MAX_OBSERVATION_AGE_SECONDS = 30
POSITION_READ_BUDGET_SECONDS = 0.5
MIN_POSITION_CONFIDENCE = 0.8
POSITION_STATES = ('open', 'closed', 'partial')


class PositionVerifier:
    """Read a distinct physical position sensor once per room and observation."""

    def __init__(self, sensors, read_state):
        if not isinstance(sensors, dict) or not sensors or not all(
                isinstance(area, str) and 0 < len(area.strip()) <= 160 and area == area.strip()
                and isinstance(entity, str) and re.fullmatch(r'sensor\.[a-z0-9_]+', entity)
                for area, entity in sensors.items()):
            raise ValueError('Position sensors must map CSI room IDs to HA sensor entity IDs')
        if len(set(sensors.values())) != len(sensors):
            raise ValueError('Use a distinct position sensor for each CSI room')
        self._sensors = dict(sensors)
        self._read_state = read_state
        self._cache = {}
        self._lock = threading.Lock()

    @staticmethod
    def _read_position(state, sensor, not_before, not_after):
        if not isinstance(state, dict) or state.get('entity_id') != sensor:
            return None
        attributes = state.get('attributes')
        if not isinstance(attributes, dict) or attributes.get('unit_of_measurement') != '%':
            return None
        reported = _utc(state.get('last_reported') or state.get('last_updated'))
        if reported is None or not not_before <= reported <= not_after:
            return None
        try:
            position = float(state['state'])
        except (TypeError, ValueError, KeyError, OverflowError):
            return None
        if not isinstance(state['state'], (str, float, int)) or isinstance(state['state'], bool) or not 0 <= position <= 100:
            return None
        measured = curtain_position_state(position)
        return {'reference_state': measured, 'position_pct': position, 'reference_observed_at': reported.isoformat()}

    def verify(self, prediction, *, now=None, deadline=None):
        area = prediction.get('area_id')
        if prediction.get('source') != 'live' or area not in self._sensors:
            return None
        sensor = self._sensors[area]
        observed_at = _utc(prediction.get('observed_at'))
        started = now or datetime.now(timezone.utc)
        if observed_at is None or not 0 <= (started - observed_at).total_seconds() <= MAX_OBSERVATION_AGE_SECONDS:
            return None
        missing = {'status': 'reference_unavailable', 'source': 'home_assistant_position_sensor'}
        window_end = observed_at + timedelta(seconds=POSITION_WINDOW_GRACE_SECONDS)
        if not self._lock.acquire(blocking=False):
            return dict(missing, status='reference_busy')
        try:
            cached = self._cache.get(area)
            if cached is not None and cached[0] > observed_at:
                return missing
            if (cached is None or cached[0] != observed_at
                    or (cached[1] is None and cached[2] < window_end)):
                timeout = POSITION_READ_BUDGET_SECONDS
                if deadline is not None:
                    timeout = min(timeout, deadline - time.monotonic())
                if timeout <= 0:
                    return dict(missing, status='reference_budget_exhausted')
                try:
                    state = self._read_state(sensor, timeout)
                    latest = min(now or datetime.now(timezone.utc), window_end)
                    reference = self._read_position(state, sensor, observed_at, latest)
                except (HAError, OSError, ValueError):
                    reference = None
                self._cache[area] = observed_at, reference, started
            else:
                reference = cached[1]
        finally:
            self._lock.release()
        if reference is None:
            return missing
        prediction_state = prediction.get('predicted_state')
        confidence = prediction.get('confidence')
        agrees = prediction_state == reference['reference_state'] if prediction_state in POSITION_STATES else None
        status = 'reference_only'
        if agrees is not None and type(confidence) in (int, float) and MIN_POSITION_CONFIDENCE <= confidence <= 1:
            status = 'corroborated' if agrees else 'conflict'
        return {**reference, 'status': status, 'prediction_agrees': agrees, 'source': missing['source']}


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
        if value.get('shape_status') in ('quiet', 'motion', 'missing'):
            report['shape_status'] = value['shape_status']
            shape = value.get('shape_score')
            report['shape_score'] = shape if type(shape) in (float, int) and 0 <= shape <= 2 else None
            if re.fullmatch('[a-f0-9]{64}', str(value.get('calibration_id', ''))):
                report['calibration_id'] = value['calibration_id']
        context = value.get('action_context')
        if isinstance(context, dict):
            expected = ('initial_state', 'action', 'window_seconds', 'started_at')
            if set(expected) <= context.keys():
                action_context = {key: context[key] for key in expected}
                lag = context.get('capture_lag_ms')
                if (context.get('marker_source') == 'home_assistant_motion_transition'
                        and type(lag) in (int, float) and 0 <= lag <= 250):
                    action_context.update(marker_source='home_assistant_motion_transition', capture_lag_ms=lag)
                    for field, pattern in (('cover_entity', r'cover\.[a-z0-9_]+'),
                                           ('platform_context_id', r'[A-Za-z0-9_-]{1,128}')):
                        value = context.get(field)
                        if isinstance(value, str) and re.fullmatch(pattern, value):
                            action_context[field] = value
                report['action_context'] = action_context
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


def sensing_report(*, replay=None, replay_area=None, observations=None, versions=None, position_verifier=None,
                   runtime_rollback=False, demo=False):
    """Read configured local CSI inputs, or show the isolated synthetic fixture."""
    if demo and replay is None and observations is None and versions is None and position_verifier is None:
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
            deadline = time.monotonic() + POSITION_READ_BUDGET_SECONDS
            for area in sorted(areas):
                observation = select_observation(report, area, now=now)
                context = _post_action_context(observation) if observation['status'] in ('motion', 'quiet') else None
                area_model = report['rsi']['areas'].get(area)
                if context is not None and area_model is not None:
                    prediction = registry.predict(area, context['initial_state'], context['action'],
                                                  observation['status'], window_seconds=context['window_seconds'],
                                                  expected_version=area_model['active_version'])
                    if prediction is not None:
                        measurement = dict(prediction, source='live', area_id=area,
                                           observed_at=observation['observed_at'],
                                           scope='post_action_state_inference', action_context=context)
                        if position_verifier is not None:
                            reference = position_verifier.verify(measurement, deadline=deadline)
                            if reference is not None:
                                measurement['position_verification'] = reference
                                if runtime_rollback and reference['status'] in ('corroborated', 'conflict'):
                                    observation_id = _utc(observation['observed_at']).isoformat(timespec='microseconds')
                                    if ModelRegistry(versions).record_runtime_check(
                                            area, area_model['active_version'], observation_id, reference['status']):
                                        measurement['runtime_rollback'] = True
                                        report['rsi'] = registry.report()
                        predictions.append(measurement)
            report['wm']['predictions'] = predictions
        except (ValueError, OSError, sqlite3.Error):
            report['rsi']['status'] = 'unavailable'
    return report


def cover_receipt_feedback(step, report, area):
    """Join fresh evidence to the exact HA service context and compare the measured position."""
    target = {'cover.open_cover': 100, 'cover.close_cover': 0}.get(step.get('service'))
    if step.get('service') == 'cover.set_cover_position':
        target = step.get('data', {}).get('position')
    sent_at, command = step.get('dispatched_at'), step.get('platform_context_id')
    if target is None or type(sent_at) not in (float, int) or not command:
        return None
    for prediction in report['wm']['predictions']:
        context = prediction.get('action_context', {})
        started = _utc(context.get('started_at'))
        if (prediction.get('source') != 'live' or prediction.get('area_id') != area
                or context.get('marker_source') != 'home_assistant_motion_transition'
                or context.get('cover_entity') != step['entity_id'] or context.get('platform_context_id') != command
                or started is None or started.timestamp() < sent_at):
            continue
        reference = prediction.get('position_verification', {})
        position = reference.get('position_pct')
        if position is None:
            return None
        return {'status': 'position_matches' if position == target else 'position_mismatch',
                'target_pct': target, 'position_pct': position,
                'csi_predicted_state': prediction.get('predicted_state'),
                'csi_verification': reference.get('status'),
                'observed_at': prediction.get('observed_at'),
                'reference_observed_at': reference.get('reference_observed_at')}
    return None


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


def collect_shadow_window(registry, source, area, candidate, verifier, *, now=None, after=None):
    """Record an aligned CSI window after an independent position reading or its deadline."""
    now = now or datetime.now(timezone.utc)
    observation = select_observation({'csi': _live_reports(source)}, area, now=now)
    status = 'missing' if observation.get('observation_status') == 'missing' else observation['status']
    if observation['source'] != 'live' or status not in ('motion', 'quiet', 'missing'):
        return None
    captured_at = _utc(observation['observed_at'])
    if after is not None and captured_at <= _utc(after):
        return None
    context = _post_action_context(observation)
    if context is None:
        return None
    revision, window_seconds, baseline, proposed = registry.shadow_pair(area, candidate)
    if context['window_seconds'] != window_seconds:
        return None
    reference = verifier.verify(observation, now=now)
    if not reference or ('reference_state' not in reference and
                         now < captured_at + timedelta(seconds=POSITION_WINDOW_GRACE_SECONDS)):
        return None
    args = context['initial_state'], context['action'], status
    detail = {
        'revision': revision, 'observed_at': captured_at.isoformat(timespec='microseconds'),
        'observation': observation, 'reference': reference,
        'baseline': baseline.predict(*args), 'candidate': proposed.predict(*args),
    }
    return detail if registry.record_shadow_window(area, candidate, revision, detail) else None
