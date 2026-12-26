"""Publish room-scoped ESP-CSI summaries to a local file."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import sys
import tempfile
import threading
import time

from sensing import observe_csi


MAX_MOTION_EVENT_LAG_SECONDS = 0.25


class MissedMotionWindow(ValueError):
    pass


@dataclass(frozen=True)
class ActionMarker:
    initial_state: str
    action: str
    started_at: datetime
    monotonic_start: float
    platform_context_id: str | None = None


def cover_action_marker(entity, previous, current, received_at, received_monotonic):
    """Map a low-latency HA motion transition to the collector's monotonic clock."""
    if not isinstance(previous, dict) or not isinstance(current, dict):
        return None
    if previous.get('entity_id') != entity or current.get('entity_id') != entity:
        return None
    action = {'opening': 'open', 'closing': 'close'}.get(current.get('state'))
    initial = previous.get('state')
    if action is None or initial not in ('open', 'closed'):
        return None
    attributes = previous.get('attributes')
    position = attributes.get('current_position') if isinstance(attributes, dict) else None
    if type(position) in (int, float) and 0 < position < 100:
        initial = 'partial'
    try:
        changed = datetime.fromisoformat(current['last_changed'])
        lag = (received_at - changed).total_seconds()
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not 0 <= lag <= MAX_MOTION_EVENT_LAG_SECONDS:
        return None
    context = current.get('context')
    context_id = context.get('id') if isinstance(context, dict) else None
    if not isinstance(context_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', context_id):
        context_id = None
    return ActionMarker(initial, action, changed.astimezone(timezone.utc), received_monotonic - lag, context_id)


def collect_window(read, *, area, window_seconds, motion_threshold=5.0, action=None, marker=None, profile=None,
                   clock=time.monotonic, wall_clock=lambda: datetime.now(timezone.utc)):
    if (not isinstance(area, str) or not area.strip() or len(area) > 160
            or type(window_seconds) not in (int, float)
            or not 0 < window_seconds <= 30):
        raise ValueError('Specify a room and a CSI window between 0 and 30 seconds')
    if action is not None:
        state, command = action
        if state not in ('open', 'closed', 'partial') or command not in ('open', 'close', 'hold', 'stop'):
            raise ValueError('Invalid measured action or initial state')
    capture_lag = None
    if marker is None:
        start = wall_clock().astimezone(timezone.utc)
        end = clock() + window_seconds
    else:
        if action is not None:
            raise ValueError('Specify one action timestamp source')
        capture_lag = clock() - marker.monotonic_start
        if not 0 <= capture_lag <= min(MAX_MOTION_EVENT_LAG_SECONDS, window_seconds / 10):
            raise MissedMotionWindow('Home Assistant motion event exceeded the collection lag budget')
        start = marker.started_at
        end = marker.monotonic_start + window_seconds
        state, command = marker.initial_state, marker.action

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

    result = observe_csi(rows(), source='live', motion_threshold=motion_threshold,
                         shape_threshold=profile['threshold'] if profile else None)
    if profile:
        if (profile['area_id'] != area.strip() or profile['window_seconds'] != window_seconds
                or result.get('channel') != profile['channel']):
            result.update(status='missing', reason='profile_or_channel_mismatch')
        result['calibration_id'] = profile['training_digest']
        # Existing action-state registries were fitted on raw amplitude classes.
        # Publish the calibrated decision in shadow until a compatible retrain.
        result['shape_status'] = result['status']
        if result['status'] != 'missing':
            result['status'] = result['amplitude_status']
        result['decision_feature'] = 'amplitude'
        result['threshold'] = motion_threshold
        result['shape_threshold'] = profile['threshold']
    result.update(area_id=area.strip(), observed_at=(start + timedelta(seconds=window_seconds)).isoformat())
    if action is not None or marker is not None:
        result['action_context'] = {
            'initial_state': state, 'action': command,
            'started_at': start.isoformat(), 'window_seconds': window_seconds,
        }
        if marker is not None:
            result['action_context'].update(marker_source='home_assistant_motion_transition',
                                            capture_lag_ms=round(capture_lag * 1000, 3))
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


def capture_cover_windows(registry, entity, stream, read, args):
    markers = Queue(maxsize=1)
    stop = threading.Event()

    def on_transition(previous, current):
        marker = cover_action_marker(entity, previous, current, datetime.now(timezone.utc), time.monotonic())
        if marker is not None:
            try:
                markers.put_nowait(marker)
            except Full:
                print('CSI capture already has a pending motion event.', file=sys.stderr)

    registry.on_state_change = on_transition
    listener = threading.Thread(target=registry.run, args=(stop, lambda: None, lambda error: print(
        f'Home Assistant connection unavailable ({error}). Retrying.', file=sys.stderr)), daemon=True)
    listener.start()
    try:
        while True:
            try:
                marker = markers.get(timeout=0.5)
            except Empty:
                continue
            stream.reset_input_buffer()
            try:
                observation = collect_window(read, area=args.area, window_seconds=args.window_seconds,
                                             motion_threshold=args.motion_threshold, marker=marker, profile=args.profile)
            except MissedMotionWindow as exc:
                print(exc, file=sys.stderr)
                continue
            observation['action_context']['cover_entity'] = entity
            if marker.platform_context_id:
                observation['action_context']['platform_context_id'] = marker.platform_context_id
            write_observation(args.output, observation)
            if args.once:
                return
    finally:
        stop.set()
        listener.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, help='ESP-CSI UART port')
    parser.add_argument('--area', required=True, help='SenseHome room name or ID')
    parser.add_argument('--output', required=True, type=Path, help='Local observation JSON path')
    parser.add_argument('--baudrate', type=int, default=115200)
    parser.add_argument('--window-seconds', type=float, default=2.0)
    parser.add_argument('--motion-threshold', type=float, default=5.0)
    parser.add_argument('--profile', type=Path, help='Local CSI shape calibration from csi_calibration.py')
    parser.add_argument('--once', action='store_true', help='Publish one window and exit')
    parser.add_argument('--initial-state', choices=('open', 'closed', 'partial'))
    parser.add_argument('--action', choices=('open', 'close', 'hold', 'stop'))
    parser.add_argument('--ha-url', help='Home Assistant URL for action-triggered capture')
    parser.add_argument('--cover-entity', help='HA cover entity whose movement starts each CSI window')
    args = parser.parse_args()
    if args.profile:
        from csi_calibration import read_profile
        try:
            args.profile = read_profile(args.profile, args.area, args.window_seconds)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    if (not 9600 <= args.baudrate <= 921600 or not 0 < args.window_seconds <= 30
            or not math.isfinite(args.motion_threshold) or args.motion_threshold <= 0
            or args.output.suffix.lower() != '.json'):
        parser.error('Invalid UART setting, window, motion threshold, or output extension')
    if bool(args.initial_state) != bool(args.action) or (args.action and not args.once):
        parser.error('Action measurements require --once, --initial-state and --action together')
    registry = None
    if args.ha_url or args.cover_entity:
        if not args.ha_url or not re.fullmatch(r'cover\.[a-z0-9_]+', args.cover_entity or '') or args.action:
            parser.error('HA motion capture requires --ha-url and --cover-entity and uses HA for action timing')
        token = os.environ.get('SENSEHOME_HA_TOKEN')
        if not token:
            parser.error('Set SENSEHOME_HA_TOKEN for Home Assistant motion capture')
        from ha_registry import HomeAssistantRegistry

        try:
            HomeAssistantRegistry.require_dependency()
            registry = HomeAssistantRegistry(args.ha_url, token)
        except ImportError:
            parser.error('Install websockets >= 15, < 17 for Home Assistant motion capture')
        except ValueError as exc:
            parser.error(str(exc))
    try:
        from serial import Serial
    except ImportError:
        parser.error('Install pyserial to read ESP-CSI UART')
    try:
        with Serial(args.port.strip(), args.baudrate, timeout=0.05) as stream:
            def read(timeout):
                stream.timeout = timeout
                return stream.read(max(1, min(stream.in_waiting, 4096)))

            if registry is not None:
                capture_cover_windows(registry, args.cover_entity, stream, read, args)
                return
            action = None
            if args.action:
                input('Press Enter when the physical action starts. ')
                stream.reset_input_buffer()
                action = (args.initial_state, args.action)
            while True:
                result = collect_window(read, area=args.area, window_seconds=args.window_seconds,
                                        motion_threshold=args.motion_threshold, action=action, profile=args.profile)
                write_observation(args.output, result)
                if args.once:
                    break
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, EOFError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
