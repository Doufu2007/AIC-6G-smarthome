"""Offline validation of consented household trials. No media or participant names."""
import argparse
import csv
import json
import re
import statistics
from collections import defaultdict
from pathlib import Path

FIELDS = ('site,person,event,consent,split,kind,truth,prediction,exposure_s,'
          'distance_cm,noise,language,accepted_ms,seen_ms,ack_ms').split(',')
KINDS = ('speech', 'fall', 'sos')
UNKNOWN = 'unknown'


def check(ok, label):
    if not ok:
        raise ValueError(label)


def number(value, field, low, high):
    check(bool(re.fullmatch('[0-9]{1,10}', value)), field)
    result = int(value)
    check(low <= result <= high, field)
    return result


def validate(r):
    check(set(r) == set(FIELDS) and None not in r.values(), 'missing or extra field')
    for key, prefix, width in [('site','H',8), ('person','P',8), ('event','T',12)]:
        check(re.fullmatch(prefix + '[0-9a-f]{%d}' % width, r[key]), key)
    check(r['consent'] == 'yes', 'consent')
    check(r['split'] in ('dev','test'), 'split')
    k = r['kind']
    check(k in KINDS, 'kind')
    out = dict(r)
    timing = ['accepted_ms','seen_ms','ack_ms']
    if k == 'sos':
        check(not any(r[key] for key in FIELDS[6:12]), 'SOS has unrelated fields')
        last = 0
        for key in timing:
            if r[key]:
                check(last is not None, 'non-contiguous notification sequence')
                last = number(r[key],key,last,604800000)
            else:
                last = None
            out[key] = last
        return out
    check(not any(r[key] for key in timing), 'non-SOS timing')
    check(r['truth'] in ('yes','no'), 'truth')
    check(r['prediction'] in ('yes','no',UNKNOWN), 'prediction')
    out['exposure_s'] = number(r['exposure_s'],'exposure_s',1,86400)
    if k == 'speech':
        out['distance_cm'] = number(r['distance_cm'],'distance_cm',1,2000)
        check(r['noise'] in ('quiet','tv','conversation','other'), 'noise')
        check(r['language'] in ('mandarin','cantonese','other'), 'language')
    else:
        check(not any(r[key] for key in FIELDS[9:12]), 'non-speech conditions')
    return out


def ratio(n,d):
    return round(n/d,5) if d else None


def summary(rows,kind):
    result = dict(events=len(rows),homes=len({r['site'] for r in rows}),
                  people=len({r['person'] for r in rows}))
    if kind == 'sos':
        for key in ('accepted_ms','seen_ms','ack_ms'):
            values = [r[key] for r in rows if r[key] is not None]
            result[key] = dict(observed=len(values),missing=len(rows)-len(values),
                               median=statistics.median(values) if values else None)
        return result
    pos = [r for r in rows if r['truth']=='yes']
    neg = [r for r in rows if r['truth']=='no']
    valid_neg = [r for r in neg if r['prediction']!=UNKNOWN]
    fp = sum(r['prediction']=='yes' for r in neg)
    tp = sum(r['prediction']=='yes' for r in pos)
    result.update(positive=len(pos),negative=len(neg),detected=tp,
                  missed=sum(r['prediction']=='no' for r in pos),
                  positive_unknown=sum(r['prediction']==UNKNOWN for r in pos),
                  false_triggers=fp,negative_unknown=len(neg)-len(valid_neg),
                  detected_per_positive=ratio(tp,len(pos)),false_per_valid_negative=ratio(fp,len(valid_neg)))
    if kind == 'fall':
        seconds = sum(r['exposure_s'] for r in valid_neg)
        result.update(valid_negative_seconds=seconds,triggered_windows_per_hour=ratio(fp*3600,seconds))
    return result


def summarize(records):
    sites, persons, events = {}, {}, set()
    test = defaultdict(list)
    dev = 0
    for i,record in enumerate(records,2):
        try:
            r = validate(record)
            check(r['event'] not in events,'duplicate event')
            events.add(r['event'])
            for field, groups in [('site',sites),('person',persons)]:
                check(groups.setdefault(r[field],r['split'])==r['split'], field+' crosses dev/test')
            if r['split']=='dev':
                dev += 1
                continue
            test[r['kind']].append(r)
        except ValueError as error:
            raise ValueError(f'CSV row {i}: {error}') from None
    strata = {}
    for field in ('distance_cm','language','noise'):
        grouped = defaultdict(list)
        for r in test['speech']:
            key = r[field]
            if field == 'distance_cm':
                key = 'under_150' if key < 150 else ('150_to_299' if key < 300 else '300_plus')
            grouped[key].append(r)
        strata[field] = {k:summary(items,'speech') for k,items in sorted(grouped.items())}
    data = {k:summary(test[k],k) for k in KINDS}
    gaps = []
    for k in KINDS:
        item = data[k]
        if not item['events']:
            gaps.append(k+':no_test_records')
        elif k=='sos':
            gaps.extend(k+':missing_'+f for f in ('accepted_ms','seen_ms','ack_ms') if item[f]['missing'])
        else:
            if item['homes']<2 or item['people']<2:
                gaps.append(k+':limited_diversity')
            if not item['positive'] or not item['negative']:
                gaps.append(k+':missing_class')
            if item['positive_unknown']+item['negative_unknown']:
                gaps.append(k+':unscored')
    if test['speech']:
        if '300_plus' not in strata['distance_cm']:
            gaps.append('speech:missing_far_field')
        for key in ('language','noise'):
            if len(strata[key])<2:
                gaps.append('speech:single_'+key)
    return dict(dev_excluded=dev, test=data, speech_strata=strata, gaps=gaps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--require-coverage',action='store_true')
    args=parser.parse_args()
    try:
        with args.csv.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f,strict=True)
            check(reader.fieldnames==FIELDS,'unexpected header')
            data=summarize(reader)
        text=json.dumps(data,indent=2)
        if args.output:
            with args.output.open('x',encoding='utf8') as out:
                out.write(text+'\n')
        print(text)
        return int(args.require_coverage and bool(data['gaps']))
    except (ValueError,OSError,csv.Error) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    raise SystemExit(main())
