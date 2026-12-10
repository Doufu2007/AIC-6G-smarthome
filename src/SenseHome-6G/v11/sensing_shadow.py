"""Compare an active and candidate RSI model on live CSI and an independent position sensor."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import time

from platform_execution import HAClient
from rsi import ModelRegistry
from sensing_runtime import PositionVerifier, collect_shadow_window


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--area', required=True)
    parser.add_argument('--version', required=True, help='Previously evaluated candidate version')
    commands = parser.add_subparsers(dest='command', required=True)
    watch = commands.add_parser('watch', help='Record each new window until interrupted')
    watch.add_argument('--ha-url', required=True)
    watch.add_argument('--position-sensor', required=True)
    watch.add_argument('--observations', type=Path, required=True)
    report = commands.add_parser('report', help='Export paired accuracy by baseline revision')
    report.add_argument('--include-windows', action='store_true')
    args = parser.parse_args(argv)
    if not args.db.is_file():
        parser.error('Initialize a baseline and evaluate the candidate first')
    try:
        registry = ModelRegistry(args.db, readonly=args.command == 'report')
        if args.command == 'report':
            result = {
                'scope': 'local_live_shadow', 'area_id': args.area, 'candidate_version': args.version,
                'revisions': registry.shadow_report(args.area, args.version, include_windows=args.include_windows),
            }
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        registry.shadow_pair(args.area, args.version)
        token = os.environ.get('SENSEHOME_HA_TOKEN')
        if not token:
            parser.error('Set SENSEHOME_HA_TOKEN for the Home Assistant position sensor')
        client = HAClient(args.ha_url, token)
        verifier = PositionVerifier({args.area: args.position_sensor}, client.get_state_with_timeout)
        last_window = None
        while True:
            result = collect_shadow_window(registry, args.observations, args.area, args.version, verifier,
                                           after=last_window)
            if result is not None:
                last_window = result['observed_at']
                print(json.dumps(result, ensure_ascii=False), flush=True)
            time.sleep(0.25)
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
