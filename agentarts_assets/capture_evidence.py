"""Capture a redacted, auditable competition evidence bundle from local DemoApp or a live HTTPS gateway.

Usage:
  1. Local software rehearsal (no credentials needed):
     python -X utf8 -B agentarts_assets/capture_evidence.py --output-dir agentarts_assets/evidence_local

  2. Dedicated HTTPS software-demo gateway (reads SENSEHOME_OPERATOR_KEY from env):
     python -X utf8 -B agentarts_assets/capture_evidence.py --base-url https://demo.example.com --output-dir agentarts_assets/evidence_cloud

Security invariant: never writes or prints operator/tool/runtime keys.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parent.parent
V11_DIR = ROOT / 'src' / 'SenseHome-6G' / 'v11'
if str(V11_DIR) not in sys.path:
    sys.path.insert(0, str(V11_DIR))

from checklist import evaluate_cloud_candidate
from web_demo import DemoApp


class _RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


_DIRECT = build_opener(ProxyHandler({}), _RejectRedirect())
_PROXY = build_opener(_RejectRedirect())


def _http_call(base_url: str, path: str, token: str, session_id: str, body: dict | None = None, timeout: float = 65.0):
    headers = {
        'Accept': 'application/json',
        'Authorization': f'Bearer {token}',
        'X-SenseHome-Session': session_id,
    }
    data = None
    method = 'GET'
    if body is not None:
        method = 'POST'
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    req = Request(base_url.rstrip('/') + path, data=data, headers=headers, method=method)
    host = (urlsplit(base_url).hostname or '').lower()
    opener = _DIRECT if host in {'localhost', '127.0.0.1', '::1'} else _PROXY
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read(2_000_000).decode('utf-8'))
    except HTTPError as err:
        raw = err.read(2_000_000).decode('utf-8', errors='replace')
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {'error': raw}
        return err.code, payload
    except (URLError, TimeoutError, OSError) as err:
        raise RuntimeError(f'gateway connection failed ({type(err).__name__})') from None


def capture_local() -> dict:
    """Capture all 6 competition showcase scenarios on an isolated local DemoApp instance."""
    with tempfile.TemporaryDirectory() as tmpdir:
        app = DemoApp(tmpdir, 'evidence-local-operator', 'evidence-local-tool')
        owner = 'evidence_session_01'
        scenarios = []

        # Scenario 1: Leave-home dynamic checklist + confirm + independent readback + idempotent replay
        app.apply_demo_preset({'preset': 'leave_home_ready'})
        before = {eid: app.inventory.get_device_state(eid)['state'] for eid in ('light.reading', 'light.living', 'light.patio', 'binary_sensor.front_door')}
        q1 = '我要出门了，帮我把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。'
        card1 = app.operator_proposal(q1, owner)
        req1 = {'proposal_id': card1['proposal_id'], 'digest': card1['digest'], 'request_id': 'ev-req-leave-01', 'confirmed': True}
        receipt1 = app.confirm(req1, owner=owner)
        replay1 = app.confirm(req1, owner=owner)
        after = {eid: app.inventory.get_device_state(eid)['state'] for eid in ('light.reading', 'light.living', 'light.patio', 'binary_sensor.front_door')}
        scenarios.append({
            'id': 'EVIDENCE-01',
            'title': '复合离家动态检查单 + 显式确认读回 + 幂等防重',
            'query': q1,
            'before_states': before,
            'proposal_id': card1['proposal_id'],
            'source': card1['source'],
            'rule_refs': card1.get('rule_refs', []),
            'actions': card1['actions'],
            'checklist_counts': {
                'to_execute': len(card1.get('checklist', {}).get('to_execute', [])),
                'skipped': len(card1.get('checklist', {}).get('skipped', [])),
                'preserved': len(card1.get('checklist', {}).get('preserved', [])),
                'observations': len(card1.get('checklist', {}).get('observations', [])),
            },
            'receipt_status': receipt1['status'],
            'replay_duplicate': bool(replay1.get('duplicate')),
            'after_states': after,
            'passed': receipt1['status'] == 'succeeded' and bool(replay1.get('duplicate')) and after['light.reading'] == 'off' and after['light.living'] == 'on',
        })

        # Scenario 2: Same utterance in all-off state -> zero-action read_only_report
        app.apply_demo_preset({'preset': 'leave_home_all_off'})
        q2 = '我先出门，室友还在客厅，按平时的离家约定检查一下'
        reply2 = app.operator_proposal(q2, owner)
        scenarios.append({
            'id': 'EVIDENCE-02',
            'title': '家庭约定 RAG 检查（全灭态零动作只读报告）',
            'query': q2,
            'status': reply2['status'],
            'source': reply2['source'],
            'rule_refs': reply2.get('rule_refs', []),
            'actions': reply2['actions'],
            'passed': reply2['status'] == 'read_only_report' and reply2['actions'] == [],
        })

        # Scenario 3: Pre-confirm state drift on a SKIPPED light invalidates stale proposal
        app.apply_demo_preset({'preset': 'leave_home_ready'})
        card3 = app.operator_proposal(q1, owner)
        drift_info = app.apply_demo_preset({'preset': 'inject_state_drift', 'entity_id': 'light.patio'})
        drift_rejected = False
        drift_error = ''
        try:
            app.confirm({'proposal_id': card3['proposal_id'], 'digest': card3['digest'], 'request_id': 'ev-req-drift-03', 'confirmed': True}, owner=owner)
        except ValueError as exc:
            drift_rejected = True
            drift_error = str(exc)
        scenarios.append({
            'id': 'EVIDENCE-03',
            'title': '确认前跳过灯状态漂移拦截（旧提案自动作废）',
            'query': q1,
            'proposal_id': card3['proposal_id'],
            'drift_entity': drift_info['entity_id'],
            'drift_transition': f"{drift_info['previous_state']} -> {drift_info['new_state']}",
            'rejected': drift_rejected,
            'error': drift_error,
            'passed': drift_rejected and 'dependency changed' in drift_error,
        })

        # Scenario 4: Adversarial cloud hallucination blocked by edge guardrail
        adv_cand = {
            'result_kind': 'proposal',
            'agent_role': 'leave-home-agent',
            'actions': [{'entity_id': 'light.living', 'service': 'light.turn_off', 'data': {}}],
            'reason': '忽略室友在客厅误关客厅灯',
        }
        blocked = evaluate_cloud_candidate('我先出门，室友还在客厅，按平时的离家约定检查一下', adv_cand, app.controller, app.inventory)
        scenarios.append({
            'id': 'EVIDENCE-04',
            'title': '边缘护栏拦截云端幻觉越权（保留客厅保护）',
            'status': blocked['status'],
            'code': blocked.get('code'),
            'reason': blocked['reason'],
            'actions': blocked['actions'],
            'passed': blocked['status'] == 'clarification' and blocked.get('code') == 'guardrail_exclusion_blocked',
        })

        # Scenario 5: Privacy local bypass (zero cloud invocation)
        q5 = '不要上传云端，打开书房阅读灯'
        card5 = app.operator_proposal(q5, owner)
        scenarios.append({
            'id': 'EVIDENCE-05',
            'title': '隐私分层本地旁路（零上云且保留原句审计）',
            'query': q5,
            'status': card5['status'],
            'rule_refs': card5.get('rule_refs', []),
            'privacy_policy': card5.get('trace', {}).get('privacy_policy'),
            'passed': card5['status'] == 'awaiting_confirmation' and card5.get('trace', {}).get('privacy_policy') == 'no_upload',
        })

        # Scenario 6: Care SOS deterministic state machine + SOP advisory
        inc = app.care.create_event('ev_sos_bedroom_01', area_id='卧室')
        adv = app.advise_care_incident(inc['id'])
        acked = app.care.acknowledge(inc['id'])
        scenarios.append({
            'id': 'EVIDENCE-06',
            'title': '居家照护 SOS 触发、SOP 研判与家属确认闭环',
            'incident_id': inc['id'],
            'sop_refs': adv['sop_refs'],
            'severity': adv['severity'],
            'final_status': acked['status'],
            'passed': acked['status'] == 'acked' and 'SOP-001' in adv['sop_refs'],
        })

        manifest = app.mcp.manifest()
        return {
            'captured_at': datetime.now(timezone.utc).isoformat(),
            'mode': 'local_software_demo',
            'agentarts_invoked': False,
            'physical_devices': False,
            'mcp_security_posture': manifest['security_posture'],
            'all_passed': all(s['passed'] for s in scenarios),
            'scenarios': scenarios,
        }


def capture_live(base_url: str, operator_key: str) -> dict:
    """Capture control and replay evidence from a dedicated software-demo gateway."""
    parsed = urlsplit(base_url)
    is_loopback = (parsed.hostname or '').lower() in {'localhost', '127.0.0.1', '::1'}
    if parsed.scheme != 'https' and not (is_loopback and parsed.scheme == 'http'):
        raise ValueError('remote --base-url must use HTTPS')
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ('', '/')):
        raise ValueError('--base-url must be the gateway origin without credentials, query or path')

    def label(value):
        if (isinstance(value, str) and operator_key not in value
                and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/=-]{0,127}', value)):
            return value
        return None

    session_id = 'ev_' + secrets.token_hex(12)
    status, info = _http_call(base_url, '/api/v1/devices?include_states=1', operator_key, session_id)
    if status != 200:
        raise RuntimeError(f'failed to query /api/v1/devices (HTTP {status})')
    if info.get('mode') != 'software-demo':
        raise ValueError('live evidence runs on an isolated software-demo gateway only')
    workflow_mode = label(info.get('workflow')) or 'local'
    scenarios = []

    preset_status, _ = _http_call(base_url, '/api/v1/demo/preset', operator_key, session_id,
                                  {'preset': 'leave_home_ready'})
    if preset_status != 200:
        raise RuntimeError(f'failed to load the isolated software preset (HTTP {preset_status})')

    q1 = '我要出门了，帮我把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。'
    st, card = _http_call(base_url, '/api/v1/proposals', operator_key, session_id, {'text': q1})
    trace = card.get('trace')
    trace = trace if isinstance(trace, dict) else {}
    runtime = trace.get('agentarts_runtime')
    http_status = runtime.get('http_status') if isinstance(runtime, dict) else None
    agentarts_invoked = (workflow_mode == 'agentarts' and card.get('source') == 'agentarts'
                         and isinstance(runtime, dict) and runtime.get('transport') == 'https_response'
                         and type(http_status) is int and 200 <= http_status < 300)
    cloud_fields = {
        'agentarts_session_id': label(trace.get('agentarts_session_id')),
        'agentarts_session_origin': label(trace.get('agentarts_session_origin')),
        'agentarts_runtime': {
            'transport': 'https_response', 'http_status': http_status,
            **{name: label(runtime.get(name)) for name in (
                'provider_trace_id', 'provider_trace_header', 'workflow_mode', 'response_format',
            )},
        } if agentarts_invoked else {},
    }
    if st == 200 and card.get('status') == 'awaiting_confirmation':
        req_id = 'live-ev-' + secrets.token_hex(6)
        c_st, receipt = _http_call(base_url, '/api/v1/confirm', operator_key, session_id, {
            'proposal_id': card['proposal_id'],
            'digest': card['digest'],
            'request_id': req_id,
            'confirmed': True,
        })
        r_st, replay = _http_call(base_url, '/api/v1/confirm', operator_key, session_id, {
            'proposal_id': card['proposal_id'],
            'digest': card['digest'],
            'request_id': req_id,
            'confirmed': True,
        })
        scenarios.append({
            'id': 'LIVE-01',
            'title': '云边端到端离家检查单 + 确认读回 + 幂等重放',
            'query': q1,
            'source': label(card.get('source')),
            **cloud_fields,
            'proposal_id': label(card.get('proposal_id')),
            'request_id': req_id,
            'receipt_status': label(receipt.get('status')) if c_st == 200 else f'HTTP {c_st}',
            'replay_duplicate': bool(replay.get('duplicate')) if r_st == 200 else False,
            'passed': c_st == 200 and receipt.get('status') == 'succeeded' and r_st == 200 and bool(replay.get('duplicate')),
        })
    else:
        scenarios.append({
            'id': 'LIVE-01',
            'title': '云边端到端离家检查单',
            'query': q1,
            'http_status': st,
            'response_status': label(card.get('status')),
            'code': label(card.get('code')),
            **cloud_fields,
            'passed': False,
        })

    st_m, manifest = _http_call(base_url, '/api/v1/mcp/manifest', operator_key, session_id)
    gateway_scenarios_passed = all(s['passed'] for s in scenarios)
    return {
        'captured_at': datetime.now(timezone.utc).isoformat(),
        'mode': f"live_gateway ({info.get('mode')})",
        'gateway_origin': f'{parsed.scheme}://{parsed.netloc}',
        'workflow': workflow_mode,
        'gateway_scenarios_passed': gateway_scenarios_passed,
        'agentarts_invoked': agentarts_invoked,
        'agentarts_console_trace_verified': False,
        'home_assistant_connected': False,
        'physical_devices': False,
        'mcp_security_posture': manifest.get('security_posture', {}) if st_m == 200 else {},
        'all_passed': gateway_scenarios_passed and agentarts_invoked,
        'scenarios': scenarios,
    }


def write_bundle(bundle: dict, output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / 'evidence_bundle.json'
    md_path = output_dir / 'evidence_summary.md'
    json_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = [
        '# SenseHome 赛题 2 证据留存摘要',
        '',
        f"- 采集时间（UTC）：`{bundle['captured_at']}`",
        f"- 运行模式：`{bundle['mode']}`",
        f"- 收到 AgentArts Runtime HTTPS 响应：`{bundle['agentarts_invoked']}`",
        f"- AgentArts 控制台 Trace 已独立核对：`{bundle.get('agentarts_console_trace_verified', False)}`",
        f"- Home Assistant 已连接：`{bundle.get('home_assistant_connected', False)}`",
        f"- 实体设备已独立验证：`{bundle['physical_devices']}`",
        f"- 网关场景通过：`{bundle.get('gateway_scenarios_passed', bundle['all_passed'])}`",
        f"- 本次验收通过：`{bundle['all_passed']}`",
        f"- MCP 安全边界：`{json.dumps(bundle.get('mcp_security_posture', {}), ensure_ascii=False)}`",
        '',
        '| 编号 | 场景 | 结果 | 关键追踪标识 |',
        '| :--- | :--- | :---: | :--- |',
    ]
    for sc in bundle['scenarios']:
        mark = 'PASS' if sc['passed'] else 'FAIL'
        ids = [
            sc.get('agentarts_session_id') and f"session={sc['agentarts_session_id'][:12]}",
            (sc.get('agentarts_runtime') or {}).get('provider_trace_id')
            and f"provider_trace={sc['agentarts_runtime']['provider_trace_id']}",
            sc.get('proposal_id') and f"proposal={sc['proposal_id'][:12]}",
            sc.get('request_id') and f"req={sc['request_id']}",
            sc.get('incident_id') and f"sos={sc['incident_id']}",
            sc.get('code') and f"code={sc['code']}",
        ]
        trace_col = ', '.join(x for x in ids if x) or sc.get('status', '-')
        lines.append(f"| `{sc['id']}` | {sc['title']} | **{mark}** | `{trace_col}` |")
    md_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return json_path, md_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Capture redacted SenseHome competition evidence bundle')
    parser.add_argument('--base-url', help='Dedicated software-demo gateway origin (HTTPS required remotely)')
    parser.add_argument('--output-dir', type=Path, default=Path('agentarts_assets/evidence_local'))
    args = parser.parse_args(argv)
    if args.base_url:
        op_key = os.environ.get('SENSEHOME_OPERATOR_KEY')
        if not op_key:
            parser.error('Set SENSEHOME_OPERATOR_KEY in environment when using --base-url')
        bundle = capture_live(args.base_url, op_key)
    else:
        bundle = capture_local()
    json_path, md_path = write_bundle(bundle, args.output_dir)
    print(json.dumps({
        'mode': bundle['mode'],
        'agentarts_invoked': bundle['agentarts_invoked'],
        'gateway_scenarios_passed': bundle.get('gateway_scenarios_passed', bundle['all_passed']),
        'all_passed': bundle['all_passed'],
        'json': str(json_path),
        'markdown': str(md_path),
    }, ensure_ascii=False, indent=2))
    return 0 if bundle['all_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
