"""Run the SenseHome web app and a local llama.cpp model as one process group."""

import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


V11 = Path(__file__).resolve().parents[1] / 'src' / 'SenseHome-6G' / 'v11'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--llama-server', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--model-name', default='qwen2.5-1.5b-instruct')
    parser.add_argument('--model-port', type=int, default=18180)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--ha-url', default=os.environ.get('SENSEHOME_HA_URL'))
    parser.add_argument('--data-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if (not args.model.is_file() or not args.llama_server.is_file()
            or not 1 <= args.model_port <= 65535 or not 1 <= args.port <= 65535
            or args.port == args.model_port or args.threads < 1):
        parser.error('Provide existing model and executable paths, valid distinct ports and a positive thread count.')
    args.data_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['SENSEHOME_LOCAL_MODEL_KEY'] = env['LLAMA_API_KEY'] = secrets.token_urlsafe(24)
    model_cmd = [str(args.llama_server.resolve()), '--model', str(args.model.resolve()),
                 '--alias', args.model_name, '--host', '127.0.0.1', '--port', str(args.model_port),
                 '--n-gpu-layers', '0', '--ctx-size', '2048', '--parallel', '1',
                 '--threads', str(args.threads), '--no-webui']
    web_cmd = [sys.executable, '-X', 'utf8', '-B', str(V11 / 'web_demo.py'),
               '--planner', 'local-model', '--local-model-port', str(args.model_port),
               '--local-model-name', args.model_name, '--port', str(args.port),
               '--home', str(args.data_dir.resolve())]
    if args.ha_url:
        web_cmd.extend(('--ha-url', args.ha_url))
    opener = build_opener(ProxyHandler({}))
    health = f'http://127.0.0.1:{args.model_port}/health'
    log_path = args.data_dir / 'llama-server.log'
    with log_path.open('ab') as log:
        child = subprocess.Popen(model_cmd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and child.poll() is None:
                try:
                    with opener.open(health, timeout=1) as response:
                        if response.status == 200:
                            break
                except (URLError, OSError):
                    pass
                time.sleep(0.25)
            else:
                parser.exit(1, f'Local model failed to start. See {log_path}\n')
            env.pop('LLAMA_API_KEY')
            return subprocess.call(web_cmd, env=env)
        except KeyboardInterrupt:
            return 130
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == '__main__':
    raise SystemExit(main())
