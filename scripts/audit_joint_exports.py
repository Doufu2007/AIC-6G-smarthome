"""Audit isolated AgentArts role trials using local, private exports. No network I/O."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

LIVE = 'live isolated simulator, transport only'
HISTORICAL = 'historical schema check only; no new trials or timing data'
ARMS = {'joint': 1, 'serial': 2, 'parallel': 2}
REFERENCE = Path(__file__).resolve().parents[1]/'docs/verification/production-regression-20261215.json'


def historical_shape():
    saved = {s['sample']: s for s in json.loads(REFERENCE.read_text(encoding='utf8'))}
    def example(*ids):
        records = [saved['final/' + str(i)] for i in ids]
        return dict(ok=True, read_id=records[0]['read_id'],
                    calls=[dict(session_sha256=r['session_sha256'], http=r['http']) for r in records])
    # A paired file format fixture only. There was no documented split trial.
    return dict(mode=HISTORICAL, rows=[dict(combined_archive=example(3), two_separate_archive=example(1, 0))])


def load_csv(path, fields):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(fields).issubset(reader.fieldnames or []):
            raise ValueError('unexpected CSV schema')
        return list(reader)


def fingerprint(row):
    return hashlib.sha256(row['会话ID'].encode()).hexdigest()


def audit(report, traces, events, spans=None, *, archive=False):
    arms = {'combined_archive': 1, 'two_separate_archive': 2} if archive else ARMS
    rows = report['rows']
    if (report['mode'] != (HISTORICAL if archive else LIVE) or not isinstance(rows, list)
            or not 1 <= len(rows) <= 30 or any(set(r) != set(arms) for r in rows)):
        raise ValueError('unexpected trial or arms')
    roots, tools, parts = defaultdict(list), defaultdict(list), defaultdict(list)
    for t in traces:
        roots[fingerprint(t)].append(t)
    tids = Counter(t['Trace ID'] for t in traces)
    for event in events:
        if event.get('read_id'):
            tools[event['read_id']].append(event)
    for span in spans or []:
        parts[fingerprint(span)].append(span)
    attempts = [r[a] for r in rows for a in arms]
    reads = Counter(a.get('read_id') for a in attempts)
    sessions = Counter(c['session_sha256'] for a in attempts for c in a.get('calls', []))
    reasons = []
    if any(type(e.get('writes')) is not int or e['writes'] != 0 for e in events):
        reasons.append('write_or_missing_count')
    if report.get('unique_reads', True) is not True:
        reasons.append('client_reused_read_id')
    if spans is None:
        reasons.append('missing_span_export')
    if not archive and any(e.get('method') == 'tools/call' and e.get('read_id') not in reads for e in events):
        reasons.append('unmatched_tool_call')
    if not archive and any(e.get('method') == 'tools/call' and not e.get('read_id') for e in events):
        reasons.append('tool_call_without_read_id')
    groups = {}
    for name, count in arms.items():
        problems = []
        accepted = verified_tokens = linked = 0
        for i, row in enumerate(rows, 1):
            arm = row[name]
            errors = []
            calls = arm.get('calls', [])
            rid = arm.get('read_id')
            if arm.get('ok') is not True or len(calls) != count:
                errors.append('client_failure_or_missing_calls')
            if not isinstance(rid, str) or not re.fullmatch('[a-f0-9]{10}', rid) or reads[rid] != 1 or len(tools[rid]) != 1:
                errors.append('missing_or_repeated_read')
            else:
                event = tools[rid][0]
                states = dict(event['states'])
                if (event.get('method') != 'tools/call' or event.get('tool') != 'sensehome_get_device_state'
                        or event.get('error') is not False or event.get('writes') != 0
                        or states != {'binary_sensor.front_door': 'off', 'sensor.living_temperature': '24'}):
                    errors.append('invalid_mcp_observation')
            subtotal = 0
            for j, call in enumerate(calls):
                sid = call['session_sha256']
                if (type(call.get('http')) is not int or not 200 <= call['http'] < 300 or sessions[sid] != 1
                        or len(roots[sid]) != 1):
                    errors.append('http_or_session_or_trace_count')
                    continue
                trace = roots[sid][0]
                tokens = trace['Total Token']
                if (trace['请求状态'] != '成功' or not re.fullmatch(r'[a-f0-9]{32}',trace['会话ID'])
                        or not trace['Trace ID'].strip() or tids[trace['Trace ID']] != 1
                        or not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)', tokens)):
                    errors.append('invalid_trace_or_tokens')
                    continue
                linked += 1
                subtotal += int(tokens.replace(',', ''))
                if spans is None:
                    continue
                chunks = parts[sid]
                if (not chunks or len({s['Span ID'] for s in chunks}) != len(chunks)
                        or not all(s['请求状态'] == '成功' and s['Span ID'].strip() for s in chunks)):
                    errors.append('missing_duplicate_or_failed_span')
                    continue
                read = [bool(rid and rid in s['输出']) for s in chunks]
                rule = ['SOP-002' in s['输出'] for s in chunks]
                if count == 1:
                    if not {(True, False), (False, True), (True, True)}.issubset(zip(read, rule)):
                        errors.append('missing_joint_evidence')
                elif (j == 0 and not any(read)) or (j == 1 and (any(read) or not any(rule))):
                    errors.append('missing_split_evidence')
            if errors:
                problems.append(dict(round=i, codes=sorted(set(errors))))
            elif not reasons:
                accepted += 1
                verified_tokens += subtotal
        groups[name] = dict(rounds=len(rows), expected_traces=count*len(rows), matched_traces=linked,
                            trace_coverage=linked/(count*len(rows)), verified_rounds=accepted,
                            verified_tokens=verified_tokens if accepted else None,
                            all_rounds_tokens=verified_tokens if accepted == len(rows) else None,
                            failures=problems)
    return dict(scope=HISTORICAL if archive else 'live isolated export cross-check',
                passed=not reasons and all(g['verified_rounds']==len(rows) for g in groups.values()),
                blockers=reasons, groups=groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--trial', type=Path)
    mode.add_argument('--historical', action='store_true')
    parser.add_argument('--traces', type=Path, required=True)
    parser.add_argument('--events', type=Path, required=True)
    parser.add_argument('--spans', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        trial = historical_shape() if args.historical else json.loads(args.trial.read_text(encoding='utf-8-sig'))
        root = load_csv(args.traces, ['请求状态','会话ID','Trace ID','Total Token'])
        spans = load_csv(args.spans,['请求状态','会话ID','Span ID','输出']) if args.spans else None
        events = [json.loads(s) for s in args.events.read_text(encoding='utf-8-sig').splitlines() if s.strip()]
        result = audit(trial, root, events, spans, archive=args.historical)
        text = json.dumps(result, indent=2, allow_nan=False)
        if args.out:
            with args.out.open('x', encoding='utf8', newline='\n') as target:
                target.write(text + '\n')
        print(text)
        return 0 if result['passed'] else 1
    except (ValueError, TypeError, KeyError, AttributeError, OSError, csv.Error):
        print('Invalid local export, schema or output path. No data printed.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
