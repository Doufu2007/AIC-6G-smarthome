"""Temporary loopback bridge for SenseHome synthetic MCP reads only."""
import sys, json, secrets, time, subprocess, threading, tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'agentarts_assets'))
from capture_e02_readonly import ReadonlyCaptureApp
allowed = ['sensehome_list_devices', 'sensehome_get_device_state', 'sensehome_get_household_rules']
route = '/' + secrets.token_urlsafe(22) + '/mcp'

class Handler(BaseHTTPRequestHandler):

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(405)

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
            if method == 'initialize':
                out['result']['capabilities'] = {'tools': {'listChanged': False}}
            result = (out or {}).get('result', {})
            states = result.get('structuredContent', {}).get('states', [])
            with (Path(d) / 'events.jsonl').open('a', encoding='utf8') as fp:
                print(json.dumps(dict(at=datetime.now(timezone.utc).isoformat(), method=method, tool=tool, error=result.get('isError'), states=[(x.get('entity_id'), x.get('state')) for x in states], writes=app.controller.client.calls)), file=fp)
            raw = json.dumps(out, ensure_ascii=False).encode() if out else b''
            self.send_response(200 if out else 202)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception:
            self.send_error(400)
if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as d, ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        app = ReadonlyCaptureApp(d, secrets.token_urlsafe(32), secrets.token_urlsafe(32))
        print('Private path:', route, 'Temporary log:', d, flush=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with subprocess.Popen(['npx.cmd', '--yes', 'localtunnel@2.0.2', '--local-host', '127.0.0.1', '--port', str(server.server_port)]) as proxy:
            try:
                proxy.wait(timeout=3600)
            except (KeyboardInterrupt, subprocess.TimeoutExpired):
                pass
            finally:
                server.shutdown()
                proxy.terminate()
