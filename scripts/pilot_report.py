"""Aggregate consented, pseudonymous pilot observations. Never infer bills from token totals."""
import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path
import re
from statistics import median
from math import ceil

ROOT=Path(__file__).resolve().parents[1]
COLUMNS=['site','trial','consent','task','outcome','latency_ms','unsafe_dispatches','tokens','billed_cny']
TASKS={'inspection','care','joint','lighting','leave','other'}
OUTCOMES={'verified','failed','aborted','unknown'}


def integer(value):
    if not re.fullmatch('[0-9]{1,12}',value):
        raise ValueError('expected nonnegative integer')
    return int(value)


def currency(value):
    if not re.fullmatch(r'[0-9]{1,9}(?:\.[0-9]{1,8})?',value):
        raise ValueError('invalid amount')
    return Decimal(value)


def summarize(rows,fixed=None):
    sites=set()
    seen=set()
    times=[]
    outcomes={o:0 for o in sorted(OUTCOMES)}
    charges=[]
    tokens=[]
    errors=0
    for r in rows:
        if (set(r)!=set(COLUMNS) or r['consent']!='yes' or r['task'] not in TASKS
                or r['outcome'] not in OUTCOMES or not re.fullmatch(r'H[0-9a-f]{8}',r['site'])
                or not re.fullmatch(r'T[0-9a-f]{12}',r['trial']) or r['trial'] in seen):
            raise ValueError('invalid, duplicate or unconsented pilot record')
        sites.add(r['site'])
        seen.add(r['trial'])
        times.append(integer(r['latency_ms']))
        outcomes[r['outcome']]+=1
        errors+=integer(r['unsafe_dispatches'])
        if r['tokens']:
            tokens.append(integer(r['tokens']))
        if r['billed_cny']:
            charges.append(currency(r['billed_cny']))
    n=len(times)
    total=sum(charges)+fixed if n and len(charges)==n and fixed is not None else None
    return dict(homes=len(sites),attempts=n,outcomes=outcomes,
                completion_rate=outcomes['verified']/n if n else None,
                unsafe_dispatches=errors if n else None,
                median_ms=median(times) if n else None,p95_ms=sorted(times)[ceil(.95*n)-1] if n else None,
                token_coverage=len(tokens),tokens=sum(tokens) if n and n==len(tokens) else None,
                billed_rows=len(charges),all_in_period_cny=str(total) if total is not None else None,
                per_home_cny=str(round(total/len(sites),4)) if total is not None else None,
                per_verified_task_cny=str(round(total/outcomes['verified'],6))
                    if total is not None and outcomes['verified'] else None)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--csv',type=Path)
    cli.add_argument('--fixed-cny',type=currency,help='Actual same-period gateway, cloud and support charges not in row bills')
    cli.add_argument('--output',type=Path)
    args=cli.parse_args()
    rows=[]
    if args.csv:
        with args.csv.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f)
            if reader.fieldnames!=COLUMNS:
                cli.error('use the exact pilot template')
            rows=list(reader)
    traces=json.loads((ROOT/'docs/verification/production-regression-20261215.json').read_text('utf8'))
    if len({t['trace_sha256'] for t in traces})!=len(traces):
        raise ValueError('duplicate trace')
    usage={t['sample']:t['tokens'] for t in traces}
    historical=dict(scope='selected successful simulator traces only',calls=len(traces),
                    tokens=sum(usage.values()),combined_tokens=usage['final/3'],
                    separate_tokens=usage['final/1']+usage['final/0'],billed_cny=None)
    report=dict(simulator_archive=historical,field_pilot=summarize(rows,args.fixed_cny))
    text=json.dumps(report,indent=2)
    if args.output:
        with args.output.open('x',encoding='utf8') as f:
            f.write(text+'\n')
    print(text)


if __name__=='__main__':
    main()
