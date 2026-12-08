#!/usr/bin/env python3
"""Read-only preflight probe for a deployed Huawei Cloud AgentArts workflow runtime.

Reads ``AGENTARTS_WORKFLOW_URL``, ``AGENTARTS_RUNTIME_KEY``, ``AGENTARTS_RESULT_PATH``,
and ``AGENTARTS_TIMEOUT`` from the process environment (never CLI arguments) and
sends a single read-only query to verify HTTPS reachability, auth, JSON/SSE parsing,
and the resolved ``AGENTARTS_RESULT_PATH`` without printing any secrets.

Example on Ubuntu cloud host:
    sudo bash -c 'set -a; . /etc/sensehome/gateway.env; set +a; \
      python3 /opt/sensehome/repo/agentarts_assets/deploy/linux/verify_agentarts.py'
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[3]
V11_DIR = REPO_ROOT / 'src' / 'SenseHome-6G' / 'v11'
if str(V11_DIR) not in sys.path:
    sys.path.insert(0, str(V11_DIR))

from agentarts import AgentArtsWorkflow


DEFAULT_PROBE_QUERY = '只检查入户门磁和客厅温度，报告状态，不要执行操作。'
VALID_KINDS = frozenset(('proposal', 'read_only_report', 'clarification'))
VALID_STATUSES = frozenset(('awaiting_confirmation', 'read_only_report', 'clarification'))


def verify_agentarts_runtime(
    workflow_url: str,
    runtime_key: str,
    *,
    result_path: str = 'proposal',
    timeout: float = 60.0,
    query: str = DEFAULT_PROBE_QUERY,
    expect_readonly: bool = True,
    workflow_factory=AgentArtsWorkflow,
) -> dict:
    if not workflow_url or not runtime_key:
        raise ValueError('Both AGENTARTS_WORKFLOW_URL and AGENTARTS_RUNTIME_KEY must be set in environment')
    workflow = workflow_factory(workflow_url, runtime_key, result_path=result_path, timeout=timeout)
    result = workflow(query, '')
    trace = getattr(workflow, 'last_trace', {}) or {}
    if not isinstance(result, dict):
        raise ValueError('AgentArts runtime returned a non-object payload')

    kind = result.get('result_kind')
    status = result.get('status')
    if kind not in VALID_KINDS and status not in VALID_STATUSES:
        raise ValueError('AgentArts response missing valid result_kind or status')

    actions = result.get('actions') or []
    if not isinstance(actions, list):
        raise ValueError('AgentArts response actions field must be a list')
    if expect_readonly and actions:
        raise ValueError(f'read-only probe expected 0 actions, received {len(actions)}')

    resolved = trace.get('resolved_path', result_path)
    return {
        'status': 'ok',
        'endpoint_host': trace.get('endpoint_host', ''),
        'session_id': trace.get('session_id', ''),
        'response_format': trace.get('response_format', 'json'),
        'configured_result_path': result_path,
        'resolved_path': resolved,
        'recommended_env': f'AGENTARTS_RESULT_PATH={resolved}' if resolved else 'AGENTARTS_RESULT_PATH=',
        'result_kind': kind,
        'response_status': status,
        'agent_role': result.get('agent_role'),
        'actions_count': len(actions),
        'rule_refs': result.get('rule_refs') or [],
        'elapsed_ms': trace.get('elapsed_ms', 0.0),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Read-only preflight probe for Huawei Cloud AgentArts runtime')
    parser.add_argument('--query', default=DEFAULT_PROBE_QUERY, help='Probe query text')
    parser.add_argument('--allow-actions', action='store_true', help='Permit non-empty actions for control-query probes')
    parser.add_argument('--timeout', type=float, default=None, help='Override AGENTARTS_TIMEOUT (seconds)')
    args = parser.parse_args(argv)

    workflow_url = os.environ.get('AGENTARTS_WORKFLOW_URL', '').strip()
    runtime_key = os.environ.get('AGENTARTS_RUNTIME_KEY', '').strip()
    result_path = os.environ.get('AGENTARTS_RESULT_PATH', 'proposal').strip()
    timeout_raw = os.environ.get('AGENTARTS_TIMEOUT', '60').strip()
    try:
        timeout = args.timeout if args.timeout is not None else float(timeout_raw or '60')
    except ValueError:
        print('FAIL: AGENTARTS_TIMEOUT must be a valid number', file=sys.stderr)
        return 1

    try:
        report = verify_agentarts_runtime(
            workflow_url,
            runtime_key,
            result_path=result_path,
            timeout=timeout,
            query=args.query,
            expect_readonly=not args.allow_actions,
        )
    except Exception as exc:
        print(f'FAIL: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
