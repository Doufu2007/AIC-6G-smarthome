"""Offline virtual curtain trials. Never represents measurements from a physical room."""
from collections import defaultdict
import json
from pathlib import Path
import random

from test_csi_acceptance import CaptureAcceptanceTests
from sensing_experiment import compare_drift_rounds, load_capture


def run():
    fixture = CaptureAcceptanceTests()
    fixture.setUp()
    batches = defaultdict(list)
    rng = random.Random(1215)
    try:
        for trial in fixture.trials:
            path = fixture.capture(trial)
            batch = trial['batch']
            stage = int(batch.split('-')[-1]) // 2
            raw = path.with_suffix('').with_suffix('.csv')
            # Independent gain, background and noise shifts across virtual placements.
            rows = raw.read_text('utf8').splitlines()
            for i, row in enumerate(rows):
                header, samples = row.split('"')[:2]
                iq = json.loads(samples)
                iq[1] = round(iq[1] * (1 - stage * .12) + stage * 2 + rng.uniform(-stage, stage))
                rows[i] = header + '"' + json.dumps(iq, separators=(',', ':')) + '"'
            raw.write_text('\n'.join(rows) + '\n', encoding='utf8')
            batches[batch].append(load_capture(path, window_seconds=2, source='fixture'))
        report = fixture.run_report('--fixture')
        if report.returncode:
            raise RuntimeError(report.stderr)
        groups = [batches[k] for k in sorted(batches)]
        assert len(groups) == 8 and all(len(group) == 12 for group in groups)
        stages = [dict(name=f'drift-{i}', pool=groups[i*2-1], holdout=groups[i*2])
                  for i in range(1, 4)]
        drift = compare_drift_rounds(groups[0], stages, groups[-1], area='书房', budget=4, seed=42)
        return dict(source='synthetic', hardware_connected=False, noise_seed=1215,
                    split_batches=sorted(batches), capture=json.loads(report.stdout), drift=drift)
    finally:
        fixture.doCleanups()


if __name__ == '__main__':
    print(json.dumps(run(), ensure_ascii=False, indent=2))

