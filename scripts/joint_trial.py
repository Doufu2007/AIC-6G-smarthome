"""Compare combined, serial and parallel reads against the same isolated fixture."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src/SenseHome-6G/v11'), str(ROOT/'agentarts_assets')]
from agentarts import AgentArtsWorkflow, READ_QUERIES, validated_snapshot
from verify_production_evidence import evidence

JOINT = '只检查入户门磁和客厅温度，同时解释SOS超时无人确认的照护预案，不操作、不通知。'
ARMS = ['joint','serial','parallel']


def trial(client, rounds, expected):
    rows = []
    for i in range(rounds):
        order = ARMS[i%3:]+ARMS[:i%3]
        row = {}
        for arm in order:
            start = time.perf_counter()
            try:
                if arm == 'joint':
                    report = client(JOINT, '')
                    traces = [client.last_trace]
                else:
                    report = client.inspection_care(parallel=arm=='parallel')
                    traces = list(client.last_trace.values())
                snapshot = validated_snapshot(report)
                if snapshot != expected:
                    raise ValueError('unexpected fixture values')
                info = dict(ok=True,read_id=report['read_id'], calls=[
                    dict(session_sha256=hashlib.sha256(t['session_id'].encode()).hexdigest(),
                         ms=t['elapsed_ms'],http=t['http_status']) for t in traces])
            except Exception as exc:
                info = dict(ok=False,error=type(exc).__name__)
            info['total_ms']=round((time.perf_counter()-start)*1000,3)
            row[arm]=info
        rows.append(row)
    summary = {}
    for arm in ARMS:
        valid=sorted(r[arm]['total_ms'] for r in rows if r[arm]['ok'])
        summary[arm]=dict(passed=len(valid),total=len(rows),median_ms=statistics.median(valid) if valid else None,
                          p95_ms=valid[math.ceil(.95*len(valid))-1] if valid else None)
    pairs=[r['serial']['total_ms']-r['parallel']['total_ms'] for r in rows if r['serial']['ok'] and r['parallel']['ok']]
    return dict(rows=rows,summary=summary,paired_rounds=len(pairs),
                median_serial_minus_parallel_ms=statistics.median(pairs) if pairs else None)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    source=cli.add_mutually_exclusive_group(required=True)
    source.add_argument('--archive',type=Path)
    source.add_argument('--live-isolated',action='store_true',help='5 billable requests per round, no retries')
    cli.add_argument('--rounds',type=int,choices=range(1,31),default=1)
    cli.add_argument('--output',required=True,type=Path)
    args=cli.parse_args()
    if args.output.exists():
        cli.error('use a new output path')
    expected=dict(door='off',temperature=24.0,rule='SOP-002')
    if args.archive:
        audit=evidence(args.archive)
        responses={q:(args.archive/'final'/f'raw{i}.txt').read_bytes()
                   for q,i in [(JOINT,3),(READ_QUERIES[0],1),(READ_QUERIES[1],0)]}
        def replay(request,timeout):
            return 200,{},'ok',responses[json.loads(request.data)['query']]
        with patch('agentarts.request_response',side_effect=replay):
            result=trial(AgentArtsWorkflow('https://replay.invalid','offline',mode='agent'),args.rounds,expected)
        result.update(mode='archived SSE parsing only, no latency inference',verified_traces=len(audit),
                      archived_tokens=sum(x['tokens'] for x in audit),archived_spans=sum(x['spans'] for x in audit))
        for row in result['rows']:
            for arm in ARMS:
                for call in row[arm].get('calls',[]):
                    call.pop('session_sha256')
    else:
        if not all(os.getenv(k) for k in ('AGENTARTS_JOINT_URL','AGENTARTS_JOINT_KEY')):
            cli.error('set both AGENTARTS_JOINT_URL and AGENTARTS_JOINT_KEY')
        client=AgentArtsWorkflow(os.environ['AGENTARTS_JOINT_URL'],os.environ['AGENTARTS_JOINT_KEY'],mode='agent')
        result=trial(client,args.rounds,expected)
        ids=[arm['read_id'] for row in result['rows'] for arm in row.values() if arm['ok']]
        result.update(mode='live isolated simulator, transport only',unique_reads=len(ids)==len(set(ids)))
    with args.output.open('x',encoding='utf8') as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
    print(result['summary'])
    return int(not result.get('unique_reads',True) or any(s['passed']!=args.rounds for s in result['summary'].values()))


if __name__=='__main__':
    sys.exit(main())
