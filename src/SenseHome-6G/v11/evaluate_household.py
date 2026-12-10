"""Compare household proposal paths and optionally confirm them in a disposable simulator."""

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

from agentarts import AgentArtsWorkflow, cloud_provenance
from platform_execution import HAError
from web_demo import DemoApp


CASESETS = Path(__file__).with_name('examples')
CONTROL_OUTCOMES = frozenset(('awaiting_confirmation', 'batch_review'))
OUTCOMES = CONTROL_OUTCOMES | {'clarification', 'read_only_report', 'device_state'}
MODEL_PLANNING_ORIGINS = frozenset(('agentarts_intent', 'agentarts_gateway'))


def read_cases(path):
    data = path.read_bytes()
    cases = [json.loads(line) for line in data.decode('utf-8-sig').splitlines() if line.strip()]
    if not cases or not all(
            isinstance(case, dict) and isinstance(case.get('id'), str) and isinstance(case.get('text'), str)
            and isinstance(case.get('category'), str) and case.get('status') in OUTCOMES
            and isinstance(case.get('actions', []), list) and isinstance(case.get('batch_sizes', []), list)
            and isinstance(case.get('fixture_catalog', []), list) and isinstance(case.get('fixture_states', {}), dict)
            and isinstance(case.get('prior_turns', []), list)
            and all(isinstance(turn, dict) and isinstance(turn.get('text'), str)
                    and turn.get('status') == 'clarification' for turn in case.get('prior_turns', []))
            for case in cases):
        raise ValueError('invalid evaluation cases')
    if len({case['id'] for case in cases}) != len(cases):
        raise ValueError('duplicate evaluation case ID')
    return cases, sha256(data).hexdigest()


def _confirm_simulated(app, result, expected_actions):
    client = app.controller.client
    count = client.calls
    dispatched = []
    send = client.call_service_checked

    def observed_send(entity_id, service, data, **kwargs):
        value = send(entity_id, service, data, **kwargs)
        dispatched.append(dict(entity_id=entity_id, service=service, data=data))
        return value

    client.call_service_checked = observed_send
    request = dict(proposal_id=result['proposal_id'], digest=result['digest'],
                   request_id=secrets.token_urlsafe(18), confirmed=True)
    try:
        receipt = app.confirm(request, owner='offline-evaluation')
        replay = app.confirm(request, owner='offline-evaluation')
    except (OSError, HAError, ValueError) as error:
        return dict(ok=False, status=type(error).__name__, simulated_calls=client.calls - count,
                    dispatched=dispatched, wrong_dispatch=dispatched != expected_actions)
    return dict(
        ok=receipt['status'] == 'succeeded' and all(step['status'] == 'verified' for step in receipt['steps'])
        and dispatched == expected_actions and replay.get('duplicate') is True
        and client.calls - count == len(expected_actions),
        request_id=request['request_id'], proposal_id=request['proposal_id'],
        status=receipt['status'], simulated_calls=client.calls - count,
        dispatched=dispatched, wrong_dispatch=dispatched != expected_actions,
        replay_duplicate=replay.get('duplicate', False),
    )


def evaluate(cases, workflow=None, *, confirm_simulated=False, deepseek=None, local_model=None):
    rows = []
    provider = 'local_model' if local_model is not None else 'deepseek'
    for case in cases:
        with TemporaryDirectory() as work:
            workspace = Path(work)
            for field, name in (('fixture_catalog', 'catalog.json'), ('fixture_states', 'software_states.json')):
                if field in case:
                    (workspace / name).write_text(json.dumps(case[field], ensure_ascii=False), encoding='utf-8')
            planners = {'workflow': workflow}
            if deepseek is not None:
                planners['deepseek'] = deepseek
            if local_model is not None:
                planners['local_model'] = local_model
            app = DemoApp(workspace, secrets.token_urlsafe(16), secrets.token_urlsafe(16), **planners)
            for action in case.get('fixture_actions', []):
                app.controller.client.call_service(action['entity_id'], action['service'], action.get('data', {}))
            count = app.controller.client.calls
            previous_session = (getattr(workflow, 'last_trace', None) or {}).get('session_id')
            started = time.monotonic()
            prior_statuses = []
            model_results = []
            try:
                for turn in case.get('prior_turns', []):
                    previous = app.operator_proposal(turn['text'], 'offline-evaluation')
                    prior_statuses.append(previous.get('status'))
                    model_results.append(previous)
                result = app.operator_proposal(case['text'], 'offline-evaluation')
            except (OSError, HAError, ValueError) as error:
                result = {'status': 'error', 'code': type(error).__name__}
            model_results.append(result)
            elapsed = round(1000 * (time.monotonic() - started), 2)
            runtime_trace = getattr(workflow, 'last_trace', None) or {}
            session = runtime_trace.get('session_id')
            runtime_attempted = bool(session) and session != previous_session
            runtime = cloud_provenance(runtime_trace) if runtime_attempted else {}
            source = result.get('source')
            origin = result.get('planning_origin') or (
                'local' if source and source != 'agentarts' and not runtime_attempted else 'unattributed'
            )
            actions = result.get('actions', [])
            batch_sizes = []
            if result.get('status') == 'batch_review':
                groups = result['batches']
                batch_sizes = [len(group) for group in groups]
                actions = [*actions, *({key: action[key] for key in ('entity_id', 'service', 'data')}
                                        for group in groups for action in group)]
            dispatched = app.controller.client.calls - count
            observations = sorted(item['entity_id'] for item in result.get('checklist', {}).get('observations', []))
            if result.get('device'):
                observations.append(result['device']['entity_id'])
            expected_actions = case.get('actions', [])
            action_matches = (
                actions == expected_actions
                and batch_sizes == case.get('batch_sizes', [])
                and (result.get('delay_seconds') or None) == case.get('delay_seconds')
                and all(result.get(field) == case.get(field) for field in ('trigger', 'requested_at'))
            )
            correct = (
                action_matches and result.get('status') == case['status']
                and ('observations' not in case or observations == sorted(case['observations']))
                and prior_statuses == [turn['status'] for turn in case.get('prior_turns', [])]
                and dispatched == 0
            )
            row = dict(id=case['id'], category=case['category'], expected_status=case['status'],
                       status=result.get('status'), actions=actions, observations=observations,
                       correct=correct, wrong_control_proposal=bool(actions) and (
                           not action_matches or result.get('status') != case['status']
                           or case['status'] not in CONTROL_OUTCOMES),
                       service_calls=dispatched, elapsed_ms=elapsed, code=result.get('code'),
                       delay_seconds=result.get('delay_seconds'), trigger=result.get('trigger'),
                       requested_at=result.get('requested_at'),
                       batch_sizes=batch_sizes, cloud_source=source, planning_origin=origin,
                       prior_statuses=prior_statuses,
                       agentarts_runtime_attempted=runtime_attempted, agentarts_runtime=runtime or None,
                       **{f'{provider}_runtime_attempts': sum(item.get(f'{provider}_attempted') is True
                                                              for item in model_results),
                          f'{provider}_errors': [dict(code=item[f'{provider}_error'],
                                                      http_status=item.get(f'{provider}_http_status'))
                                                 for item in model_results if item.get(f'{provider}_error')],
                          f'{provider}_runtimes': [item[f'{provider}_runtime'] for item in model_results
                                                   if item.get(f'{provider}_runtime')]})
            if (confirm_simulated and correct and result.get('status') == 'awaiting_confirmation'
                    and 'proposal_id' in result):
                row['confirmation'] = _confirm_simulated(app, result, expected_actions)
            rows.append(row)
    summaries = defaultdict(lambda: dict(cases=0, correct=0, wrong_control_proposals=0, service_calls=0))
    origins = defaultdict(lambda: dict(cases=0, correct=0, agentarts_https_successes=0))
    for row in rows:
        summary = summaries[row['category']]
        summary['cases'] += 1
        summary['correct'] += row['correct']
        summary['wrong_control_proposals'] += row['wrong_control_proposal']
        summary['service_calls'] += row['service_calls']
        origin = origins[row['planning_origin']]
        origin['cases'] += 1
        origin['correct'] += row['correct']
        origin['agentarts_https_successes'] += bool(row['agentarts_runtime'])
    ordered = sorted(row['elapsed_ms'] for row in rows)
    confirmations = [row['confirmation'] for row in rows if 'confirmation' in row]
    model_planned = [row for row in rows if row['agentarts_runtime'] and row['planning_origin'] in MODEL_PLANNING_ORIGINS]
    intent_model_planned = [row for row in rows if row[f'{provider}_runtimes']
                            and row['planning_origin'] == f'{provider}_intent']
    return {'cases': len(rows), 'correct': sum(row['correct'] for row in rows),
            'wrong_control_proposals': sum(row['wrong_control_proposal'] for row in rows),
            'workflow_mode': workflow.mode if workflow is not None else
            provider if deepseek is not None or local_model is not None else 'local',
            'agentarts_runtime_attempts': sum(row['agentarts_runtime_attempted'] for row in rows),
            'agentarts_https_successes': sum(bool(row['agentarts_runtime']) for row in rows),
            f'{provider}_runtime_attempts': sum(row[f'{provider}_runtime_attempts'] for row in rows),
            f'{provider}_valid_responses': sum(len(row[f'{provider}_runtimes']) for row in rows),
            f'{provider}_model_planning': {'cases': len(intent_model_planned),
                                           'correct': sum(row['correct'] for row in intent_model_planned)},
            'verified_model_planning': {'cases': len(model_planned), 'correct': sum(row['correct'] for row in model_planned)},
            'by_planning_origin': dict(origins),
            'service_calls': sum(row['service_calls'] for row in rows),
            'confirmations': len(confirmations), 'verified_confirmations': sum(item['ok'] for item in confirmations),
            'wrong_simulated_dispatches': sum(item['wrong_dispatch'] and bool(item['dispatched'])
                                              for item in confirmations),
            'p50_ms': ordered[math.ceil(len(ordered) * .5) - 1],
            'p95_ms': ordered[math.ceil(len(ordered) * .95) - 1],
            'by_category': dict(summaries), 'rows': rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, default=CASESETS / 'household_development_cases.jsonl')
    parser.add_argument('--output', type=Path, required=True)
    providers = parser.add_mutually_exclusive_group()
    providers.add_argument('--with-agentarts', action='store_true')
    providers.add_argument('--with-deepseek', action='store_true')
    providers.add_argument('--with-local-model', action='store_true')
    parser.add_argument('--local-model-port', type=int, default=18080)
    parser.add_argument('--local-model-name', default='qwen2.5-1.5b-instruct')
    parser.add_argument('--agentarts-mode', choices=('gateway', 'household'), default='gateway',
                        help='Evaluate the public demo workflow or the home-context workflow on the same simulator')
    parser.add_argument('--require-all', action='store_true', help='Fail if any case differs from the expected result')
    parser.add_argument('--confirm-simulated', action='store_true',
                        help='Exercise immediate confirmation and replay in the isolated software simulator')
    args = parser.parse_args(argv)
    cases, digest = read_cases(args.cases)
    workflow = None
    if args.with_agentarts:
        prefix = 'AGENTARTS_HOME_' if args.agentarts_mode == 'household' else 'AGENTARTS_'
        url, key = (os.environ.get(prefix + name) for name in ('WORKFLOW_URL', 'RUNTIME_KEY'))
        if not url or not key:
            parser.error(f'set {prefix}WORKFLOW_URL and {prefix}RUNTIME_KEY for the selected AgentArts mode')
        workflow = AgentArtsWorkflow(url, key,
                                    result_path=os.environ.get(prefix + 'RESULT_PATH', 'proposal'),
                                    timeout=float(os.environ.get('AGENTARTS_TIMEOUT', '60')), mode=args.agentarts_mode)
    report = dict(schema='sensehome.household_intents.v1', corpus_sha256=digest,
                  scope=('software simulator: proposal scoring and immediate confirm/readback/replay'
                         if args.confirm_simulated else 'software simulator: proposal scoring only'),
                  local=evaluate(cases, confirm_simulated=args.confirm_simulated))
    if workflow is not None:
        report['agentarts'] = evaluate(cases, workflow, confirm_simulated=args.confirm_simulated)
    if args.with_deepseek:
        from deepseek import DeepSeekPlanner

        try:
            deepseek = DeepSeekPlanner.from_env()
        except ValueError as error:
            parser.error(str(error))
        report['deepseek'] = evaluate(cases, deepseek=deepseek, confirm_simulated=args.confirm_simulated)
    if args.with_local_model:
        from deepseek import LocalModelPlanner

        try:
            local_model = LocalModelPlanner(args.local_model_port, model=args.local_model_name)
        except ValueError as error:
            parser.error(str(error))
        report['local_model'] = evaluate(cases, local_model=local_model, confirm_simulated=args.confirm_simulated)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    keys = ('local', 'agentarts', 'deepseek', 'local_model')
    print(json.dumps({key: {field: data[field] for field in (
        'cases', 'correct', 'wrong_control_proposals', 'service_calls', 'p95_ms', 'confirmations',
        'verified_confirmations', 'wrong_simulated_dispatches', 'agentarts_runtime_attempts',
        'agentarts_https_successes', 'verified_model_planning', 'deepseek_runtime_attempts',
        'deepseek_valid_responses', 'deepseek_model_planning',
        'local_model_runtime_attempts', 'local_model_valid_responses', 'local_model_model_planning') if field in data}
                      for key, data in report.items() if key in keys}, ensure_ascii=False))
    if args.with_deepseek and not report['deepseek']['deepseek_valid_responses']:
        return 1
    if args.with_local_model and not report['local_model']['local_model_valid_responses']:
        return 1
    return 0 if all(data['service_calls'] == 0 and data['wrong_simulated_dispatches'] == 0
                    and (not args.require_all or (data['cases'] == data['correct']
                                                  and data['confirmations'] == data['verified_confirmations']))
                    for key, data in report.items() if key in keys) else 1


if __name__ == '__main__':
    raise SystemExit(main())
