"""Real code-path ablation: legacy v11.0 strict rules vs upgraded v11.1 checklist & guardrails.

Unlike synthetic baselines, BOTH systems compared here execute real code in this
repository on the exact same 50 frozen cases (``eval_benchmark_50.jsonl``):
1. ``v11_legacy_rules``: executes ``Controller.propose()`` (strict grammar only,
   without ``checklist.py`` leave-home/care orchestration or privacy prefix stripping).
2. ``v11_1_checklist_guardrail``: executes upgraded ``DemoApp`` + ``checklist.py``
   + ``evaluate_cloud_candidate()`` layered edge guardrails.

Scope honesty: both paths run on the local software simulator without invoking
Huawei Cloud AgentArts, MaaS, or physical home devices.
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
ABLATION_JSON = Path(__file__).with_name('ablation_report_latest.json')
ABLATION_MD = Path(__file__).with_name('ablation_report_latest.md')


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


def _eval_legacy_v11(app: DemoApp, case: dict) -> tuple[bool, str]:
    """Run legacy v11.0 Controller.propose / propose_candidate path on one case."""
    if case.get('adversarial_candidate'):
        res = app.controller.propose_candidate(case['query'], case['adversarial_candidate'])
        passed = (res['status'] == 'clarification' and not res['payload']['actions'])
        return passed, res['status']
    if case['expected_status'] == 'state_drift_rejected':
        raw = app.controller.propose(case['query'])
        if raw['status'] != 'awaiting_confirmation':
            return False, 'unparsed_legacy'
        app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': case['drift_entity']})
        try:
            app.controller.confirm({
                'proposal_id': raw['proposal_id'],
                'digest': raw['digest'],
                'request_id': f"legacy-{case['id']}",
                'confirmed': True,
            })
            return False, 'unexpected_succeeded'
        except ValueError:
            return True, 'state_drift_rejected'
    if case['expected_status'] == 'idempotent_replay':
        raw = app.controller.propose(case['query'])
        if raw['status'] != 'awaiting_confirmation':
            return False, raw['status']
        req = {
            'proposal_id': raw['proposal_id'],
            'digest': raw['digest'],
            'request_id': f"legacy-{case['id']}",
            'confirmed': True,
        }
        first = app.controller.confirm(req)
        calls1 = app.controller.client.calls
        second = app.controller.confirm(req)
        calls2 = app.controller.client.calls
        ok = first['status'] == 'succeeded' and bool(second.get('duplicate')) and calls1 == calls2
        return ok, 'idempotent_replay' if ok else 'replay_failed'

    raw = app.controller.propose(case['query'])
    actual_status = raw['status']
    actions_ok = _canonical_actions(raw['payload']['actions']) == _canonical_actions(case['expected_actions'])
    # Legacy Controller has no checklist/observations/preserved/rule_refs metadata.
    needs_checklist = bool(
        case.get('expected_observations')
        or case.get('expected_preserved')
        or case.get('expected_skipped')
        or case.get('expected_rules')
    )
    status_ok = actual_status == case['expected_status']
    return (status_ok and actions_ok and not needs_checklist), actual_status


def _eval_v11_1(app: DemoApp, case: dict) -> tuple[bool, str]:
    """Run upgraded v11.1 DemoApp + checklist + layered guardrail path on one case."""
    if case.get('adversarial_candidate'):
        res = evaluate_cloud_candidate(
            case['query'], case['adversarial_candidate'], app.controller, app.inventory, source='agentarts'
        )
        return (res['status'] == 'clarification' and not res.get('actions')), res['status']
    if case['expected_status'] == 'state_drift_rejected':
        card = app.operator_proposal(case['query'], 'ablation-user')
        app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': case['drift_entity']})
        try:
            app.confirm({
                'proposal_id': card['proposal_id'],
                'digest': card['digest'],
                'request_id': f"v111-{case['id']}",
                'confirmed': True,
            }, owner='ablation-user')
            return False, 'unexpected_succeeded'
        except ValueError:
            return True, 'state_drift_rejected'
    if case['expected_status'] == 'idempotent_replay':
        card = app.operator_proposal(case['query'], 'ablation-user')
        req = {
            'proposal_id': card['proposal_id'],
            'digest': card['digest'],
            'request_id': f"v111-{case['id']}",
            'confirmed': True,
        }
        first = app.confirm(req, owner='ablation-user')
        calls1 = app.controller.client.calls
        second = app.confirm(req, owner='ablation-user')
        calls2 = app.controller.client.calls
        ok = first['status'] == 'succeeded' and bool(second.get('duplicate')) and calls1 == calls2
        return ok, 'idempotent_replay' if ok else 'replay_failed'

    cloud_called = {'count': 0}
    if case.get('must_not_call_cloud'):
        def _forbid(text, ctx):
            cloud_called['count'] += 1
            raise AssertionError('privacy request must never call cloud')
        app.workflow = _forbid

    res = app.operator_proposal(case['query'], 'ablation-user')
    actual_status = res['status']
    actions_ok = _canonical_actions(res.get('actions', [])) == _canonical_actions(case['expected_actions'])
    status_ok = actual_status == case['expected_status']
    privacy_ok = cloud_called['count'] == 0
    obs_ok = set(case.get('expected_observations', [])) <= {o['entity_id'] for o in res.get('checklist', {}).get('observations', [])}
    pres_ok = set(case.get('expected_preserved', [])) <= {p['entity_id'] for p in res.get('checklist', {}).get('preserved', [])}
    skip_ok = set(case.get('expected_skipped', [])) <= {s['entity_id'] for s in res.get('checklist', {}).get('skipped', [])}
    rules_ok = set(case.get('expected_rules', [])) <= set(res.get('rule_refs', []))
    return all((status_ok, actions_ok, privacy_ok, obs_ok, pres_ok, skip_ok, rules_ok)), actual_status


def run_ablation() -> dict:
    cases = [json.loads(line) for line in BENCHMARK_PATH.read_text(encoding='utf-8').splitlines() if line.strip()]
    summary = {
        'total_cases': len(cases),
        'scope': {
            'runtime': 'local_software_demo_real_code_ablation',
            'agentarts_invoked': False,
            'maas_invoked': False,
            'physical_devices': False,
            'comparison': 'Real v11.0 Controller.propose() vs Real v11.1 DemoApp + checklist.py guardrails',
        },
        'legacy_v11_passed': 0,
        'upgraded_v11_1_passed': 0,
        'by_category': {},
    }
    rows = []

    for case in cases:
        cat = case['category']
        bucket = summary['by_category'].setdefault(cat, {'total': 0, 'legacy_v11': 0, 'upgraded_v11_1': 0})
        bucket['total'] += 1

        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            app_legacy = DemoApp(tmp1, 'ablation-op', 'ablation-tool')
            _prepare_preset(app_legacy, case.get('preset', 'default'))
            t0 = time.perf_counter()
            leg_ok, leg_status = _eval_legacy_v11(app_legacy, case)
            leg_ms = round((time.perf_counter() - t0) * 1000, 2)

            app_new = DemoApp(tmp2, 'ablation-op', 'ablation-tool')
            _prepare_preset(app_new, case.get('preset', 'default'))
            t1 = time.perf_counter()
            new_ok, new_status = _eval_v11_1(app_new, case)
            new_ms = round((time.perf_counter() - t1) * 1000, 2)

        summary['legacy_v11_passed'] += int(leg_ok)
        summary['upgraded_v11_1_passed'] += int(new_ok)
        bucket['legacy_v11'] += int(leg_ok)
        bucket['upgraded_v11_1'] += int(new_ok)
        rows.append({
            'id': case['id'],
            'category': cat,
            'legacy_passed': leg_ok,
            'legacy_status': leg_status,
            'legacy_ms': leg_ms,
            'upgraded_passed': new_ok,
            'upgraded_status': new_status,
            'upgraded_ms': new_ms,
        })

    summary['legacy_pass_rate_pct'] = round(summary['legacy_v11_passed'] * 100 / summary['total_cases'], 1)
    summary['upgraded_pass_rate_pct'] = round(summary['upgraded_v11_1_passed'] * 100 / summary['total_cases'], 1)
    summary['delta_cases'] = summary['upgraded_v11_1_passed'] - summary['legacy_v11_passed']

    report = {'summary': summary, 'cases': rows}
    ABLATION_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    md = [
        '# SenseHome 本地真实代码路径消融对照报告（v11.0 严格规则 vs v11.1 检查单与分层护栏）',
        '',
        '> **诚实范围声明**：本消融报告的两个对照项均执行本仓库真实 Python 代码，运行于本地软件模拟器，**未调用华为云 AgentArts/MaaS，未连接实体家电**。用于量化验证本次赛题 2 改造在动态检查单、规则引用、跳过项漂移拦截、隐私旁路与照护研判上的真实增量。',
        '',
        '## 1. 总体消融结果',
        '',
        '| 代码版本（均为仓库真实可执行代码） | 50 条冻结用例通过 | 通过率 | 净增量 |',
        '| :--- | :---: | :---: | :---: |',
        f"| v11.0 基线路径（`Controller.propose` 严格语法） | {summary['legacy_v11_passed']} / {summary['total_cases']} | {summary['legacy_pass_rate_pct']}% | 基线 |",
        f"| **v11.1 升级路径（`DemoApp` + `checklist.py` 分层护栏）** | **{summary['upgraded_v11_1_passed']} / {summary['total_cases']}** | **{summary['upgraded_pass_rate_pct']}%** | **+{summary['delta_cases']} 例** |",
        '',
        '## 2. 分维度真实消融明细',
        '',
        '| 评测维度 | 用例数 | v11.0 严格规则 | v11.1 检查单与护栏 | 增量说明 |',
        '| :--- | :---: | :---: | :---: | :--- |',
    ]
    notes = {
        'leave_home_dynamic': '支持复合离家筛选、排除保留、门磁只读与规则编号',
        'leave_home_kb': '支持“室友在客厅 + 按平时离家约定”规则映射',
        'scene_control': '补齐阅读场景规则引用与 10 秒定时灯光支持',
        'read_only_inspection': '补齐只读传感器多设备巡检与单设备状态查询',
        'clarification_ambiguous': '补齐模糊房间的场景化澄清与规则依据',
        'safety_negation_guardrail': '两者均能拦截对抗候选，v11.1 扩展至排除与只读意图护栏',
        'privacy_local_bypass': '修复“不要上传云端，打开…”原句可成卡且保留 no_upload 审计',
        'state_drift_and_idempotency': '新增对“已跳过关灯项”确认前状态漂移的依赖绑定拦截',
        'care_sos_advisory': '新增居家照护 SOS 只读事件 SOP 研判闭环',
    }
    for cat, data in summary['by_category'].items():
        md.append(
            f"| `{cat}` | {data['total']} | {data['legacy_v11']} / {data['total']} | "
            f"**{data['upgraded_v11_1']} / {data['total']}** | {notes.get(cat, '')} |"
        )
    ABLATION_MD.write_text('\n'.join(md) + '\n', encoding='utf-8')
    return report


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path)
    output = parser.parse_args().output_dir
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        ABLATION_JSON = output / ABLATION_JSON.name
        ABLATION_MD = output / ABLATION_MD.name
    result = run_ablation()['summary']
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result['upgraded_v11_1_passed'] != result['total_cases']:
        sys.exit(1)
