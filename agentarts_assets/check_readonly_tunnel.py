"""Exercise the actual bridge handler on loopback, without an external tunnel."""
from http.client import HTTPConnection
import json
import secrets
import tempfile
import threading
import unittest

import readonly_tunnel as t
from workflow_nodes import inspection, m1


class BridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t.d = tmp.name
        t.app = t.ReadonlyCaptureApp(t.d, secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        self.server = t.ThreadingHTTPServer(('127.0.0.1', 0), t.Handler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def call(self, tool=t.allowed[1], path=t.route, status=200, method='tools/call'):
        params = {'name': tool, 'arguments': {
            'entity_ids': ['binary_sensor.front_door', 'sensor.living_temperature'],
            'response_format': 'json'}}
        body = dict(jsonrpc='2.0', id=1, method=method,
                    params=params if method == 'tools/call' else {})
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        try:
            conn.request('POST', path, json.dumps(body))
            response = conn.getresponse()
            self.assertEqual(response.status, status)
            if status == 200:
                return json.loads(response.read())['result']
        finally:
            conn.close()

    def test_both_cloud_bindings(self):
        tools = {v['name']: v for v in self.call(method='tools/list')['tools']}
        self.assertEqual(set(tools), set(t.allowed))
        schema = tools[t.allowed[1]]['outputSchema']
        self.assertEqual(schema['properties']['observed']['type'], 'string')
        ids = set()
        for _ in range(2):
            result = self.call()
            structured = result['structuredContent']
            wire = json.loads(result['content'][0]['text'])
            for payload in (wire, structured):
                old = json.loads(m1({'content': payload['content']})['observed'])
                new = json.loads(inspection({'content': payload['observed']})['observed'])
                self.assertEqual(old, new)
                self.assertEqual(new['read_id'], structured['read_id'])
                self.assertEqual(new['states'], structured['states'])
                self.assertEqual([x['state'] for x in new['states']], ['off', '24'])
                ids.add(new['read_id'])
        self.assertEqual(len(ids), 2)
        self.assertEqual(t.app.controller.client.calls, 0)

    def test_no_synthetic_fallback(self):
        for node in (inspection, m1):
            self.assertEqual(node({}), {'observed': 'null'})
        error = {'isError': True, 'content': []}
        t.workflow_result(error)
        self.assertNotIn('structuredContent', error)

    def test_read_only(self):
        self.call(tool='write', status=403)
        self.call(path='/mcp', status=404)
        self.assertEqual(t.app.controller.client.calls, 0)


if __name__ == '__main__':
    unittest.main()
