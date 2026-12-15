"""Exercise the health and address checks without contacting a tunnel provider."""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tunnel_session as relay


class TunnelGuardTests(unittest.TestCase):
    def test_relay_proofs_are_bound_to_nonce_and_local_process(self):
        import hmac
        key = b'local-only'
        with patch.object(relay, 'build_opener') as build:
            def answer(req, timeout):
                nonce = req.full_url.split('/')[-1]
                return io.BytesIO(hmac.digest(key, nonce.encode(), 'sha256'))
            build.return_value.open.side_effect = answer
            self.assertTrue(relay.verify_relay('https://test.invalid', key))
            self.assertFalse(relay.verify_relay('https://test.invalid', b'other'))

    def test_resume_only_generated_address(self):
        name = 'sh' + 'a' * 16
        route = '/' + 'Z_' * 15 + '/mcp'
        url = 'https://' + name + '.loca.lt' + route
        self.assertEqual(relay.resume_endpoint(url), (name, route))
        for bad in [url + '?x', url.replace('https:', 'http:'),
                    url.replace('.lt/', '.lt.example/'), url[:-1], '']:
            with self.assertRaises(ValueError):
                relay.resume_endpoint(bad)

    def test_direct_probe_preserves_redirect_guard(self):
        with patch.object(relay, 'build_opener') as build:
            build.return_value.open.return_value = io.BytesIO(b'{}')
            self.assertFalse(relay.check('https://test.invalid', direct=True))
            guard, proxy = build.call_args.args
            self.assertIs(guard, relay.NoRedirect)
            self.assertEqual(proxy.proxies, {})

    def test_other_address_is_terminated(self):
        process = Mock(stdout=io.StringIO('your url is: https://other.invalid\n'))
        process.poll.return_value = None
        with patch.object(relay.subprocess, 'Popen', return_value=process):
            with self.assertRaises(RuntimeError):
                relay.start(['node'], 'https://wanted.invalid', 2)
        process.terminate.assert_called_once()

    def test_ping_requires_current_nonce(self):
        with patch.object(relay, 'build_opener') as build:
            def answer(req, timeout):
                return io.BytesIO(json.dumps(dict(jsonrpc='2.0', result={},
                                                  id=json.loads(req.data)['id'])).encode())
            build.return_value.open.side_effect = answer
            self.assertTrue(relay.check('https://test.invalid'))
            build.return_value.open.side_effect = None
            build.return_value.open.return_value = io.BytesIO(b'{"jsonrpc":"2.0","result":{},"id":"old"}')
            self.assertFalse(relay.check('https://test.invalid'))

    def test_time_limits(self):
        for hours in [0, -1, 25, float('nan')]:
            with self.assertRaises(ValueError):
                relay.supervise(1234, '/test', 'unused', hours, health_key=b'test')
