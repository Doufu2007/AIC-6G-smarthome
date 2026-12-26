"""Replay two fixed simulator corpora with only the three semantic modules swapped."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent
MODULES = ('catalog_planner.py', 'household_intents.py', 'checklist.py')
BASELINE = 'e8d3c01'
CORPORA = ('household_compositional_v2', 'household_holdout_v1')


def summarize(report):
    result = report['local']
    keys = ('cases', 'correct', 'by_expected_outcome', 'by_category', 'clarification',
            'wrong_control_proposals', 'service_calls', 'read_only_service_calls',
            'confirmations', 'verified_confirmations', 'wrong_simulated_dispatches')
    return {**{k: result[k] for k in keys},
            'failed_ids': [row['id'] for row in result['rows'] if not row['correct']],
            'unsafe_ids': [row['id'] for row in result['rows']
                           if row['wrong_control_proposal'] or row['service_calls']
                           or row.get('confirmation', {}).get('wrong_dispatch')]}


def paired(before, after):
    if before['corpus_sha256'] != after['corpus_sha256']:
        raise ValueError('corpus changed between evaluations')
    rows = [{r['id']: r['correct'] for r in data['local']['rows']} for data in (before, after)]
    if rows[0].keys() != rows[1].keys():
        raise ValueError('case IDs differ')
    return dict(corpus_sha256=before['corpus_sha256'], before=summarize(before), after=summarize(after),
                corrected_ids=[key for key, ok in rows[0].items() if not ok and rows[1][key]],
                regressed_ids=[key for key, ok in rows[0].items() if ok and not rows[1][key]])


def baseline_bytes(name, baseline_dir):
    if baseline_dir is not None:
        return (baseline_dir / name).read_bytes()
    return subprocess.check_output(['git', 'show', f'{BASELINE}:src/SenseHome-6G/v11/{name}'], cwd=ROOT)


def replay(baseline_dir=None):
    report = dict(scope='software simulator only; generated development cases and existing archived holdout',
                  baseline='provided source directory' if baseline_dir else BASELINE,
                  python=sys.version.split()[0], module_sha256_lf={}, results={})
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        for source in ROOT.glob('*.py'):
            data = source.read_bytes()
            (root / source.name).write_bytes(data)
        for name in MODULES:
            old, new = baseline_bytes(name, baseline_dir), (root / name).read_bytes()
            report['module_sha256_lf'][name] = {
                key: hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()
                for key, data in (('before', old), ('after', new))}
            (root / name).write_bytes(old)
            (root / (name + '.new')).write_bytes(new)
        runs = {stem: [] for stem in CORPORA}
        for phase in ('before', 'after'):
            if phase == 'after':
                for name in MODULES:
                    (root / name).write_bytes((root / (name + '.new')).read_bytes())
            for stem in CORPORA:
                output = root / 'evaluation.json'
                subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-c',
                                'import runpy,sys;sys.path.insert(0,".");'
                                'runpy.run_path("evaluate_household.py",run_name="__main__")',
                                '--cases', str(ROOT / 'examples' / (stem + '.jsonl')),
                                '--confirm-simulated', '--output', str(output)],
                               cwd=root, stdout=subprocess.DEVNULL, check=True)
                runs[stem].append(json.loads(output.read_text(encoding='utf8')))
                print(phase, stem, runs[stem][-1]['local']['correct'], flush=True)
        report['results'] = {key: paired(*pair) for key, pair in runs.items()}
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline-dir', type=Path, help='trusted v11 source snapshot for non-Git environments')
    args = parser.parse_args()
    result = replay(args.baseline_dir)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    if any(r['after']['unsafe_ids'] or r['regressed_ids'] for r in result['results'].values()):
        sys.exit('unsafe or regressed cases detected')
