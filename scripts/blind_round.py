"""Prepare two independent E05 workbooks; verify provenance files without running a model."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT/'docs/verification/household-blind-e05'
sys.path.insert(0, str(HERE))
from validate_frozen import normalized, read_annotations, read_cases, V11

GROUPS = ('单设备控制','口语别称','数值设定','相对变化','多设备组合',
          '排除与否定','只读查询','指代澄清','定时与条件','不存在或信息不足')
FIELDS = 'id,category,text,status,actions,observations,author,reviewer,scenario_json'.split(',')
LABELS = ('status','actions','observations','scenario_json')


def load(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, strict=True)
        if reader.fieldnames != FIELDS:
            raise ValueError('unexpected header: '+path.name)
        rows = list(reader)
    if any(None in r or None in r.values() or any(v.lstrip().startswith(('=', '+', '@', '-')) for v in r.values()) for r in rows):
        raise ValueError('malformed or spreadsheet-active cell: '+path.name)
    read_annotations(path)
    return rows


def write(path, rows, fields=FIELDS):
    with path.open('x',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def templates():
    for author,reviewer in [('A','B'),('B','A')]:
        yield author,[dict(id=f'{author}{i+1:02}',category=category,author=author,reviewer=reviewer)
                       for i,category in enumerate(c for c in GROUPS for _ in range(6))]


def prepare(root):
    root.mkdir(exist_ok=False,parents=True)
    for author,rows in templates():
        write(root/f'author_{author}.csv',rows)
    base=(HERE.parent/'household-blind-120-baseline/README.md').read_text('utf8')
    catalog=base.split('## 测试设备目录')[1].split('## 标注约定')[0]
    (root/'填写说明.md').write_text("""# 新一轮家庭口语双人盲测

负责人分别发给 A、B 各自的 author 文件与本说明。不要给标注人旧语料、模型输出或另一位的答案。每人独立完成 60 条，每类 6 条，每条使用虚构家庭信息。不要写姓名、联系方式和地址。保留 ID、类别、作者与复核代号。以 UTF-8 CSV 另存。两人都交稿后由负责人运行 blind，再单独发送 review_A.csv 给 A、review_B.csv 给 B。先独立标注，最后才对照作者答案并裁决。使用经同意的两位真人，表格中的代号本身不能证明独立性。

- text 为原话。status 填 awaiting_confirmation、clarification、device_state、read_only_report 或 batch_review。
- actions 只在控制时填写，每行动作格式为实体ID|服务名|数值，开关可省略最后一项。observations 用空格分隔查询实体。澄清时两列留空。
- scenario_json 按需提供 fixture_states、fixture_actions、prior_turns、delay_seconds、trigger、batch_sizes。复核表只携带初态与前轮原话，补齐前轮结果和条件参数后再交卷。
- 单个实体的直接查询用 device_state，复合检查或口语状态报告用 read_only_report。遇见定义不清的情况，保留独立判断，裁决时记录理由。

## 模拟设备目录
"""+catalog,encoding='utf8')


def prior_texts():
    cases,_=read_annotations(HERE.parent/'household-blind-120-baseline/final/household_annotations_blind_120.csv')
    seen={normalized(x['text']) for x in cases}
    for p in (V11/'examples').glob('household_*.jsonl'):
        items,_=read_cases(p)
        seen.update(normalized(x['text']) for x in items)
    return seen


def authors(root):
    seen=prior_texts()
    data={}
    for who,expected in templates():
        rows=load(root/f'author_{who}.csv')
        spec={r['id']:r for r in expected}
        if len(rows)!=60 or {r['id'] for r in rows}!=set(spec):
            raise ValueError('author quota: '+who)
        for row in rows:
            if any(row[k]!=v for k,v in spec[row['id']].items()):
                raise ValueError('author, category or reviewer mismatch: '+row['id'])
            text=normalized(row['text'])
            if not text or text in seen:
                raise ValueError('duplicate or empty text: '+row['id'])
            seen.add(text)
            data[row['id']]=row
    return data


def blind_row(r):
    context=json.loads(r['scenario_json'] or '{}')
    public={k:v for k,v in context.items() if k in ('fixture_actions','fixture_catalog','fixture_states')}
    if 'prior_turns' in context:
        public['prior_turns']=[{'text':t['text']} for t in context['prior_turns']]
    return {**r,**dict.fromkeys(LABELS,''),'scenario_json':json.dumps(public,ensure_ascii=False) if public else ''}


def blind(root):
    data=authors(root)
    for person in ('A','B'):
        rows=[blind_row(x) for x in data.values() if x['reviewer']==person]
        secrets.SystemRandom().shuffle(rows)
        write(root/f'review_{person}.csv',rows)


def compare(root,freeze):
    author=authors(root)
    paths=[root/(k+'_'+who+'.csv') for k in ('author','review') for who in ('A','B')]
    reviews={}
    for who in ('A','B'):
        for r in load(root/f'review_{who}.csv'):
            a=author.get(r['id'])
            if (not a or r['reviewer']!=who or r['id'] in reviews or
                    any(a[k]!=r[k] for k in FIELDS if k not in LABELS)):
                raise ValueError('review differs from blind source: '+r['id'])
            reviews[r['id']]=r
    if reviews.keys()!=author.keys():
        raise ValueError('missing review rows')
    def label(row):
        return tuple(row[k].strip() for k in LABELS[:-1])+(json.loads(row['scenario_json'] or '{}'),)
    diff={i for i,a in author.items() if label(a)!=label(reviews[i])}
    adjudication=root/'decisions.csv'
    if not freeze:
        write(adjudication,[{'id':i} for i in sorted(diff)],['id','choose_author_or_review','reason'])
        return dict(cases=len(author),disagreements=len(diff))
    with adjudication.open(encoding='utf-8-sig',newline='') as f:
        choices=list(csv.DictReader(f,strict=True))
    if len(choices)!=len(diff) or {r['id'] for r in choices}!=diff:
        raise ValueError('incomplete adjudication')
    for r in choices:
        if not r['reason'].strip() or r['choose_author_or_review'] not in ('author','review'):
            raise ValueError('missing decision: '+r['id'])
        if r['choose_author_or_review']=='review':
            author[r['id']]=reviews[r['id']]
    final=root/'final.csv'
    write(final,list(author.values()))
    _,digest=read_annotations(final)
    manifest=dict(cases=len(author),disagreements=len(diff),sha256=digest,
                  sources={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths+[adjudication]},
                  category=Counter(row['category'] for row in author.values()),
                  scope='Format and agreement only; verify independent participation separately')
    with (root/'freeze.json').open('x',encoding='utf8') as f:
        json.dump(manifest,f,indent=2,ensure_ascii=False)
    return manifest


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['prepare','blind','compare','freeze'])
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    if args.folder.resolve().is_relative_to(ROOT):
        parser.error('keep private material outside the repository')
    try:
        action={'prepare':prepare,'blind':blind,'compare':lambda p:compare(p,False),'freeze':lambda p:compare(p,True)}
        print(json.dumps(action[args.stage](args.folder) or {'status':'prepared'},ensure_ascii=False))
    except (OSError,ValueError,csv.Error) as err:
        parser.error(str(err))
