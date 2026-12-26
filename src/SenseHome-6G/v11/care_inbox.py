"""Local SOS receiver. No outbound I/O. Expose only POST /inbox via a private TLS proxy."""
import argparse
from contextlib import closing
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate JSON key')
    return result


class Inbox:
    def __init__(self, path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.open()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS received (
                delivery TEXT PRIMARY KEY, event TEXT NOT NULL, kind TEXT NOT NULL,
                expires REAL NOT NULL, accepted REAL NOT NULL, seen REAL,
                UNIQUE(event, kind))""")

    def open(self):
        return sqlite3.connect(self.path, timeout=2)

    def receive(self, key, data):
        if type(data) is not dict or set(data) != {'delivery_id','type','event_id','kind','expires_at'}:
            return 400
        expiry, event, kind = data['expires_at'], data['event_id'], data['kind']
        if (type(key) is not str or not re.fullmatch('[0-9a-f]{32}', key)
                or data['delivery_id'] != key or data['type'] != 'ha_sos'
                or type(event) is not str or not re.fullmatch('ha-[0-9a-f]{32}', event)
                or kind not in ('initial', 'escalation') or type(expiry) not in (int, float)
                or not 0 < expiry < 253402300800 or not math.isfinite(expiry)):
            return 400
        with closing(self.open()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            if expiry <= now:
                return 410
            if expiry > now + 86400 + 180 + 15:
                return 400
            # Keep receipts through the sender's final retry window. Never log the envelope.
            db.execute('DELETE FROM received WHERE expires < ?', (now - 7 * 86400,))
            row = db.execute('SELECT event,kind,expires FROM received WHERE delivery=?', (key,)).fetchone()
            if row:
                return 200 if row == (event,kind,expiry) else 409
            inserted = db.execute('INSERT OR IGNORE INTO received VALUES (?,?,?,?,?,NULL)',
                                  (key,event,kind,expiry,now)).rowcount
            return 201 if inserted else 409

    def status(self):
        with closing(self.open()) as db, db:
            now = self.clock()
            db.execute('DELETE FROM received WHERE expires < ?', (now - 7 * 86400,))
            rows = db.execute('SELECT delivery,kind,accepted,expires,seen FROM received ORDER BY accepted DESC')
            return [dict(delivery_id=d, kind=k, accepted_at=a, expired=e <= now, seen_at=s)
                    for d,k,a,e,s in rows]

    def mark_seen(self, key):
        with closing(self.open()) as db, db:
            return bool(db.execute('UPDATE received SET seen=COALESCE(seen,?) WHERE delivery=?',
                                   (self.clock(),key)).rowcount)


class Handler(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        pass

    def reply(self, code, key=None):
        result = {'accepted': False} if code not in (200,201) else {'accepted': True, 'delivery_id': key}
        body = json.dumps(result).encode()
        self.send_response_only(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, *args):
        self.reply(code)

    def do_POST(self):
        if self.path != '/inbox' or self.requestline.split()[1] != '/inbox':
            return self.reply(404)
        auth = self.headers.get_all('Authorization', [])
        if len(auth) != 1 or not hmac.compare_digest(auth[0].encode(),self.server.authorization):
            return self.reply(401)
        keys = self.headers.get_all('Idempotency-Key', [])
        sizes = self.headers.get_all('Content-Length', [])
        if (len(keys) != 1 or len(sizes) != 1 or 'Transfer-Encoding' in self.headers
                or not re.fullmatch('[1-9][0-9]{0,3}',sizes[0]) or int(sizes[0]) > 4096
                or self.headers.get_content_type() != 'application/json'):
            return self.reply(400)
        try:
            buf = self.rfile.read(int(sizes[0]))
            if len(buf) != int(sizes[0]):
                return self.reply(400)
            packet = json.loads(buf.decode('utf8'),object_pairs_hook=unique_fields)
            code = self.server.inbox.receive(keys[0], packet)
        except (ValueError, RecursionError):
            return self.reply(400)
        except (OSError, sqlite3.Error):
            return self.reply(503)
        self.reply(code,keys[0])


def local_server(inbox, token, port=8876):
    if not re.fullmatch(r'[!-~]{16,2048}',token):
        raise ValueError('Set SENSEHOME_SOS_TOKEN in the receiver environment')
    server = ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.inbox, server.authorization = inbox, ('Bearer '+token).encode('ascii')
    return server


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('command', choices=('serve','status','seen'))
    cli.add_argument('--db',type=Path,default=Path.home()/'.sensehome-inbox'/'inbox.sqlite')
    cli.add_argument('--port',type=int,default=8876)
    cli.add_argument('--delivery-id')
    args = cli.parse_args()
    if os.name == 'posix':
        os.umask(0o077)
    if args.command != 'serve' and not args.db.is_file():
        cli.error('Specify the existing inbox database')
    box = Inbox(args.db)
    if args.command == 'serve':
        with local_server(box,os.environ.get('SENSEHOME_SOS_TOKEN',''),args.port) as server:
            server.serve_forever()
    elif args.command == 'status':
        print(json.dumps(box.status(),indent=2))
    elif not box.mark_seen(args.delivery_id):
        cli.error('unknown delivery ID')
    else:
        print('seen')


if __name__ == '__main__':
    main()
