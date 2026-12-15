"""Session-scoped LocalTunnel supervisor. No background installation or paid resources."""
import json
import queue
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from http.client import HTTPException
from urllib.request import Request, build_opener, HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check(url):
    nonce = secrets.token_hex(12)
    data = json.dumps(dict(jsonrpc='2.0', id=nonce, method='ping')).encode()
    request = Request(url, data, {'Content-Type': 'application/json'})
    with build_opener(NoRedirect).open(request, timeout=10) as res:
        obj = json.loads(res.read(4096))
        return obj == dict(jsonrpc='2.0', id=nonce, result={})


def start(cmd, expected, timeout):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors='replace')
    lines = queue.Queue()

    def drain():
        try:
            for line in proc.stdout:
                if line.startswith('your url is: '):
                    lines.put(line.strip().split()[-1])
        finally:
            lines.put(None)

    threading.Thread(target=drain, daemon=True).start()
    try:
        if lines.get(timeout=timeout) != expected:
            raise RuntimeError('Requested subdomain unavailable')
        return proc
    except BaseException:
        stop(proc)
        raise


def stop(proc):
    if proc is not None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdout.close()


def supervise(port, route, folder, hours, reconnect_test=False):
    if not 0 < hours <= 24:
        raise ValueError('Choose a duration above zero and at most 24 hours')
    npm = shutil.which('npm.cmd') or shutil.which('npm')
    if not npm:
        raise RuntimeError('Node and npm required')
    # Run node directly so that stopping the session also stops its relay process.
    subprocess.run([npm, 'install', '--prefix', folder, '--ignore-scripts', '--no-audit',
                    '--no-fund', '--prefer-offline', 'localtunnel@2.0.2'], check=True, timeout=100)
    script = Path(folder) / 'node_modules/localtunnel/bin/lt.js'
    name = 'sh' + secrets.token_hex(8)
    origin = 'https://' + name + '.loca.lt'
    cmd = ['node', str(script), '--port', str(port), '--local-host', '127.0.0.1',
           '--subdomain', name]
    deadline = time.monotonic() + hours * 3600
    attempts = 0
    first = True
    while time.monotonic() < deadline:
        proc = None
        try:
            proc = start(cmd, origin, min(35, deadline - time.monotonic()))
            misses = 0
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    ok = check(origin + route)
                except (OSError, ValueError, HTTPException):
                    ok = False
                if ok:
                    if first:
                        print('Temporary endpoint:', origin + route, flush=True)
                        first = False
                    print('ping OK', time.strftime('%H:%M:%S'), flush=True)
                    misses = attempts = 0
                    if reconnect_test:
                        reconnect_test = False
                        print('Controlled relay restart', flush=True)
                        break
                else:
                    misses += 1
                    if misses >= 3:
                        break
                try:
                    proc.wait(timeout=max(0, min(120 if ok else 10, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    continue
        except (queue.Empty, RuntimeError):
            print('Waiting for same subdomain', flush=True)
        finally:
            stop(proc)
        attempts += 1
        if attempts >= 12:
            raise RuntimeError('Relay unavailable. Restart and update AgentArts manually.')
        time.sleep(max(0, min(2 ** attempts, 60, deadline - time.monotonic())))
