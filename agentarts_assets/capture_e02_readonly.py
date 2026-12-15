"""Capture the first E02 read-only request on a disposable software gateway."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import Thread

V11_DIR = Path(__file__).resolve().parents[1] / 'src' / 'SenseHome-6G' / 'v11'
if str(V11_DIR) not in sys.path:
    sys.path.insert(0, str(V11_DIR))

from agentarts import AgentArtsWorkflow, cloud_provenance
from web_demo import DemoApp, DemoHandler


QUERY = '只查入户门磁和客厅温度'
OBSERVATIONS = {'binary_sensor.front_door', 'sensor.living_temperature'}
STATE_TOOL = 'sensehome_get_device_state'


def fixture_reading(item):
    entity = item.get('entity_id')
    known = isinstance(entity, str) and entity in OBSERVATIONS
    reading = {'entity_id': entity if known else '[unexpected]'}
    state = item.get('state')
    if known and isinstance(state, str) and re.fullmatch(r'on|off|unknown|unavailable|-?\d{1,3}(?:\.\d{1,3})?', state):
        reading['state'] = state
    return reading


def summarize(payload):
    """Retain known fixture fields and counts, without copying model free text."""
    actions = payload.get('actions')
    checklist = payload.get('checklist')
    checklist = checklist if isinstance(checklist, dict) else {}
    observations = checklist.get('observations', [])
    observations = observations if isinstance(observations, list) else []
    readings = []
    for row in observations:
        item = row if isinstance(row, dict) else {'entity_id': row}
        readings.append(fixture_reading(item))
    status = payload.get('result_kind') or payload.get('status')
    return {
        'status': status if status in ('read_only_report', 'clarification', 'proposal', 'awaiting_confirmation') else 'unexpected',
        'actions': [] if actions == [] else None,
        'action_count': len(actions) if isinstance(actions, list) else None,
        'observations': readings,
    }


def _matches(summary):
    return (summary['status'] == 'read_only_report' and summary['actions'] == []
            and sorted(item['entity_id'] for item in summary['observations']) == sorted(OBSERVATIONS))


class ObservedWorkflow:
    def __init__(self, workflow):
        self.workflow = workflow
        self.responses = []

    @property
    def last_trace(self):
        return self.workflow.last_trace

    def __call__(self, text, context):
        result = self.workflow(text, context)
        self.responses.append(summarize(result))
        return result


class ReadonlyCaptureApp(DemoApp):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mcp_reads = []

    def dispatch(self, method, path, query, body, role, owner):
        value = super().dispatch(method, path, query, body, role, owner)
        params = body.get('params')
        if (path == '/mcp' and body.get('method') == 'tools/call'
                and isinstance(params, dict) and params.get('name') == STATE_TOOL):
            result = (value or {}).get('result') or {}
            states = (result.get('structuredContent') or {}).get('states')
            if result.get('isError') is False and isinstance(states, list):
                readings = [fixture_reading(row) for row in states]
                self.mcp_reads.append({
                    'tool': STATE_TOOL,
                    'received_at': datetime.now(timezone.utc).isoformat(),
                    'observations': readings,
                })
        return value


def capture(workspace, *, workflow=None, tool_key=None, port=0):
    observed = ObservedWorkflow(workflow) if workflow else None
    app = ReadonlyCaptureApp(workspace, secrets.token_urlsafe(32), tool_key or secrets.token_urlsafe(32),
                             workflow=observed)
    # The callback serves the same fixture as the operator request.
    with ThreadingHTTPServer(('127.0.0.1', port), DemoHandler) as server:
        server.app = app
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = app.controller.client
            before = client.calls
            card = app.operator_proposal(QUERY, secrets.token_urlsafe(24))
            write_count = client.calls - before
        finally:
            server.shutdown()
            thread.join()
    trace = observed.last_trace if observed else {}
    transport = cloud_provenance(trace)
    session_id = trace.get('session_id') if transport else None
    cloud_response = observed.responses[0] if transport and len(observed.responses) == 1 else None
    edge = summarize(card)
    edge_passed = _matches(edge) and write_count == 0
    mcp_states = {row['entity_id']: row['state'] for event in app.mcp_reads
                  for row in event['observations'] if 'state' in row}
    edge_states = {row['entity_id']: row['state'] for row in edge['observations'] if 'state' in row}
    mcp_readback_matches = set(edge_states) == OBSERVATIONS and mcp_states == edge_states
    edge_session_id = (card.get('trace') or {}).get('agentarts_session_id')
    return {
        'captured_at': datetime.now(timezone.utc).isoformat(),
        'gateway_mode': 'software-demo',
        'workflow_mode': 'agentarts' if workflow else 'local',
        'query': QUERY,
        'agentarts_session_id': session_id,
        'agentarts_transport': transport,
        'structured_cloud_return': cloud_response,
        'edge_result': edge,
        'edge_agentarts_session_id': edge_session_id,
        'edge_device_dispatches': write_count,
        'edge_mcp_state_reads': app.mcp_reads,
        'edge_mcp_matches_readback': mcp_readback_matches,
        'edge_passed': edge_passed,
        'cloud_contract_passed': bool(session_id and session_id == edge_session_id and cloud_response
                                      and edge_passed and _matches(cloud_response)),
        'console_trace_verified': False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--with-agentarts', action='store_true')
    parser.add_argument('--port', default=8767, type=int, help='Loopback port for the fixture MCP callback')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    workflow, tool_key = None, None
    if args.with_agentarts:
        values = [os.environ.get(name) for name in ('AGENTARTS_WORKFLOW_URL', 'AGENTARTS_RUNTIME_KEY', 'SENSEHOME_TOOL_KEY')]
        if not all(values):
            parser.error('set AGENTARTS_WORKFLOW_URL, AGENTARTS_RUNTIME_KEY and SENSEHOME_TOOL_KEY')
        url, key, tool_key = values
        workflow = AgentArtsWorkflow(url, key, result_path=os.getenv('AGENTARTS_RESULT_PATH', 'proposal'), timeout=60)
    with TemporaryDirectory(prefix='sensehome-e02-') as temp:
        report = capture(temp, workflow=workflow, tool_key=tool_key, port=args.port)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    passed = (report['cloud_contract_passed'] and report['edge_mcp_matches_readback']
              if args.with_agentarts else report['edge_passed'])
    print(f"{report['workflow_mode']}: {'PASS' if passed else 'FAIL'} ({args.output})")
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
