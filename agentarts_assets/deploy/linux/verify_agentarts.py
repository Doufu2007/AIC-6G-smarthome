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
import re
from datetime import datetime, timezone
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError


REPO_ROOT = Path(__file__).resolve().parents[3]
V11_DIR = REPO_ROOT / 'src' / 'SenseHome-6G' / 'v11'
if str(V11_DIR) not in sys.path:
    sys.path.insert(0, str(V11_DIR))

from agentarts import AgentArtsWorkflow, cloud_provenance


DEFAULT_PROBE_QUERY = '只检查入户门磁和客厅温度，报告状态，不要执行操作。'
DEFAULT_EXPECTED_OBSERVATIONS = frozenset(('binary_sensor.front_door', 'sensor.living_temperature'))
VALID_KINDS = frozenset(('proposal', 'read_only_report', 'clarification'))
VALID_STATUSES = frozenset(('awaiting_confirmation', 'read_only_report', 'clarification'))


def match_read(result, events, started, finished):
    """Require one current, matching read and no device dispatches."""
    rid = result.get('read_id')
    if not isinstance(rid, str) or not re.fullmatch('[0-9a-f]{10}', rid):
        raise ValueError('Expected a gateway read_id')
    rows = [event for event in events if event.get('read_id') == rid]
    if len(rows) != 1:
        raise ValueError('Missing or ambiguous gateway read')
    row = rows[0]
    instant = datetime.fromisoformat(row['at'])
    if (not started <= instant <= finished or row.get('method') != 'tools/call'
            or row.get('tool') != 'sensehome_get_device_state'
            or row.get('error') is not False or row.get('writes') != 0):
        raise ValueError('Stale or unsuccessful gateway read')
    seen = result['checklist']['observations']
    pairs = [(item['entity_id'], str(item['state'])) for item in seen]
    if (not pairs or result.get('actions') != [] or
            len(dict(pairs)) != len(pairs) or
            sorted(pairs) != sorted((key, str(value)) for key, value in row['states'])):
        raise ValueError('Gateway state mismatch')
    return {'read_id': rid, 'gateway_at': row['at'], 'matched': True}


def verify_agentarts_runtime(
    workflow_url: str,
    runtime_key: str,
    *,
    result_path: str = 'proposal',
    timeout: float = 60.0,
    query: str = DEFAULT_PROBE_QUERY,
    expect_readonly: bool = True,
    expected_observations: frozenset[str] | None = None,
    workflow_factory=AgentArtsWorkflow,
    agent=False,
    events_file=None,
) -> dict:
    if not workflow_url or not runtime_key:
        raise ValueError('Both AGENTARTS_WORKFLOW_URL and AGENTARTS_RUNTIME_KEY must be set in environment')
    options = {'mode': 'agent'} if agent else {}
    workflow = workflow_factory(workflow_url, runtime_key, result_path=result_path, timeout=timeout, **options)
    if events_file is not None:
        if not expect_readonly:
            raise ValueError('Correlation requires read-only validation')
        path = Path(events_file)
        mark = path.stat().st_size
    started = datetime.now(timezone.utc)
    result = workflow(query, '')
    finished = datetime.now(timezone.utc)
    trace = getattr(workflow, 'last_trace', {}) or {}
    if not isinstance(result, dict):
        raise ValueError('AgentArts runtime returned a non-object payload')

    kind = result.get('result_kind')
    status = result.get('status')
    if kind not in VALID_KINDS and status not in VALID_STATUSES:
        raise ValueError('AgentArts response missing valid result_kind or status')

    actions = result.get('actions')
    if not isinstance(actions, list):
        raise ValueError('AgentArts response actions field must be a list')
    if expect_readonly and actions:
        raise ValueError(f'read-only probe expected 0 actions, received {len(actions)}')
    observation_ids = []
    if expect_readonly:
        if (kind or status) != 'read_only_report' or status not in (None, 'read_only_report'):
            raise ValueError('read-only probe expected read_only_report')
        checklist = result.get('checklist')
        observations = checklist.get('observations') if isinstance(checklist, dict) else None
        if not isinstance(observations, list) or not observations:
            raise ValueError('read-only probe requires checklist observations')
        for observation in observations:
            entity_id = observation.get('entity_id') if isinstance(observation, dict) else None
            if not isinstance(entity_id, str) or not entity_id:
                raise ValueError('read-only probe requires a valid entity_id for every observation')
            observation_ids.append(entity_id)
        if len(set(observation_ids)) != len(observation_ids):
            raise ValueError('read-only probe returned duplicate observations')
        expected = expected_observations
        if expected is None and query == DEFAULT_PROBE_QUERY:
            expected = DEFAULT_EXPECTED_OBSERVATIONS
        if expected and set(observation_ids) != expected:
            raise ValueError('read-only probe requires exactly these observations: ' + ', '.join(sorted(expected)))

    evidence = {}
    if events_file is not None:
        with path.open('rb') as fp:
            fp.seek(mark)
            events = [json.loads(line) for line in fp if line.strip()]
        evidence['gateway_match'] = match_read(result, events, started, finished)
    resolved = trace.get('resolved_path', result_path)
    return {
        **evidence,
        'status': 'ok',
        'endpoint_host': trace.get('endpoint_host', ''),
        'session_id': trace.get('session_id', ''),
        'session_id_origin': 'sensehome_client',
        'runtime_response': cloud_provenance(trace),
        'response_format': trace.get('response_format', 'json'),
        'configured_result_path': result_path,
        'resolved_path': resolved,
        'recommended_env': f'AGENTARTS_RESULT_PATH={resolved}' if resolved else 'AGENTARTS_RESULT_PATH=',
        'result_kind': kind,
        'response_status': status,
        'agent_role': result.get('agent_role'),
        'actions_count': len(actions),
        'observation_ids': observation_ids,
        'elapsed_ms': trace.get('elapsed_ms', 0.0),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Read-only preflight probe for Huawei Cloud AgentArts runtime')
    parser.add_argument('--query', default=DEFAULT_PROBE_QUERY, help='Probe query text')
    parser.add_argument('--allow-actions', action='store_true', help='Permit non-empty actions for control-query probes')
    parser.add_argument('--expect-observation', action='append', help='Require these observation entity IDs exactly')
    parser.add_argument('--timeout', type=float, default=None, help='Override AGENTARTS_TIMEOUT (seconds)')
    parser.add_argument('--agent', action='store_true', help='Use agent query body instead of workflow inputs')
    parser.add_argument('--events-file', help='Verify the new inspection read against a local gateway JSONL file')
    args = parser.parse_args(argv)

    workflow_url = os.environ.get('AGENTARTS_WORKFLOW_URL', '').strip()
    runtime_key = os.environ.get('AGENTARTS_RUNTIME_KEY', '').strip()
    result_path = os.environ.get('AGENTARTS_RESULT_PATH', 'proposal').strip()
    default_timeout = '120' if args.agent else '60'
    timeout_raw = os.environ.get('AGENTARTS_TIMEOUT', '').strip()
    try:
        timeout = args.timeout if args.timeout is not None else float(timeout_raw or default_timeout)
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
            agent=args.agent, events_file=args.events_file,
            expect_readonly=not args.allow_actions,
            expected_observations=frozenset(args.expect_observation) if args.expect_observation else None,
        )
    except HTTPError as exc:
        print(f'FAIL: AgentArts Runtime HTTP {exc.code}', file=sys.stderr)
        return 1
    except (URLError, TimeoutError, OSError) as exc:
        print(f'FAIL: AgentArts transport {type(exc).__name__}', file=sys.stderr)
        return 1
    except Exception as exc:
        print(f'FAIL: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
