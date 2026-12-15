import readonly_tunnel as t
from http.client import HTTPConnection
import json,threading,tempfile,secrets
with tempfile.TemporaryDirectory() as t.d,t.ThreadingHTTPServer(('127.0.0.1',0),t.Handler) as server:
    t.app=t.ReadonlyCaptureApp(t.d,secrets.token_urlsafe(32),secrets.token_urlsafe(32))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    for path,tool,code in [(t.route,t.allowed[1],200),(t.route,'write',403),('/mcp',t.allowed[1],404)]:
        c=HTTPConnection(*server.server_address,timeout=3)
        c.request('POST',path,json.dumps(dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=tool,arguments=dict(entity_ids=['binary_sensor.front_door','sensor.living_temperature'],response_format='json')))))
        r=c.getresponse()
        print(code,r.status)
        assert code==r.status
        if code==200:assert [x['state'] for x in json.loads(r.read())['result']['structuredContent']['states']]==['off','24']
        c.close()
    assert t.app.controller.client.calls==0
    server.shutdown()
