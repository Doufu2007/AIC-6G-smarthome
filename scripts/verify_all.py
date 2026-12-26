"""One-click full-project verification runner for SenseHome (Huawei ICT Track 2).

Runs every automated check in the repository from a single command:
  1. Python syntax compilation check on all key modules
  2. v11 unit & integration test suite
  3. AgentArts asset tests (run_eval, run_ablation, capture_evidence, verify_gateway)
  4. 50-case frozen local regression & real v11.0-vs-v11.1 code-path ablation
  5. Local 6-scenario evidence capture verification

Usage:
    python -X utf8 -B scripts/verify_all.py
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parent.parent
V11_DIR = ROOT / 'src' / 'SenseHome-6G' / 'v11'


def _run_step(name: str, cmd: list[str], *, cwd: Path = ROOT) -> dict:
    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding='utf-8', errors='replace')
    elapsed_s = round(time.perf_counter() - started, 2)
    lines = (proc.stdout + '\n' + proc.stderr).strip().splitlines()
    tail = '\n'.join(lines[-(35 if proc.returncode else 6):])
    return {
        'step': name,
        'passed': proc.returncode == 0,
        'exit_code': proc.returncode,
        'elapsed_s': elapsed_s,
        'summary': tail,
    }


def main() -> int:
    py = sys.executable
    with tempfile.TemporaryDirectory() as tmp_ev:
        steps = [
            ('py_compile', [
                py, '-X', 'utf8', '-B', '-m', 'py_compile',
                'src/SenseHome-6G/v11/checklist.py',
                'src/SenseHome-6G/v11/mcp_server.py',
                'src/SenseHome-6G/v11/agentarts.py',
                'src/SenseHome-6G/v11/controller.py',
                'src/SenseHome-6G/v11/inventory.py',
                'src/SenseHome-6G/v11/web_demo.py',
                'src/SenseHome-6G/v11/household_intents.py',
                'src/SenseHome-6G/v11/evaluate_household.py',
                'src/SenseHome-6G/v11/ha_registry.py',
                'src/SenseHome-6G/v11/sensing_runtime.py',
                'src/SenseHome-6G/v11/rsi.py',
                'agentarts_assets/run_eval.py',
                'agentarts_assets/run_ablation.py',
                'agentarts_assets/capture_evidence.py',
                'agentarts_assets/deploy/linux/verify_gateway.py',
                'agentarts_assets/deploy/linux/verify_agentarts.py',
                'docs/build_pitch_deck.py',
            ], ROOT),
            ('experiment_tests', [py, '-X', 'utf8', '-B', '-m', 'unittest', 'discover',
                                  '-s', 'scripts', '-p', 'test_*.py'], ROOT),
            ('v11_unit_tests', [py, '-X', 'utf8', '-B', '-m', 'unittest', 'discover', '-s', 'tests', '-q'], V11_DIR),
            ('assets_and_deploy_tests', [
                py, '-X', 'utf8', '-B', '-m', 'unittest',
                'agentarts_assets/tests/test_run_eval.py',
                'agentarts_assets/tests/test_ablation_and_evidence.py',
                'agentarts_assets/deploy/linux/test_verify_gateway.py',
                'agentarts_assets/deploy/linux/test_verify_agentarts.py',
                '-q',
            ], ROOT),
            ('eval_50_local', [py, '-X', 'utf8', '-B', 'agentarts_assets/run_eval.py', '--output-dir', tmp_ev], ROOT),
            ('ablation_v11_0_vs_v11_1', [py, '-X', 'utf8', '-B', 'agentarts_assets/run_ablation.py', '--output-dir', tmp_ev], ROOT),
            ('evidence_capture_local', [
                py, '-X', 'utf8', '-B', 'agentarts_assets/capture_evidence.py', '--output-dir', tmp_ev,
            ], ROOT),
            ('household_development_cases', [
                py, '-X', 'utf8', '-B', 'src/SenseHome-6G/v11/evaluate_household.py',
                '--output', str(Path(tmp_ev) / 'household-development.json'), '--require-all', '--confirm-simulated',
            ], ROOT),
        ]

        for corpus in ('household_compositional_v2', 'household_audit_24'):
            steps.append((corpus, [py, '-X', 'utf8', '-B', 'src/SenseHome-6G/v11/evaluate_household.py',
                '--cases', str(V11_DIR / 'examples' / (corpus+'.jsonl')),
                '--output', str(Path(tmp_ev)/(corpus+'.json')), '--confirm-simulated', '--require-all'], ROOT))
        results = [_run_step(name, cmd, cwd=cwd) for name, cmd, cwd in steps]

    overall = all(r['passed'] for r in results)
    print(json.dumps({
        'overall': 'PASS' if overall else 'FAIL',
        'steps': results,
    }, ensure_ascii=False, indent=2))
    return 0 if overall else 1


if __name__ == '__main__':
    raise SystemExit(main())
