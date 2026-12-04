import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from secrets import token_urlsafe

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_gateway


EXPECTED_TOOLS = {
    'sensehome_list_devices',
    'sensehome_get_device_state',
    'sensehome_get_household_rules',
    'sensehome_get_care_incidents',
    'sensehome_get_sensing_status',
    'sensehome_validate_proposal',
}


class GatewayVerifierTests(unittest.TestCase):
    def test_authenticated_request_does_not_forward_token_across_redirect(self):
        class DestinationHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.server.received_authorization = self.headers.get('Authorization')
                self.send_response(200)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                if length > 0:
                    self.rfile.read(length)
                self.send_response(302)
                self.send_header('Location', f'http://127.0.0.1:{destination.server_port}/receive')
                self.end_headers()

            def log_message(self, format, *args):
                pass

        destination = HTTPServer(('127.0.0.1', 0), DestinationHandler)
        source = HTTPServer(('127.0.0.1', 0), RedirectHandler)
        destination.received_authorization = None
        destination_thread = threading.Thread(target=destination.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        source_thread = threading.Thread(target=source.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        destination_thread.start()
        source_thread.start()
        try:
            status, _ = verify_gateway.request_json(
                f'http://localhost:{source.server_port}/redirect', method='POST',
                body={'jsonrpc': '2.0', 'method': 'tools/list'}, token='sentinel-secret',
            )
            self.assertEqual(status, 302)
            self.assertIsNone(destination.received_authorization)
        finally:
            source.shutdown()
            destination.shutdown()
            source.server_close()
            destination.server_close()
            source_thread.join(timeout=2)
            destination_thread.join(timeout=2)

    def test_remote_http_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            verify_gateway.validate_base_url('http://demo.example.com')

    def test_loopback_http_is_allowed_for_private_smoke_test(self):
        self.assertEqual(
            verify_gateway.validate_base_url('http://127.0.0.1:8765', allow_local_http=True),
            'http://127.0.0.1:8765',
        )

    def test_mcp_tool_list_must_be_exactly_non_executable_six(self):
        valid = {'result': {'tools': [{'name': name} for name in sorted(EXPECTED_TOOLS)]}}
        self.assertEqual(verify_gateway.validate_tools(valid), sorted(EXPECTED_TOOLS))

        unsafe = {'result': {'tools': [{'name': name} for name in sorted(EXPECTED_TOOLS)] + [{'name': 'execute'}]}}
        with self.assertRaisesRegex(ValueError, 'tool list'):
            verify_gateway.validate_tools(unsafe)

    def test_verification_checks_auth_and_software_mode(self):
        tool_key = 'test-tool-secret'
        operator_key = 'test-operator-secret'
        calls = []

        def requester(url, method='GET', body=None, token=None, timeout=10):
            calls.append((url.rsplit('/', 1)[-1], method, token))
            if url.endswith('/healthz'):
                return 200, {'status': 'ok'}
            if url.endswith('/api/v1/devices'):
                if token == tool_key:
                    return 200, {'mode': 'software-demo'}
                return 401, {'error': 'unauthorized'}
            if url.endswith('/mcp') and token == operator_key:
                return 403, {'error': 'forbidden'}
            if url.endswith('/mcp') and token == tool_key and body['method'] == 'initialize':
                return 200, {'result': {'protocolVersion': '2025-03-26'}}
            if url.endswith('/mcp') and token == tool_key and body['method'] == 'tools/list':
                return 200, {'result': {'tools': [{'name': name} for name in sorted(EXPECTED_TOOLS)]}}
            if url.endswith('/mcp') and token == tool_key and body['method'] == 'tools/call':
                return 200, {'result': {'isError': False, 'structuredContent': {'mode': 'software-demo', 'items': [{}, {}]}}}
            return 500, {'error': 'unexpected request'}

        result = verify_gateway.verify_gateway(
            'https://demo.example.com', tool_key, operator_key,
            requester=requester,
        )

        self.assertEqual(result['tool_count'], 6)
        self.assertEqual(result['backend_mode'], 'software-demo')
        self.assertIn(('devices', 'GET', None), calls)
        self.assertIn(('mcp', 'POST', operator_key), calls)
        self.assertNotIn(tool_key, json.dumps(result))
        self.assertNotIn(operator_key, json.dumps(result))

    def test_live_v11_software_gateway_smoke_test(self):
        repo_root = Path(__file__).resolve().parents[3]
        v11_dir = repo_root / 'src' / 'SenseHome-6G' / 'v11'
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]

        tool_key = token_urlsafe(32)
        operator_key = token_urlsafe(32)
        environment = os.environ.copy()
        environment['SENSEHOME_TOOL_KEY'] = tool_key
        environment['SENSEHOME_OPERATOR_KEY'] = operator_key
        with tempfile.TemporaryDirectory(prefix='sensehome-gateway-check-') as home:
            process = subprocess.Popen(
                [
                    sys.executable, '-X', 'utf8', '-B', 'web_demo.py',
                    '--home', home, '--bind', '127.0.0.1', '--port', str(port),
                ],
                cwd=v11_dir,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                base_url = f'http://127.0.0.1:{port}'
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        self.fail('v11 software gateway exited before becoming healthy')
                    try:
                        status, health = verify_gateway.request_json(f'{base_url}/healthz', timeout=0.5)
                        if status == 200 and health == {'status': 'ok'}:
                            break
                    except RuntimeError:
                        time.sleep(0.1)
                else:
                    self.fail('v11 software gateway did not become healthy within 12 seconds')

                checker = Path(__file__).with_name('verify_gateway.py')
                checked = subprocess.run(
                    [
                        sys.executable, str(checker), '--base-url', base_url,
                        '--allow-local-http', '--timeout', '3',
                    ],
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(checked.returncode, 0, checked.stderr)
                result = json.loads(checked.stdout)
                self.assertEqual(result['tool_count'], 6)
                self.assertEqual(result['backend_mode'], 'software-demo')
                self.assertNotIn(tool_key, checked.stdout + checked.stderr)
                self.assertNotIn(operator_key, checked.stdout + checked.stderr)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
