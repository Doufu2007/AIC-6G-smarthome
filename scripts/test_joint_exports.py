import json
import unittest
from audit_joint_exports import ARMS, LIVE, audit, fingerprint


def sample():
    row, traces, events, spans = {}, [], [], []
    for name, count in ARMS.items():
        rid = f'{len(events)+1:010x}'
        calls = []
        for index in range(count):
            n = len(traces) + 1
            t = {'会话ID': f'{n:032x}', '请求状态': '成功', 'Trace ID': str(n), 'Total Token': '1,003'}
            calls.append(dict(session_sha256=fingerprint(t), http=200))
            traces.append(t)
            for out in ([rid, 'SOP-002', rid+' SOP-002'] if count == 1 else [[rid], ['SOP-002']][index]):
                spans.append({'会话ID':t['会话ID'], '请求状态':'成功','Span ID':str(len(spans)),'输出':out})
        events.append(dict(read_id=rid, method='tools/call', writes=0, error=False, tool='sensehome_get_device_state',
                           states={'binary_sensor.front_door':'off','sensor.living_temperature':'24'}))
        row[name] = dict(ok=True, read_id=rid, calls=calls)
    return dict(mode=LIVE,rows=[row]), traces, events, spans


class ExportTest(unittest.TestCase):
    def test_complete_and_redacted(self):
        data = sample()
        result = audit(*data)
        self.assertTrue(result['passed'])
        self.assertEqual(result['groups']['serial']['all_rounds_tokens'], 2006)
        for key in ('SOP-002','front_door',data[1][0]['会话ID'],data[2][0]['read_id']):
            self.assertNotIn(key,json.dumps(result))

    def test_failed_corrupted_and_missing(self):
        for mutate in (
            lambda a,t,e,s:t.pop(),
            lambda a,t,e,s:t.append(t[0]),
            lambda a,t,e,s:e.append(e[0]),
            lambda a,t,e,s:e[1].update(writes=1),
            lambda a,t,e,s:t[0].update({'请求状态':'失败'}),
            lambda a,t,e,s:t[0].update({'Total Token':'1,1'}),
            lambda a,t,e,s:t[0].update({'Trace ID':t[1]['Trace ID']}),
            lambda a,t,e,s:a['rows'][0]['joint'].update(ok=False),
            lambda a,t,e,s:a['rows'][0]['joint'].update(read_id=e[1]['read_id']),
            lambda a,t,e,s:s.pop(),
            lambda a,t,e,s:s[0].update({'输出':'unrelated'}),
            lambda a,t,e,s:e[0].update(states={}),
        ):
            data=sample()
            mutate(*data)
            self.assertFalse(audit(*data)['passed'])

    def test_missing_spans_and_archive_rejection(self):
        data=sample()
        result=audit(*data[:3])
        self.assertFalse(result['passed'])
        self.assertEqual(result['groups']['joint']['trace_coverage'],1)
        self.assertIsNone(result['groups']['joint']['all_rounds_tokens'])
        data[0]['mode']='archived SSE parsing only, no latency inference'
        with self.assertRaises(ValueError):
            audit(*data)
