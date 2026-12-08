"""Compare household proposal paths against fixed utterances without dispatching devices."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time

from agentarts import AgentArtsWorkflow
from platform_execution import HAError
from web_demo import DemoApp


CASESETS = Path(__file__).with_name('examples')
OUTCOMES = frozenset(('awaiting_confirmation', 'clarification', 'read_only_report', 'device_state'))


def read_cases(path):
    data = path.read_bytes()
    cases = [json.loads(line) for line in data.decode('utf-8-sig').splitlines() if line.strip()]
    if not cases or not all(
            isinstance(case, dict) and isinstance(case.get('id'), str) and isinstance(case.get('text'), str)
            and isinstance(case.get('category'), str) and case.get('status') in OUTCOMES
            and isinstance(case.get('actions', []), list)
            for case in cases):
        raise ValueError('invalid evaluation cases')
    if len({case['id'] for case in cases}) != len(cases):
        raise ValueError('duplicate evaluation case ID')
    return cases, sha256(data).hexdigest()


def evaluate(cases, workflow=None):
    rows = []
    for case in cases:
        with TemporaryDirectory() as work:
            app = DemoApp(Path(work), secrets.token_urlsafe(16), secrets.token_urlsafe(16), workflow=workflow)
            for action in case.get('fixture_actions', []):
                app.controller.client.call_service(action['entity_id'], action['service'], action.get('data', {}))
            count = app.controller.client.calls
            started = time.monotonic()
            try:
                result = app.operator_proposal(case['text'], 'offline-evaluation')
            except (OSError, HAError, ValueError) as error:
                result = {'status': 'error', 'code': type(error).__name__}
            elapsed = round(1000 * (time.monotonic() - started), 2)
            actions = result.get('actions', [])
            dispatched = app.controller.client.calls - count
            observations = sorted(item['entity_id'] for item in result.get('checklist', {}).get('observations', []))
            if result.get('device'):
                observations.append(result['device']['entity_id'])
            expected_actions = case.get('actions', [])
            correct = (
                actions == expected_actions and result.get('status') == case['status']
                and ('observations' not in case or observations == sorted(case['observations']))
                and ('delay_seconds' not in case or result.get('delay_seconds') == case['delay_seconds'])
                and ('trigger' not in case or result.get('trigger') == case['trigger'])
                and dispatched == 0
            )
            rows.append(dict(id=case['id'], category=case['category'], expected_status=case['status'],
                             status=result.get('status'), actions=actions, observations=observations,
                             correct=correct, wrong_control_proposal=bool(actions) and actions != expected_actions,
                             service_calls=dispatched, elapsed_ms=elapsed, code=result.get('code'),
                             cloud_source=result.get('source'),
                             agentarts_runtime=result.get('trace', {}).get('agentarts_runtime')))
    summaries = defaultdict(lambda: dict(cases=0, correct=0, wrong_control_proposals=0, service_calls=0))
    for row in rows:
        summary = summaries[row['category']]
        summary['cases'] += 1
        summary['correct'] += row['correct']
        summary['wrong_control_proposals'] += row['wrong_control_proposal']
        summary['service_calls'] += row['service_calls']
    ordered = sorted(row['elapsed_ms'] for row in rows)
    return {'cases': len(rows), 'correct': sum(row['correct'] for row in rows),
            'service_calls': sum(row['service_calls'] for row in rows),
            'p50_ms': ordered[math.ceil(len(ordered) * .5) - 1],
            'p95_ms': ordered[math.ceil(len(ordered) * .95) - 1],
            'by_category': dict(summaries), 'rows': rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, default=CASESETS / 'household_development_cases.jsonl')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--with-agentarts', action='store_true')
    parser.add_argument('--require-all', action='store_true', help='Fail if any case differs from the expected result')
    args = parser.parse_args(argv)
    cases, digest = read_cases(args.cases)
    workflow = None
    if args.with_agentarts:
        url, key = (os.environ.get(name) for name in ('AGENTARTS_WORKFLOW_URL', 'AGENTARTS_RUNTIME_KEY'))
        if not url or not key:
            parser.error('configure the isolated AgentArts gateway runtime first')
        workflow = AgentArtsWorkflow(url, key,
                                    result_path=os.environ.get('AGENTARTS_RESULT_PATH', 'proposal'),
                                    timeout=float(os.environ.get('AGENTARTS_TIMEOUT', '60')))
    report = dict(schema='sensehome.household_intents.v1', corpus_sha256=digest,
                  scope='software simulation and proposal scoring without confirmation', local=evaluate(cases))
    if workflow is not None:
        report['agentarts'] = evaluate(cases, workflow)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: {field: data[field] for field in ('cases', 'correct', 'service_calls', 'p95_ms')}
                      for key, data in report.items() if key in ('local', 'agentarts')}, ensure_ascii=False))
    return 0 if all(data['service_calls'] == 0 and (not args.require_all or data['cases'] == data['correct'])
                    for key, data in report.items() if key in ('local', 'agentarts')) else 1


if __name__ == '__main__':
    raise SystemExit(main())
