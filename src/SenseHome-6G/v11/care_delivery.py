"""Optional HA SOS webhook outbox. No network activity in the web service.

Only future activations of a specifically enrolled binary sensor are eligible.
Use a private receiver that persists the idempotency key before acknowledging.
"""
import argparse
import hashlib
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
import uuid

from care import CareStore


def webhook(url, token):
    """Return the destination fingerprint and sender. No redirect or proxy handling."""
    target = urlsplit(url)
    if (target.scheme != 'https' or not target.hostname or target.username is not None
            or target.query or target.fragment or not url.isascii() or '\\' in url
            or not re.fullmatch(r'[!-~]+', url) or not re.fullmatch(r'[!-~]{16,2048}', token)):
        raise ValueError('private HTTPS URL without credentials/query and a bearer token required')
    port = target.port or 443

    def send(payload):
        connection = HTTPSConnection(target.hostname, port, timeout=4)
        try:
            key = payload['delivery_id']
            connection.request('POST', target.path or '/', json.dumps(payload).encode(), {
                'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token,
                'Idempotency-Key': key,
            })
            res = connection.getresponse()
            if res.status not in (200, 201, 202):
                return False
            body = res.read(4097)
            if len(body) > 4096:
                return False
            receipt = json.loads(body)
            return isinstance(receipt, dict) and receipt.get('accepted') is True and receipt.get('delivery_id') == key
        finally:
            connection.close()

    return hashlib.sha256(url.encode()).hexdigest(), send


class Outbox:
    MAX_ATTEMPTS = 5
    LEASE = 20

    def __init__(self, store):
        self.store = store
        with store._write() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sos_routes (
                sensor TEXT PRIMARY KEY, receiver TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS sos_delivery (
                delivery_id TEXT PRIMARY KEY, event TEXT NOT NULL, sensor TEXT NOT NULL,
                receiver TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL, expires REAL NOT NULL,
                lease TEXT, accepted_at REAL, active INTEGER NOT NULL DEFAULT 1, UNIQUE(event,kind))""")
            db.execute("CREATE INDEX IF NOT EXISTS delivery_due ON sos_delivery(sensor,receiver,state,next_at)")
            # SQLite runs these inside the same transaction as CareStore, even across processes.
            db.execute("""CREATE TRIGGER IF NOT EXISTS sos_enqueue AFTER INSERT ON incidents
                WHEN NEW.source='home_assistant' AND NEW.scenario='sos'
                AND NEW.occurred_at BETWEEN NEW.created_at-120 AND NEW.created_at+15
                BEGIN
                  INSERT INTO sos_delivery(delivery_id,event,sensor,receiver,kind,next_at,expires)
                    SELECT lower(hex(randomblob(16))),NEW.id,sensor,receiver,'initial',NEW.created_at,NEW.deadline_at
                    FROM sos_routes WHERE sensor=NEW.source_entity_id;
                END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS sos_transition AFTER UPDATE OF status ON incidents
                WHEN OLD.status='pending_ack' AND NEW.status IN ('acked','escalated')
                BEGIN
                  UPDATE sos_delivery SET state='cancelled',lease=NULL
                    WHERE event=NEW.id AND state IN ('queued','sending');
                  INSERT INTO sos_delivery(delivery_id,event,sensor,receiver,kind,next_at,expires)
                    SELECT lower(hex(randomblob(16))),NEW.id,d.sensor,d.receiver,'escalation',
                           NEW.escalated_at,NEW.deadline_at+180
                    FROM sos_delivery d JOIN sos_routes r ON d.sensor=r.sensor AND d.receiver=r.receiver
                    WHERE d.event=NEW.id AND d.kind='initial' AND d.active=1 AND NEW.status='escalated';
                END""")

    def subscribe(self, sensor, receiver):
        if not re.fullmatch(r'binary_sensor\.[a-z0-9_]{1,100}', sensor):
            raise ValueError('one HA binary_sensor is required')
        with self.store._write() as db:
            db.execute('INSERT OR IGNORE INTO sos_routes VALUES (?,?)', (sensor, receiver))
            if not db.execute("SELECT 1 FROM sos_routes WHERE sensor=? AND receiver=?", (sensor, receiver)).fetchone():
                raise ValueError('disarm the old receiver first')

    def disarm(self, sensor):
        with self.store._write() as db:
            db.execute('DELETE FROM sos_routes WHERE sensor=?', (sensor,))
            db.execute('UPDATE sos_delivery SET active=0 WHERE sensor=? AND active=1', (sensor,))
            db.execute("""UPDATE sos_delivery SET state='cancelled',lease=NULL
                       WHERE sensor=? AND state IN ('queued','sending')""", (sensor,))

    def status(self):
        with self.store._write() as db:
            return dict(routes=db.execute('SELECT count(*) FROM sos_routes').fetchone()[0],
                        counts=dict(db.execute('SELECT state,count(*) FROM sos_delivery GROUP BY state')))

    def deliver_one(self, sensor, receiver, send):
        """Reserve under a short lock, do I/O outside the transaction, fence late callbacks."""
        with self.store._write() as db:
            now = self.store.now()
            self.store._expire(db, now)
            db.execute("""UPDATE sos_delivery SET state='expired',lease=NULL
                          WHERE expires<=? AND state IN ('queued','sending')""", (now,))
            db.execute("""UPDATE sos_delivery SET state='failed',lease=NULL
                          WHERE state='sending' AND attempts>=? AND next_at<=?""", (self.MAX_ATTEMPTS, now))
            item = db.execute("""SELECT * FROM sos_delivery WHERE sensor=? AND receiver=?
                        AND state IN ('queued','sending') AND next_at<=?
                        ORDER BY next_at,delivery_id LIMIT 1""", (sensor, receiver, now)).fetchone()
            if not item:
                return None
            lease = uuid.uuid4().hex
            key = item['delivery_id']
            db.execute("""UPDATE sos_delivery SET state='sending',lease=?,attempts=attempts+1,next_at=?
                          WHERE delivery_id=?""", (lease, now + self.LEASE, key))
        payload = dict(delivery_id=key, kind=item['kind'], event_id=item['event'], type='ha_sos',
                       expires_at=item['expires'])
        try:
            accepted = send(payload) is True
        except (OSError, HTTPException, ValueError, RecursionError):
            accepted = False
        with self.store._write() as db:
            now = self.store.now()
            due = now + 2 ** item['attempts']
            if accepted:
                state = 'accepted'
            elif item['attempts'] + 1 >= self.MAX_ATTEMPTS:
                state = 'failed'
            else:
                state = 'queued' if due < item['expires'] else 'expired'
            updated = db.execute("""UPDATE sos_delivery SET state=?,next_at=?,lease=NULL,accepted_at=?
                                  WHERE delivery_id=? AND lease=?""",
                                 (state, due, now if accepted else None, key, lease)).rowcount
            return state if updated else 'superseded'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('status', 'serve', 'disarm'))
    parser.add_argument('--home', type=Path, default=Path('demo/web'))
    parser.add_argument('--sensor')
    args = parser.parse_args()
    path = args.home / 'care.sqlite'
    if not path.is_file():
        parser.error('use the existing web service home directory')
    box = Outbox(CareStore(path))
    if args.command != 'status' and not args.sensor:
        parser.error('--sensor is required')
    if args.command == 'disarm':
        box.disarm(args.sensor)
    if args.command == 'serve':
        receiver, send = webhook(os.environ.get('SENSEHOME_SOS_URL', ''), os.environ.get('SENSEHOME_SOS_TOKEN', ''))
        box.subscribe(args.sensor, receiver)
        print(json.dumps(box.status()), flush=True)
        try:
            while True:
                result = box.deliver_one(args.sensor, receiver, send)
                if result:
                    print(json.dumps({'result': result}), flush=True)
                else:
                    time.sleep(.5)
        except KeyboardInterrupt:
            pass
    print(json.dumps(box.status()))


if __name__ == '__main__':
    main()
