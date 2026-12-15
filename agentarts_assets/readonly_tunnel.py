"""Temporary loopback bridge for SenseHome synthetic MCP reads only."""
import hmac, re
import argparse, sys, json, secrets, threading, tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'agentarts_assets'))
from capture_e02_readonly import ReadonlyCaptureApp
allowed = ['sensehome_list_devices', 'sensehome_get_device_state', 'sensehome_get_household_rules']
health_key = secrets.token_bytes(32)
route = '/' + secrets.token_urlsafe(22) + '/mcp'

def workflow_result(result):
    """Expose a single text value to clients that unpack the structured result."""
    payload = result.get('structuredContent')
    if result.get('isError') or not isinstance(payload, dict) or 'states' not in payload:
        return
    reading = {
        'read_id': secrets.token_hex(5),
        'states': [{k: row[k] for k in ('entity_id', 'state', 'observed_at', 'sampled_at')
                    if k in row} for row in payload['states']],
    }
    text = json.dumps(reading, ensure_ascii=False, separators=(',', ':'))
    # Accommodate workflow engines selecting content after unpacking the payload.
    block = [{'type': 'text', 'text': text}]
    result['structuredContent'] = dict(reading, observed=text, content=block, isError=False)
    result['content'] = [{'type': 'text', 'text': json.dumps(
        {'observed': text, 'content': block, 'isError': False}, ensure_ascii=False)}]


class Handler(BaseHTTPRequestHandler):
    timeout = 35

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            # The relay drops idle preconnected sockets when reconnecting.
            pass


    def log_message(self, *args):
        pass

    def do_GET(self):
        match = re.fullmatch(r'/health/([a-f0-9]{32})', self.path)
        if not match:
            return self.send_error(405)
        body = hmac.digest(health_key, match[1].encode(), 'sha256')
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not secrets.compare_digest(self.path, route):
            return self.send_error(404)
        try:
            n = int(self.headers.get('Content-Length', 0))
            if not 0 < n < 32768:
                return self.send_error(400)
            msg = json.loads(self.rfile.read(n))
            method = msg['method']
            params = msg.get('params') or {}
            tool = params.get('name')
            if method not in ['initialize', 'notifications/initialized', 'ping', 'tools/list', 'tools/call'] or (method == 'tools/call' and tool not in allowed):
                return self.send_error(403)
            out = app.mcp.handle_jsonrpc(msg)
            if method == 'tools/list':
                out['result']['tools'] = [x for x in out['result']['tools'] if x['name'] in allowed]
                for i, item in enumerate(out['result']['tools']):
                    if item['name'] == allowed[1]:
                        out['result']['tools'][i] = dict(item, outputSchema={
                            'type': 'object', 'properties': {'observed': {'type': 'string'}},
                            'required': ['observed']})
            if method == 'tools/call' and tool == allowed[1]:
                workflow_result(out.get('result', {}))
            if method == 'initialize':
                out['result']['capabilities'] = {'tools': {'listChanged': False}}
            result = (out or {}).get('result', {})
            states = result.get('structuredContent', {}).get('states', [])
            with (Path(d) / 'events.jsonl').open('a', encoding='utf8') as fp:
                print(json.dumps(dict(read_id=result.get("structuredContent", {}).get("read_id"), at=datetime.now(timezone.utc).isoformat(), method=method, tool=tool, error=result.get('isError'), states=[(x.get('entity_id'), x.get('state')) for x in states], writes=app.controller.client.calls)), file=fp)
            raw = json.dumps(out, ensure_ascii=False).encode() if out else b''
            self.send_response(200 if out else 202)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception:
            self.send_error(400)


if __name__ == '__main__':
    import os
    from tunnel_session import resume_endpoint, supervise
    parser = argparse.ArgumentParser()
    parser.add_argument('--hours', type=float, default=1.0)
    parser.add_argument('--test-reconnect', action='store_true')
    parser.add_argument('--direct-probe', action='store_true',
                        help='Use a direct HTTPS connection for relay health checks')
    parser.add_argument('--resume', action='store_true',
                        help='Retry your own endpoint from SENSEHOME_TUNNEL_URL')
    args = parser.parse_args()
    previous = os.environ.pop('SENSEHOME_TUNNEL_URL', '')
    name = None
    if args.resume:
        name, route = resume_endpoint(previous)
    with tempfile.TemporaryDirectory() as d, ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        app = ReadonlyCaptureApp(d, secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        print('Temporary log:', d, flush=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            supervise(server.server_port, route, d, args.hours, args.test_reconnect,
                      health_key=health_key, direct=args.direct_probe, name=name)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
