"""Only loopback and test records. No external notification."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch

from care import CareStore
from care_delivery import webhook, Outbox
from care_inbox import Inbox, local_server


class InboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1000
        self.file = Path(tmp.name)/'inbox.sqlite'
        self.inbox = Inbox(self.file,lambda: self.now)
        self.token = secrets.token_hex(24)
        self.server = local_server(self.inbox,self.token,0)
        thread = threading.Thread(target=self.server.serve_forever,args=(.03,),daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.key = 'd'*32
        self.msg = dict(event_id='ha-'+'a'*32,kind='initial',type='ha_sos',delivery_id=self.key,expires_at=1020)

    def post(self,packet,*,path='/inbox',method='POST',token=None):
        conn = HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        try:
            conn.request(method,path,json.dumps(packet), headers={
                'Authorization':'Bearer '+(token or self.token),
                'Idempotency-Key':self.key,'Content-Type':'application/json'})
            res = conn.getresponse()
            self.assertIsNone(res.getheader('Location'))
            self.assertNotIn('event_id',res.read().decode())
            return res.status
        finally:
            conn.close()

    def test_reject_unauthorized_redirect_expired_and_extra_info(self):
        self.assertEqual(self.server.server_address[0],'127.0.0.1')
        self.assertEqual(self.post(self.msg,token='wrong'),401)
        self.assertEqual(self.post(self.msg,path='/inbox?next=/'),404)
        self.assertEqual(self.post(self.msg,method='GET'),501)
        self.assertEqual(self.post(dict(self.msg,expires_at=999)),410)
        for extra in [dict(room='x'),dict(type='simulated'),dict(expires_at=float('nan')),
                      dict(delivery_id='0'*32),dict(event_id='name')]:
            self.assertEqual(self.post(dict(self.msg,**extra)),400)
        self.assertEqual(self.inbox.status(),[])

    def test_restart_and_seen(self):
        self.assertEqual(self.post(self.msg),201)
        self.assertEqual(self.post(self.msg),200)
        self.assertEqual(self.post(dict(self.msg,kind='escalation')),409)
        fresh = Inbox(self.file,lambda:self.now)
        self.assertEqual(len(fresh.status()),1)
        self.assertIsNone(fresh.status()[0]['seen_at'])
        self.assertTrue(fresh.mark_seen(self.key))
        self.now += 1
        fresh.mark_seen(self.key)
        self.assertEqual(self.inbox.status()[0]['seen_at'],1000)
        self.now += 8*86400
        self.assertEqual(fresh.status(),[])

    def test_concurrent_dedup(self):
        with ThreadPoolExecutor(4) as pool:
            codes = list(pool.map(self.post,[self.msg]*4))
        self.assertEqual(sorted(codes),[200,200,200,201])
        other = 'e'*32
        self.assertEqual(self.inbox.receive(other,dict(self.msg,delivery_id=other)),409)

    def test_outbox_to_loopback_inbox(self):
        receiver,send = webhook(f'https://127.0.0.1:{self.server.server_port}/inbox',self.token)
        out = Outbox(CareStore(self.file.parent/'care.sqlite',now=lambda:self.now))
        sensor = 'binary_sensor.fixture'
        out.subscribe(sensor,receiver)
        out.store.create_event(self.msg['event_id'],source='home_assistant',source_entity_id=sensor)
        # TLS termination belongs to the reverse proxy. This test only covers its local HTTP leg.
        with patch('care_delivery.HTTPSConnection',HTTPConnection):
            self.assertEqual(out.deliver_one(sensor,receiver,send),'accepted')
            self.now += 31
            self.assertEqual(out.deliver_one(sensor,receiver,send),'accepted')
        self.assertEqual([r['kind'] for r in self.inbox.status()],['escalation','initial'])
