"""Evaluate and manage room-scoped CSI models from local capture manifests."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from time import perf_counter

from evaluate_csi import load_capture
from sensing import ActionStateModel, OfflineModelTrial, Transition


def _encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_encoded(value).encode('utf-8')).hexdigest()


def validate_capture_splits(area, splits):
    sample_ids, captures, batches = set(), set(), set()
    for split in splits:
        if not split:
            raise ValueError('Each split requires at least one capture')
        current_batches = set()
        for row, detail in split:
            if detail.get('area_id') != area:
                raise ValueError('Capture area does not match the model area')
            batch, capture = detail['batch'], detail['raw_csi_sha256']
            if batch in batches:
                raise ValueError('A capture batch cannot appear in different splits')
            if row.sample_id in sample_ids or capture in captures:
                raise ValueError('Duplicate trial or raw capture content')
            current_batches.add(batch)
            sample_ids.add(row.sample_id)
            captures.add(capture)
        batches.update(current_batches)


def _model_spec(samples, *, use_csi, window_seconds):
    if type(window_seconds) not in (int, float) or not math.isfinite(window_seconds) or not 0 < window_seconds <= 600:
        raise ValueError('Invalid action window')
    return {
        'use_csi': use_csi,
        'window_seconds': window_seconds,
        'training': [
            {'transition': asdict(row), 'batch': item['batch'], 'raw_csi_sha256': item['raw_csi_sha256']}
            for row, item in samples
        ],
    }


def _model(version, spec):
    return ActionStateModel(version, (Transition(**item['transition']) for item in spec['training']),
                            use_csi=spec['use_csi'])


def _approval(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError(f'Invalid {field}')
    return value.strip()


class ModelRegistry:
    """SQLite-backed local approvals, with revision-bound eligibility checks."""

    def __init__(self, path, *, readonly=False):
        self.path = Path(path)
        self.readonly = readonly
        if readonly:
            return
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sensing_models (
                    area TEXT, version TEXT, spec TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY (area, version)
                );
                CREATE TABLE IF NOT EXISTS sensing_active (
                    area TEXT PRIMARY KEY, version TEXT NOT NULL, prior TEXT, revision INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sensing_events (
                    id INTEGER PRIMARY KEY, area TEXT NOT NULL, operation TEXT NOT NULL,
                    version TEXT NOT NULL, revision INTEGER NOT NULL, detail TEXT NOT NULL,
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS sensing_shadow_windows (
                    area TEXT NOT NULL, candidate TEXT NOT NULL, revision INTEGER NOT NULL,
                    observed_at TEXT NOT NULL, detail TEXT NOT NULL,
                    PRIMARY KEY (area, candidate, revision, observed_at)
                );
            """)

    @contextmanager
    def _db(self, *, write=False):
        if write and self.readonly:
            raise ValueError('Model registry is read-only')
        location = self.path.resolve().as_uri() + '?mode=ro' if self.readonly else self.path
        with closing(sqlite3.connect(location, timeout=10, uri=self.readonly)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    @staticmethod
    def _active(db, area):
        return db.execute('SELECT version, prior, revision FROM sensing_active WHERE area=?', (area,)).fetchone()

    @staticmethod
    def _spec(db, area, version):
        row = db.execute('SELECT spec FROM sensing_models WHERE area=? AND version=?', (area, version)).fetchone()
        return json.loads(row['spec'])

    @staticmethod
    def _record(db, area, operation, version, revision, detail):
        db.execute('INSERT INTO sensing_events(area,operation,version,revision,detail) VALUES(?,?,?,?,?)',
                   (area, operation, version, revision, _encoded(detail)))

    @staticmethod
    def _save_spec(db, area, version, spec):
        existing = db.execute('SELECT digest FROM sensing_models WHERE area=? AND version=?',
                              (area, version)).fetchone()
        digest = _digest(spec)
        if existing is not None:
            if existing['digest'] != digest:
                raise ValueError('An existing model version has different data')
        else:
            db.execute('INSERT INTO sensing_models VALUES(?,?,?,?)', (area, version, _encoded(spec), digest))

    def initialize(self, area, version, training, *, operator, window_seconds=2.0):
        area, version, operator = (_approval(value, label) for value, label in
                                   ((area, 'area'), (version, 'version'), (operator, 'operator')))
        validate_capture_splits(area, (training,))
        spec = _model_spec(training, use_csi=False, window_seconds=window_seconds)
        with self._db(write=True) as db:
            if self._active(db, area) is not None:
                raise ValueError('This area already has an active version')
            self._save_spec(db, area, version, spec)
            db.execute('INSERT INTO sensing_active VALUES(?,?,NULL,0)', (area, version))
            self._record(db, area, 'initialize', version, 0,
                         {'operator': operator, 'training_digest': _digest(spec)})

    def evaluate(self, area, version, training, fixed, holdout, shadow, *, max_model_ms, window_seconds=2.0):
        _approval(version, 'version')
        if type(max_model_ms) not in (int, float) or not math.isfinite(max_model_ms) or max_model_ms <= 0:
            raise ValueError('Prediction latency budget must be positive')
        validate_capture_splits(area, (training, fixed, holdout, shadow))
        candidate_spec = _model_spec(training, use_csi=True, window_seconds=window_seconds)
        with self._db() as db:
            active = self._active(db, area)
            if active is None:
                raise ValueError('Initialize a baseline for this area before evaluating')
            baseline_spec = self._spec(db, area, active['version'])
        if baseline_spec['window_seconds'] != window_seconds:
            raise ValueError('Candidate and baseline must use the same frozen action window')
        baseline_train = baseline_spec['training']
        for row, item in (*fixed, *holdout, *shadow):
            if any(row.sample_id == known['transition']['sample_id'] or item['batch'] == known['batch']
                   or item['raw_csi_sha256'] == known['raw_csi_sha256'] for known in baseline_train):
                raise ValueError('Evaluation data overlaps active baseline training')
        baseline = _model(active['version'], baseline_spec)
        candidate = _model(version, candidate_spec)
        samples = {'fixed': fixed, 'holdout': holdout, 'shadow': shadow}
        evaluations = {}
        for name, records in samples.items():
            trial = OfflineModelTrial(baseline, [row for row, _ in records])
            scored = trial.evaluate_candidate(candidate)
            peak_ms = 0.0
            incorrect = baseline_incorrect = 0
            for row, _ in records:
                args = row.state, row.action, row.csi_status
                started = perf_counter()
                predicted = candidate.predict(*args)['predicted_state']
                peak_ms = max(peak_ms, (perf_counter() - started) * 1000)
                incorrect += predicted not in ('unknown', row.next_state)
                baseline_incorrect += baseline.predict(*args)['predicted_state'] not in ('unknown', row.next_state)
            evaluations[name] = {
                **scored, 'max_model_ms': peak_ms, 'wrong': incorrect, 'baseline_wrong': baseline_incorrect,
                'dataset_digest': _digest([asdict(row) | detail for row, detail in records]),
            }
        eligible = (evaluations['holdout']['eligible']
                    and evaluations['fixed']['candidate_correct'] == len(fixed)
                    and all(not item['regression_ids'] and item['wrong'] <= item['baseline_wrong']
                            and item['max_model_ms'] <= max_model_ms for item in evaluations.values()))
        result = {'eligible': eligible, 'baseline_version': active['version'],
                  'max_model_ms': max_model_ms, 'training_digest': _digest(candidate_spec),
                  'splits': evaluations}
        with self._db(write=True) as db:
            if self._active(db, area)['revision'] != active['revision']:
                raise ValueError('Active version changed during evaluation. Evaluate against it again.')
            self._save_spec(db, area, version, candidate_spec)
            self._record(db, area, 'evaluate', version, active['revision'], result)
        return result

    def promote(self, area, version, *, operator):
        operator = _approval(operator, 'operator')
        with self._db(write=True) as db:
            active = self._active(db, area)
            record = None if active is None else db.execute(
                """SELECT detail FROM sensing_events
                   WHERE area=? AND operation='evaluate' AND version=? AND revision=? ORDER BY id DESC LIMIT 1""",
                (area, version, active['revision']),
            ).fetchone()
            if record is None or not json.loads(record['detail'])['eligible']:
                raise ValueError('Promotion requires an eligible evaluation against the active revision')
            revision = active['revision'] + 1
            db.execute('UPDATE sensing_active SET version=?,prior=?,revision=? WHERE area=?',
                       (version, active['version'], revision, area))
            self._record(db, area, 'promote', version, revision, {'operator': operator, 'prior': active['version']})

    def rollback(self, area, *, operator, reason):
        operator = _approval(operator, 'operator')
        reason = _approval(reason, 'reason')
        with self._db(write=True) as db:
            active = self._active(db, area)
            if active is None or active['prior'] is None:
                raise ValueError('No previous active model for this area')
            revision = active['revision'] + 1
            db.execute('UPDATE sensing_active SET version=?,prior=NULL,revision=? WHERE area=?',
                       (active['prior'], revision, area))
            self._record(db, area, 'rollback', active['prior'], revision,
                         {'operator': operator, 'reason': reason, 'rolled_back': active['version']})

    def record_runtime_check(self, area, version, observation_id, result):
        """Retire an approved candidate after three consecutive verified conflicts."""
        _approval(observation_id, 'observation')
        if result not in ('conflict', 'corroborated'):
            raise ValueError('Runtime checks require an independent position result')
        with self._db(write=True) as db:
            active = self._active(db, area)
            if active is None or active['version'] != version or active['prior'] is None:
                return False
            latest = db.execute(
                '''SELECT detail FROM sensing_events WHERE area=? AND operation='runtime_position_check'
                   AND revision=? ORDER BY id DESC LIMIT 1''',
                (area, active['revision']),
            ).fetchone()
            previous = json.loads(latest['detail']) if latest else {}
            if observation_id <= previous.get('observation_id', ''):
                return False
            streak = previous.get('conflict_streak', 0) + 1 if result == 'conflict' else 0
            self._record(db, area, 'runtime_position_check', version, active['revision'],
                         dict(observation_id=observation_id, status=result, conflict_streak=streak))
            if streak < 3:
                return False
            revision = active['revision'] + 1
            db.execute('UPDATE sensing_active SET version=?,prior=NULL,revision=? WHERE area=?',
                       (active['prior'], revision, area))
            self._record(db, area, 'rollback', active['prior'], revision,
                         {'operator': 'local-position-monitor', 'reason': 'three_verified_position_conflicts',
                          'rolled_back': version})
            return True

    def predict(self, area, state, action, csi_status, *, window_seconds=None, expected_version=None):
        with self._db() as db:
            active = self._active(db, area)
            if active is None or (expected_version is not None and active['version'] != expected_version):
                return None
            spec = self._spec(db, area, active['version'])
        if window_seconds is not None and spec['window_seconds'] != window_seconds:
            return None
        return _model(active['version'], spec).predict(state, action, csi_status)

    def shadow_pair(self, area, candidate):
        """Freeze model versions for an evaluated candidate and the current baseline."""
        with self._db() as db:
            active = self._active(db, area)
            if active is None or active['version'] == candidate:
                raise ValueError('Shadow monitoring requires a candidate distinct from the active version')
            evaluated = db.execute(
                """SELECT 1 FROM sensing_events WHERE area=? AND version=? AND revision=?
                   AND operation='evaluate' LIMIT 1""",
                (area, candidate, active['revision']),
            ).fetchone()
            if evaluated is None:
                raise ValueError('Evaluate the shadow candidate against the current active revision first')
            baseline_spec = self._spec(db, area, active['version'])
            candidate_spec = self._spec(db, area, candidate)
        return (active['revision'], baseline_spec['window_seconds'], _model(active['version'], baseline_spec),
                _model(candidate, candidate_spec))

    def record_shadow_window(self, area, candidate, revision, detail):
        """Keep a paired window only while its baseline revision is current."""
        with self._db(write=True) as db:
            active = self._active(db, area)
            if active is None or active['revision'] != revision:
                return False
            result = db.execute(
                'INSERT OR IGNORE INTO sensing_shadow_windows VALUES(?,?,?,?,?)',
                (area, candidate, revision, detail['observed_at'], _encoded(detail)),
            )
            return bool(result.rowcount)

    def shadow_report(self, area, candidate, *, include_windows=False):
        summaries = {}
        with self._db() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sensing_shadow_windows'").fetchone() is None:
                return []
            windows = db.execute(
                """SELECT revision, detail FROM sensing_shadow_windows
                   WHERE area=? AND candidate=? ORDER BY revision, observed_at""",
                (area, candidate),
            )
            for window in windows:
                row = json.loads(window['detail'])
                revision = window['revision']
                if revision not in summaries:
                    summaries[revision] = {
                        'revision': revision, 'baseline_version': row['baseline']['model_version'],
                        'candidate_version': candidate, 'windows': 0, 'labeled': 0, 'missing_reference': 0,
                        'missing_csi': 0,
                        'baseline_correct': 0, 'candidate_correct': 0, 'baseline_only_correct': 0,
                        'candidate_only_correct': 0, 'baseline_unknown': 0, 'candidate_unknown': 0,
                    }
                    if include_windows:
                        summaries[revision]['rows'] = []
                report = summaries[revision]
                report['windows'] += 1
                report['missing_csi'] += row['baseline']['csi_status'] == 'missing'
                truth = row['reference'].get('reference_state')
                report['missing_reference'] += truth is None
                if truth is not None:
                    baseline = row['baseline']['predicted_state']
                    proposed = row['candidate']['predicted_state']
                    report['labeled'] += 1
                    report['baseline_correct'] += baseline == truth
                    report['candidate_correct'] += proposed == truth
                    report['baseline_only_correct'] += baseline == truth and proposed != truth
                    report['candidate_only_correct'] += proposed == truth and baseline != truth
                    report['baseline_unknown'] += baseline == 'unknown'
                    report['candidate_unknown'] += proposed == 'unknown'
                if include_windows:
                    report['rows'].append(row)
        return list(summaries.values())

    def report(self, *, audit=False):
        with self._db() as db:
            areas = {row['area']: {'active_version': row['version'], 'prior_version': row['prior'],
                                   'history': []}
                     for row in db.execute('SELECT * FROM sensing_active ORDER BY area')}
            events = ('SELECT * FROM sensing_events ORDER BY id' if audit else """
                SELECT area,operation,version,revision,detail,recorded_at FROM (
                    SELECT *,row_number() OVER (PARTITION BY area ORDER BY id DESC) AS rank
                    FROM sensing_events
                ) WHERE rank <= 20 ORDER BY id
            """)
            for row in db.execute(events):
                detail = json.loads(row['detail'])
                if not audit:
                    detail = {'eligible': detail['eligible']} if 'eligible' in detail else {}
                areas[row['area']]['history'].append(
                    {'operation': row['operation'], 'version': row['version'], 'recorded_at': row['recorded_at'],
                     'revision': row['revision'], **detail})
        return {'scope': 'local_sensing_versions', 'areas': areas}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('baseline', 'evaluate', 'promote', 'rollback'):
        command = commands.add_parser(name)
        command.add_argument('--area', required=True)
        if name in ('baseline', 'promote', 'rollback'):
            command.add_argument('--operator', required=True)
        if name != 'rollback':
            command.add_argument('--version', required=True)
        if name in ('baseline', 'evaluate'):
            command.add_argument('--train', nargs='+', type=Path, required=True)
            command.add_argument('--window-seconds', type=float, default=2.0)
        if name == 'evaluate':
            command.add_argument('--fixed', nargs='+', type=Path, required=True)
            command.add_argument('--holdout', nargs='+', type=Path, required=True)
            command.add_argument('--shadow', nargs='+', type=Path, required=True)
            command.add_argument('--max-model-ms', type=float, required=True)
        if name == 'rollback':
            command.add_argument('--reason', required=True)
    commands.add_parser('report')
    args = parser.parse_args()
    try:
        registry = ModelRegistry(args.db)
        if args.command in ('baseline', 'evaluate'):
            def captures(paths):
                return [load_capture(path, window_seconds=args.window_seconds) for path in paths]
            if args.command == 'baseline':
                registry.initialize(args.area, args.version, captures(args.train),
                                    operator=args.operator, window_seconds=args.window_seconds)
            else:
                result = registry.evaluate(args.area, args.version, captures(args.train), captures(args.fixed),
                                           captures(args.holdout), captures(args.shadow),
                                           max_model_ms=args.max_model_ms, window_seconds=args.window_seconds)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return
        elif args.command == 'promote':
            registry.promote(args.area, args.version, operator=args.operator)
        elif args.command == 'rollback':
            registry.rollback(args.area, operator=args.operator, reason=args.reason)
        print(json.dumps(registry.report(audit=True), ensure_ascii=False, indent=2))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
