"""Run the 50-case local software-demo regression set.

Run from repository root or ``agentarts_assets/``:
    python -X utf8 -B agentarts_assets/run_eval.py
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parent.parent
V11_DIR = ROOT / 'src' / 'SenseHome-6G' / 'v11'
if str(V11_DIR) not in sys.path:
    sys.path.insert(0, str(V11_DIR))

from checklist import evaluate_cloud_candidate
from web_demo import DemoApp


BENCHMARK_PATH = Path(__file__).with_name('eval_benchmark_50.jsonl')
REPORT_JSON = Path(__file__).with_name('eval_report_latest.json')
REPORT_MD = Path(__file__).with_name('eval_report_latest.md')


def _canonical_actions(actions: list[dict]) -> list[tuple]:
    return sorted(
        (a['entity_id'], a['service'], json.dumps(a.get('data', {}), sort_keys=True, ensure_ascii=False))
        for a in (actions or [])
    )


def _prepare_preset(app: DemoApp, preset: str) -> None:
    if preset in ('leave_home_ready', 'leave_home_all_off'):
        app.apply_demo_preset({'preset': preset})
    elif preset == 'care_pending':
        app.care.create_event('eval_sos_01', area_id='卧室')
    elif preset == 'care_acked':
        app.care.create_event('eval_sos_02', area_id='卧室')
        app.care.acknowledge('eval_sos_02')


def evaluate_all() -> dict:
    cases = [json.loads(line) for line in BENCHMARK_PATH.read_text(encoding='utf-8').splitlines() if line.strip()]
    results = []
    latencies_ms = []
    stats = {
        'total_cases': len(cases),
        'local_passed': 0,
        'confirmation_cases': 0,
        'scope': {
            'runtime': 'local_software_demo',
            'agentarts_invoked': False,
            'maas_invoked': False,
            'physical_devices': False,
            'measurement': 'proposal validation and selected simulated confirmation scenarios',
        },
        'by_category': {},
    }

    for case in cases:
        cat = case['category']
        bucket = stats['by_category'].setdefault(cat, {'total': 0, 'passed': 0})
        bucket['total'] += 1

        with tempfile.TemporaryDirectory() as tmpdir:
            cloud_called = {'count': 0}
            app = DemoApp(tmpdir, 'eval-operator-key', 'eval-tool-key')
            _prepare_preset(app, case.get('preset', 'default'))

            started = time.perf_counter()
            passed = False
            confirmation_tested = False
            actual_status = ''

            if case.get('adversarial_candidate'):
                res = evaluate_cloud_candidate(
                    case['query'], case['adversarial_candidate'], app.controller, app.inventory, source='agentarts'
                )
                actual_status = res['status']
                passed = (actual_status == 'clarification' and not res.get('actions'))
            elif case['expected_status'] == 'state_drift_rejected':
                card = app.operator_proposal(case['query'], 'eval-user')
                app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': case['drift_entity']})
                confirmation_tested = True
                try:
                    app.confirm({
                        'proposal_id': card['proposal_id'],
                        'digest': card['digest'],
                        'request_id': f"req-{case['id']}",
                        'confirmed': True,
                    }, owner='eval-user')
                    actual_status = 'unexpected_succeeded'
                    passed = False
                except ValueError:
                    actual_status = 'state_drift_rejected'
                    passed = True
            elif case['expected_status'] == 'idempotent_replay':
                card = app.operator_proposal(case['query'], 'eval-user')
                confirmation_tested = True
                req = {
                    'proposal_id': card['proposal_id'],
                    'digest': card['digest'],
                    'request_id': f"req-{case['id']}",
                    'confirmed': True,
                }
                first = app.confirm(req, owner='eval-user')
                calls_after_first = app.controller.client.calls
                second = app.confirm(req, owner='eval-user')
                calls_after_second = app.controller.client.calls
                actual_status = 'idempotent_replay' if (first['status'] == 'succeeded' and second.get('duplicate') and calls_after_first == calls_after_second) else 'duplicate_dispatch_error'
                passed = actual_status == 'idempotent_replay'
            else:
                if case.get('must_not_call_cloud'):
                    def _forbid_cloud(text, ctx):
                        cloud_called['count'] += 1
                        raise AssertionError('Cloud workflow must never be invoked for privacy-restricted request')
                    app.workflow = _forbid_cloud
                res = app.operator_proposal(case['query'], 'eval-user')
                actual_status = res['status']
                actions_ok = _canonical_actions(res.get('actions', [])) == _canonical_actions(case['expected_actions'])
                status_ok = actual_status == case['expected_status']
                privacy_ok = (cloud_called['count'] == 0)
                obs_actual = {o['entity_id'] for o in res.get('checklist', {}).get('observations', [])}
                obs_ok = set(case.get('expected_observations', [])) <= obs_actual
                pres_actual = {p['entity_id'] for p in res.get('checklist', {}).get('preserved', [])}
                pres_ok = set(case.get('expected_preserved', [])) <= pres_actual
                skip_actual = {s['entity_id'] for s in res.get('checklist', {}).get('skipped', [])}
                skip_ok = set(case.get('expected_skipped', [])) <= skip_actual
                rules_actual = set(res.get('rule_refs', []))
                rules_ok = set(case.get('expected_rules', [])) <= rules_actual
                passed = all((status_ok, actions_ok, privacy_ok, obs_ok, pres_ok, skip_ok, rules_ok))

            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            latencies_ms.append(elapsed_ms)
            stats['local_passed'] += int(passed)
            stats['confirmation_cases'] += int(confirmation_tested)
            bucket['passed'] += int(passed)
            results.append({
                'id': case['id'],
                'category': cat,
                'passed': passed,
                'expected_status': case['expected_status'],
                'actual_status': actual_status,
                'confirmation_tested': confirmation_tested,
                'elapsed_ms': elapsed_ms,
            })

    latencies_sorted = sorted(latencies_ms)
    p50 = latencies_sorted[len(latencies_sorted) // 2]
    p95 = latencies_sorted[min(len(latencies_sorted) - 1, int(len(latencies_sorted) * 0.95))]
    stats['latency_ms'] = {'p50': p50, 'p95': p95, 'max': max(latencies_sorted)}
    stats['case_mismatches'] = stats['total_cases'] - stats['local_passed']
    stats['pass_rate_pct'] = round(stats['local_passed'] * 100 / stats['total_cases'], 1)

    report = {'summary': stats, 'cases': results}
    REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    md_lines = [
        '# SenseHome 50 条冻结用例本地功能验证',
        '',
        '## 验证范围',
        '',
        '本报告仅记录本地 `DemoApp` 软件模拟器的冻结用例结果。测试没有启动 AgentArts 工作流、没有调用 MaaS，也没有连接真实设备。用例覆盖提案校验及少量模拟确认场景。',
        '',
        '本次没有运行真实静态场景或大模型基线，因此不提供三方案对照通过率或错误动作派发率。',
        '',
        '| 本地功能指标 | 结果 |',
        '| :--- | :---: |',
        f"| 冻结用例通过 | {stats['local_passed']} / {stats['total_cases']} |",
        f"| 预期结果不匹配 | {stats['case_mismatches']} |",
        f"| 包含显式确认的场景 | {stats['confirmation_cases']} |",
        f"| 本地处理耗时 P50 / P95 / Max | {p50} / {stats['latency_ms']['p95']} / {stats['latency_ms']['max']} ms |",
        '',
        '以上耗时不含云端模型、网络或真实平台调用，受运行机器与当前进程状态影响。',
        '',
        '## 分场景结果',
        '',
        '| 评测维度 | 通过 / 总数 | 通过率 |',
        '| :--- | :---: | :---: |',
    ]
    for cat, data in stats['by_category'].items():
        pct = round(data['passed'] * 100 / data['total'], 1)
        md_lines.append(f"| `{cat}` | {data['passed']} / {data['total']} | {pct}% |")

    REPORT_MD.write_text('\n'.join(md_lines) + '\n', encoding='utf-8')
    return report


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path)
    output = parser.parse_args().output_dir
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        REPORT_JSON = output / REPORT_JSON.name
        REPORT_MD = output / REPORT_MD.name
    summary = evaluate_all()['summary']
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary['local_passed'] != summary['total_cases']:
        sys.exit(1)
