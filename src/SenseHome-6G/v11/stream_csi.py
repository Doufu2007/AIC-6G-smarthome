"""Publish room-scoped ESP-CSI summaries to a local file."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import time

from sensing import observe_csi


def collect_window(read, *, area, window_seconds, motion_threshold=5.0, action=None,
                   clock=time.monotonic, wall_clock=lambda: datetime.now(timezone.utc)):
    if (not isinstance(area, str) or not area.strip() or len(area) > 160
            or type(window_seconds) not in (int, float)
            or not 0 < window_seconds <= 30):
        raise ValueError('Specify a room and a CSI window between 0 and 30 seconds')
    if action is not None:
        state, command = action
        if state not in ('open', 'closed', 'partial') or command not in ('open', 'close', 'hold', 'stop'):
            raise ValueError('Invalid measured action or initial state')
    start = wall_clock().astimezone(timezone.utc)
    end = clock() + window_seconds

    def rows():
        tail = b''
        discard_first = False
        while (remaining := end - clock()) > 0:
            chunk = read(min(remaining, 0.05))
            if not chunk:
                continue
            lines = (tail + chunk).split(b'\n')
            tail = lines.pop()
            if discard_first and lines:
                lines.pop(0)
                discard_first = False
            if len(tail) > 65536:
                tail = b''
                discard_first = True
            for line in lines:
                if len(line) <= 65536:
                    yield line.decode('utf-8-sig', errors='replace').strip()

    result = observe_csi(rows(), source='live', motion_threshold=motion_threshold)
    result.update(area_id=area.strip(), observed_at=(start + timedelta(seconds=window_seconds)).isoformat())
    if action is not None:
        result['action_context'] = {
            'initial_state': state, 'action': command,
            'started_at': start.isoformat(), 'window_seconds': window_seconds,
        }
    return result


def write_observation(path, observation):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         prefix=target.stem + '-', suffix='.tmp', delete=False) as file:
            temporary = Path(file.name)
            json.dump(observation, file, ensure_ascii=False, allow_nan=False)
            file.write('\n')
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, help='ESP-CSI UART port')
    parser.add_argument('--area', required=True, help='SenseHome room name or ID')
    parser.add_argument('--output', required=True, type=Path, help='Local observation JSON path')
    parser.add_argument('--baudrate', type=int, default=115200)
    parser.add_argument('--window-seconds', type=float, default=2.0)
    parser.add_argument('--motion-threshold', type=float, default=5.0)
    parser.add_argument('--once', action='store_true', help='Publish one window and exit')
    parser.add_argument('--initial-state', choices=('open', 'closed', 'partial'))
    parser.add_argument('--action', choices=('open', 'close', 'hold', 'stop'))
    args = parser.parse_args()
    if (not 9600 <= args.baudrate <= 921600 or not 0 < args.window_seconds <= 30
            or not math.isfinite(args.motion_threshold) or args.motion_threshold <= 0
            or args.output.suffix.lower() != '.json'):
        parser.error('Invalid UART setting, window, motion threshold, or output extension')
    if bool(args.initial_state) != bool(args.action) or (args.action and not args.once):
        parser.error('Action measurements require --once, --initial-state and --action together')
    try:
        from serial import Serial
    except ImportError:
        parser.error('Install pyserial to read ESP-CSI UART')
    try:
        with Serial(args.port.strip(), args.baudrate, timeout=0.05) as stream:
            def read(timeout):
                stream.timeout = timeout
                return stream.read(max(1, min(stream.in_waiting, 4096)))

            action = None
            if args.action:
                input('Press Enter when the physical action starts. ')
                stream.reset_input_buffer()
                action = (args.initial_state, args.action)
            while True:
                result = collect_window(read, area=args.area, window_seconds=args.window_seconds,
                                        motion_threshold=args.motion_threshold, action=action)
                write_observation(args.output, result)
                if args.once:
                    break
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, EOFError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
