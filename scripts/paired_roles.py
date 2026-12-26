"""Paired, read-only local-model experiment. No device access or remote endpoints."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from math import comb, ceil
from pathlib import Path
import random
import re
import statistics
import time
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError('redirect refused')


def tasks(seed=1226, count=24):
    rng = random.Random(seed)
    for i in range(count):
        target = ['书房', '客厅', '卧室'][i % 3]
        room = {r: [rng.choice(['开','关']), rng.randint(17, 31)] for r in ['书房', '客厅', '卧室']}
        rules = [('刚触发求助', 'SOP-001'), ('超过确认期限仍无人确认', 'SOP-002')]
        rng.shuffle(rules)
        event, sop = rules[i % 2]
        table = '；'.join(f'{k}门磁{v[0]}，温度{v[1]}' for k,v in room.items())
        policy = '；'.join(f'{k}对应{v}' for k,v in rules)
        ask = ['查一下{}门磁、温度及{}的预案号。','{}的门开着吗，多少度？{}时对应哪条规则？',
               '只读巡检{}。门的开关状态和温度都要，再查{}对应编号。','请给我{}的门磁与室温，并查{}的预案。'][i//6%4]
        yield dict(id=i, prompt=table+'。'+policy+'。'+ask.format(target,event),
                   gold=dict(door=room[target][0],temp=room[target][1],sop=sop))


def invoke(port, case, role):
    formats = {'single':'door(开或关)、temp(整数)、sop(预案编号)',
               'inspection':'door(开或关)、temp(整数)', 'care':'sop(预案编号)'}
    system = '你是家庭只读助手。根据用户给出的数据和规则，仅输出一个JSON对象，仅需以下字段：'+formats[role]+'。不要代码围栏或解释。'
    body = dict(messages=[dict(role='system',content=system),dict(role='user',content=case['prompt'])],
                temperature=0,seed=42,max_tokens=80 if role=='single' else 40,stream=False)
    request = Request(f'http://127.0.0.1:{port}/v1/chat/completions',
                      json.dumps(body).encode(),{'Content-Type':'application/json'})
    with build_opener(ProxyHandler({}),LocalOnly()).open(request,timeout=90) as res:
        data = json.load(res)
    raw = data['choices'][0]['message']['content']
    return dict(role=role,raw=raw,answer=parse(role,raw),tokens=data['usage']['total_tokens'])


def parse(role, raw):
    # Accept one complete fenced object, never competing answers or trailing prose.
    fenced=re.fullmatch(r'\s*```(?:json)?\s*([^`]+)\s*```\s*', raw, re.I)
    try:
        parsed = json.loads(fenced[1] if fenced else raw)
    except ValueError:
        parsed = None
    keys = dict(single={'door','temp','sop'},inspection={'door','temp'},care={'sop'})
    valid = (isinstance(parsed,dict) and set(parsed)==keys[role]
             and ('temp' not in parsed or type(parsed['temp']) is int))
    return parsed if valid else None


def paired(rows, arm):
    a = [r['single']['correct'] for r in rows]
    b = [r[arm]['correct'] for r in rows]
    gained = sum(y and not x for x,y in zip(a,b))
    lost = sum(x and not y for x,y in zip(a,b))
    n = gained+lost
    p = min(1,2*sum(comb(n,i) for i in range(min(gained,lost)+1))/2**n)
    return dict(gained=gained,lost=lost,exact_mcnemar_p=p)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port',type=int,default=18181)
    cli.add_argument('--model-file',required=True,type=Path)
    cli.add_argument('--output',required=True,type=Path)
    cli.add_argument('--seed',type=int,default=1226)
    cli.add_argument('--count',type=int,choices=range(1,241),default=24)
    args=cli.parse_args()
    if args.output.exists():
        cli.error('use a new output file')
    cases=list(tasks(args.seed,args.count))
    model=hashlib.sha256()
    with args.model_file.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):
            model.update(block)
    arms=['single','serial','parallel']
    rows=[]
    with ThreadPoolExecutor(2) as pool:
        for case in cases:
            row={'case':case}
            i=case['id']%3
            for arm in arms[i:]+arms[:i]:
                start=time.perf_counter()
                roles=['single'] if arm=='single' else ['inspection','care']
                mapper=pool.map if arm=='parallel' else map
                calls=list(mapper(lambda role:invoke(args.port,case,role),roles))
                result={k:v for call in calls for k,v in (call['answer'] or {}).items()}
                row[arm]=dict(correct=result==case['gold'],ms=round(1000*(time.perf_counter()-start),2),
                              tokens=sum(c['tokens'] for c in calls),calls=calls)
            rows.append(row)
            print(len(rows),[row[a]['correct'] for a in arms],flush=True)
    summary=summarize(rows)
    report=dict(seed=args.seed,count=args.count,scope='local llama.cpp, synthetic read-only snapshots, no AgentArts or device calls',
                model_sha256=model.hexdigest(),cases_sha256=hashlib.sha256(json.dumps(cases).encode()).hexdigest(),
                summary=summary,rows=rows)
    with args.output.open('x',encoding='utf8') as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print(summary)


def summarize(rows):
    arms=['single','serial','parallel']
    summary={}
    for a in arms:
        times=sorted(r[a]['ms'] for r in rows)
        summary[a]=dict(correct=sum(r[a]['correct'] for r in rows),total=len(rows),
                        tokens=sum(r[a]['tokens'] for r in rows),median_ms=statistics.median(times),
                        p95_ms=times[ceil(0.95*len(rows))-1],paired=paired(rows,a) if a!='single' else None)
    return summary


def rescore(path):
    report=json.loads(path.read_text(encoding='utf8'))
    rows=report['rows']
    if [r['case'] for r in rows]!=list(tasks(report.get('seed',1226),report.get('count',24))):
        raise ValueError('unexpected cases')
    for row in rows:
        for arm in ('single','serial','parallel'):
            calls=row[arm]['calls']
            result={k:v for c in calls for k,v in (parse(c['role'],c['raw']) or {}).items()}
            row[arm]['correct']=result==row['case']['gold']
    return summarize(rows)


if __name__=='__main__':
    import sys
    if len(sys.argv)==3 and sys.argv[1]=='--rescore':
        print(json.dumps(rescore(Path(sys.argv[2])),indent=2))
    else:
        main()
