"""The only network socket here is bound to loopback with a one-use test certificate."""
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler
from http.client import HTTPSConnection
from importlib.util import find_spec
import ipaddress
import json
from pathlib import Path
import ssl
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from care import CareStore
from care_delivery import Outbox, webhook


@unittest.skipUnless(find_spec('cryptography'), 'optional TLS test needs cryptography')
class LocalTls(unittest.TestCase):
    def test_retry_receiver_deduplicates_after_lost_receipt(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        key = ec.generate_private_key(ec.SECP256R1())
        dn = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'localhost')])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(dn).issuer_name(dn).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
                .add_extension(x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
                .sign(key, hashes.SHA256()))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        pem = root / 'self.pem'
        pk = root / 'key.pem'
        pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        pk.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(pem, pk)
        client = ssl.create_default_context(cafile=str(pem))
        receipts = set()
        calls = []
        token = 'loopback-test-only'

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                packet = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                delivery = packet['delivery_id']
                if (self.path != '/inbox' or self.headers['Authorization'] != 'Bearer ' + token
                        or delivery != self.headers['Idempotency-Key']):
                    self.send_error(400)
                    return
                calls.append(delivery)
                if delivery not in receipts:
                    receipts.add(delivery)
                    return  # connection closed after acceptance, before response
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(dict(accepted=True, delivery_id=delivery)).encode())

            def log_message(self, *_):
                pass

        with HTTPServer(('127.0.0.1', 0), Receiver) as server:
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
            thread.start()
            try:
                receiver, send = webhook(f'https://127.0.0.1:{server.server_port}/inbox', token)
                sensor = 'binary_sensor.test'
                clock = time.time()
                box = Outbox(CareStore(root / 'test.sqlite', now=lambda: clock))
                box.subscribe(sensor, receiver)
                box.store.create_event('ha-test', source='home_assistant', source_entity_id=sensor)
                with patch('care_delivery.HTTPSConnection',
                           lambda *a, **kw: HTTPSConnection(*a, **kw, context=client)):
                    self.assertEqual(box.deliver_one(sensor, receiver, send), 'queued')
                    clock += 1
                    self.assertEqual(box.deliver_one(sensor, receiver, send), 'accepted')
                self.assertEqual((len(calls), len(receipts)), (2, 1))
            finally:
                server.shutdown()
                thread.join(2)
