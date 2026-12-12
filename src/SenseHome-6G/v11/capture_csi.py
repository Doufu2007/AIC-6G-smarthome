"""Capture ESP-CSI UART frames with per-frame timestamps and trial labels."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import sys
from threading import Thread
import time

from sensing import POSITION_WINDOW_GRACE_SECONDS, curtain_position_state


_TRIAL_ID = re.compile(r'[A-Za-z0-9_-]{1,80}\Z')
_OBSERVED_STATES = {'open', 'closed', 'partial'}
_TRIAL_STATES = _OBSERVED_STATES | {'unknown'}
_ACTIONS = {'open', 'close', 'hold', 'stop'}
_VISIBILITY = {'visible', 'occluded', 'partial', 'unknown'}
_MAX_LINE_BYTES = 65536
_TRIAL_FIELDS = {'trial_id', 'room', 'board', 'channel', 'distance_cm', 'placement_notes',
                 'initial_state', 'action', 'ground_truth_state', 'visibility'}


def capture_serial(port, output, *, trial, duration_seconds, baudrate=115200,
                   action_prompt_seconds=5, serial_factory=None, clock=time.monotonic,
                   wall_clock=None, marker_source=None, prompt_callback=print,
                   schedule=None, firmware=None, position_sensor=None):
    if (type(duration_seconds) not in (int, float) or not math.isfinite(duration_seconds)
            or not 0 < duration_seconds <= 600):
        raise ValueError('capture duration must be between 0 and 600 seconds')
    if (type(action_prompt_seconds) not in (int, float) or not math.isfinite(action_prompt_seconds)
            or not 0 <= action_prompt_seconds < duration_seconds):
        raise ValueError('action prompt must be before the end of capture')
    if type(baudrate) is not int or not 9600 <= baudrate <= 921600:
        raise ValueError('unsupported UART baud rate')
    if firmware is not None and (not isinstance(firmware, str) or not firmware.strip() or len(firmware) > 160):
        raise ValueError('invalid firmware identifier')
    if position_sensor is not None and (not isinstance(position_sensor, str)
                                        or not re.fullmatch(r'sensor\.[a-z0-9_]+', position_sensor)):
        raise ValueError('invalid independent position sensor')
    if (not isinstance(port, str) or not port.strip() or not isinstance(trial, dict)
            or set(trial) != _TRIAL_FIELDS
            or not isinstance(trial.get('trial_id'), str) or not _TRIAL_ID.fullmatch(trial['trial_id'])
            or any(not isinstance(trial.get(field), str) or not trial[field].strip() or len(trial[field]) > 160
                   for field in ('room', 'board', 'placement_notes'))
            or type(trial.get('channel')) is not int or not 1 <= trial['channel'] <= 196
            or type(trial.get('distance_cm')) not in (int, float)
            or not math.isfinite(trial['distance_cm']) or not 0 < trial['distance_cm'] <= 100000
            or trial.get('initial_state') not in _TRIAL_STATES
            or trial.get('action') not in _ACTIONS
            or trial.get('ground_truth_state') not in _TRIAL_STATES
            or trial.get('visibility') not in _VISIBILITY):
        raise ValueError('invalid trial metadata')
    output = Path(output)
    if output.suffix.lower() != '.csv':
        raise ValueError('raw CSI output must use a .csv extension')
    timestamps_path = output.with_name(output.stem + '.timestamps.csv')
    metadata_path = output.with_name(output.stem + '.metadata.json')
    if any(path.exists() for path in (output, timestamps_path, metadata_path)):
        raise FileExistsError('capture output already exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    if wall_clock is None:
        wall_clock = lambda: datetime.now(timezone.utc)
    source = 'esp_csi_serial' if serial_factory is None else 'fixture'
    if serial_factory is None:
        try:
            from serial import Serial
        except ImportError as exc:
            raise RuntimeError('Install pyserial to capture from a COM port') from exc
        serial_factory = Serial

    opened_at = wall_clock().astimezone(timezone.utc)
    metadata = {
        'capture_status': 'capturing',
        'label_status': 'waiting_for_action_markers',
        'trial': dict(trial, ground_truth_state='unknown'),
        'serial_port': port.strip(),
        'baudrate': baudrate,
        'started_at_utc': opened_at.isoformat(),
        'action_prompt_seconds': action_prompt_seconds,
        'action_prompted_at_utc': None,
        'action_prompt_elapsed_seconds': None,
        'events': [],
        'frame_count': 0,
        'raw_csv': output.name,
        'timestamps_csv': timestamps_path.name,
        'source': source,
        'ground_truth_source': 'operator_recorded_position' if source == 'esp_csi_serial' else 'fixture',
    }
    if schedule is not None:
        metadata['schedule'] = schedule
    if firmware is not None:
        metadata['firmware'] = firmware
    if position_sensor is not None:
        metadata['position_sensor'] = position_sensor
        if source == 'esp_csi_serial':
            metadata['ground_truth_source'] = 'home_assistant_position_sensor'
    with metadata_path.open('x', encoding='utf-8') as manifest:
        json.dump(metadata, manifest, ensure_ascii=False, indent=2)
        manifest.write('\n')
    frame_count = 0
    action_at = None
    prompted_at = None
    started = None

    def save_manifest(status, error_type=None):
        metadata['capture_status'] = status
        metadata['frame_count'] = frame_count
        if started is not None:
            metadata['duration_seconds'] = round(clock() - started, 6)
        if error_type is not None:
            metadata['error_type'] = error_type
        if metadata['trial']['ground_truth_state'] in _OBSERVED_STATES:
            metadata['label_status'] = 'complete'
        else:
            metadata['label_status'] = 'incomplete'
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n',
                                encoding='utf-8')

    def collect_markers():
        nonlocal action_at
        if marker_source is None or prompted_at is None:
            return
        while True:
            try:
                marker = marker_source.get_nowait()
            except Empty:
                return
            if not isinstance(marker, dict) or marker.get('kind') not in (
                    'action_started', 'ground_truth_observed'):
                raise ValueError('invalid operator marker')
            monotonic_at, wall_at = marker.get('monotonic'), marker.get('captured_at_utc')
            if (type(monotonic_at) not in (int, float) or not math.isfinite(monotonic_at)
                    or not isinstance(wall_at, str) or not wall_at):
                raise ValueError('operator marker requires monotonic and UTC timestamps')
            if not prompted_at <= monotonic_at <= started + duration_seconds:
                continue
            kind = marker['kind']
            event = {
                'kind': kind,
                'captured_at_utc': wall_at,
                'elapsed_seconds': round(monotonic_at - started, 6),
            }
            if kind == 'action_started':
                if action_at is not None:
                    raise ValueError('unexpected action-start marker')
                action_at = monotonic_at
            else:
                if (action_at is None or monotonic_at <= action_at
                        or metadata['trial']['ground_truth_state'] != 'unknown'):
                    raise ValueError('unexpected ground-truth marker')
                observed = marker.get('state')
                if observed not in _OBSERVED_STATES:
                    raise ValueError('ground truth requires open, closed, or partial')
                if position_sensor is not None:
                    position_pct = marker.get('position_pct')
                    if curtain_position_state(position_pct) != observed:
                        raise ValueError('independent position reading differs from the label')
                    event['position_pct'] = position_pct
                event['state'] = observed
                metadata['trial']['ground_truth_state'] = observed
            metadata['events'].append(event)

    try:
        serial_stream = serial_factory(port.strip(), baudrate, timeout=min(0.05, duration_seconds))
        started = clock()
        with serial_stream, output.open('x', encoding='utf-8', newline='') as raw_file, \
                timestamps_path.open('x', encoding='utf-8', newline='') as timing_file:
            timing = csv.writer(timing_file)
            timing.writerow(('frame_index', 'sequence', 'captured_at_utc', 'elapsed_seconds', 'phase'))
            tail = b''
            discard_first = False
            while True:
                now = clock()
                elapsed = now - started
                remaining = duration_seconds - elapsed
                if remaining <= 0:
                    break
                if prompted_at is None and elapsed >= action_prompt_seconds:
                    prompted_at = now
                    marker_time = wall_clock().astimezone(timezone.utc).isoformat()
                    metadata['action_prompted_at_utc'] = marker_time
                    metadata['action_prompt_elapsed_seconds'] = round(elapsed, 6)
                    metadata['events'].append(dict(kind='action_prompted', captured_at_utc=marker_time,
                                                   elapsed_seconds=round(elapsed, 6)))
                    prompt_callback()
                serial_stream.timeout = min(0.05, remaining)
                raw = serial_stream.read(max(1, min(serial_stream.in_waiting, 4096)))
                if not raw:
                    collect_markers()
                    continue
                received_at = clock()
                captured_at = wall_clock().astimezone(timezone.utc).isoformat()
                collect_markers()
                lines = (tail + raw).split(b'\n')
                tail = lines.pop()
                if discard_first and lines:
                    lines.pop(0)
                    discard_first = False
                if len(tail) > _MAX_LINE_BYTES:
                    tail = b''
                    discard_first = True
                frame_elapsed = round(received_at - started, 6)
                if received_at > started + duration_seconds:
                    break
                phase = 'action' if action_at is not None and received_at >= action_at else 'baseline'
                for raw_line in lines:
                    if len(raw_line) > _MAX_LINE_BYTES:
                        continue
                    line = raw_line.decode('utf-8-sig', errors='replace').strip()
                    if not line.startswith('CSI_DATA,'):
                        continue
                    fields = next(csv.reader([line]))
                    sequence = fields[1] if len(fields) > 1 else ''
                    frame_count += 1
                    raw_file.write(line + '\n')
                    timing.writerow((frame_count, sequence, captured_at, frame_elapsed, phase))
                if lines:
                    raw_file.flush()
                    timing_file.flush()
            collect_markers()
        save_manifest('complete' if frame_count else 'no_data')
    except BaseException as exc:
        save_manifest('interrupted', type(exc).__name__)
        raise
    return metadata


def read_position_marker(verifier, area, action_at, action_utc, window_seconds):
    window_end_monotonic = action_at + window_seconds
    window_end_utc = action_utc + timedelta(seconds=window_seconds)
    time.sleep(max(0, window_end_monotonic - time.monotonic()))
    deadline = window_end_monotonic + POSITION_WINDOW_GRACE_SECONDS
    observation = {'source': 'live', 'area_id': area, 'observed_at': window_end_utc.isoformat()}
    while time.monotonic() < deadline:
        result = verifier.verify(observation, deadline=deadline)
        if result and 'position_pct' in result:
            at = datetime.fromisoformat(result['reference_observed_at'])
            return dict(kind='ground_truth_observed', state=result['reference_state'],
                        position_pct=result['position_pct'], captured_at_utc=at.isoformat(),
                        monotonic=window_end_monotonic + (at - window_end_utc).total_seconds())
        time.sleep(0.05)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, help='UART port such as COM7')
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument('--output', type=Path)
    output.add_argument('--capture-root', type=Path, help='Store captures under the scheduled batch directory')
    parser.add_argument('--schedule', type=Path, help='Frozen output of sensing_experiment.py schedule')
    parser.add_argument('--trial-id', required=True)
    parser.add_argument('--retry', action='store_true', help='Keep previous incomplete attempts and write the next one')
    parser.add_argument('--window-seconds', type=float, default=2.0,
                        help='Frozen action window used to read position and check prior attempts')
    parser.add_argument('--ha-url', help='Home Assistant URL for independent position readings')
    parser.add_argument('--position-sensor', help='Separate HA sensor with position in percent')
    parser.add_argument('--room')
    parser.add_argument('--board', required=True, help='ESP32 board and chip revision')
    parser.add_argument('--firmware', help='Sender and receiver firmware revisions')
    parser.add_argument('--channel', type=int, required=True)
    parser.add_argument('--distance-cm', type=float, required=True)
    parser.add_argument('--placement-notes', required=True)
    parser.add_argument('--initial-state', choices=sorted(_TRIAL_STATES))
    parser.add_argument('--action', choices=sorted(_ACTIONS))
    parser.add_argument('--visibility', choices=sorted(_VISIBILITY))
    parser.add_argument('--duration-seconds', type=float, default=30)
    parser.add_argument('--action-prompt-seconds', type=float, default=5,
                        help='Baseline duration before requesting the action marker')
    parser.add_argument('--baudrate', type=int, default=115200)
    args = parser.parse_args()
    manual = (args.room, args.initial_state, args.action, args.visibility)
    schedule = None
    if args.schedule is not None:
        from sensing_experiment import load_capture_schedule, select_trial_capture, trial_attempts

        if args.capture_root is None or any(value is not None for value in manual):
            parser.error('--schedule requires --capture-root and reads room, initial state, action and visibility from the plan')
        try:
            plan, digest = load_capture_schedule(args.schedule)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        selected = next((trial for trial in plan['trials'] if trial['trial_id'] == args.trial_id), None)
        if selected is None:
            parser.error('Trial ID is not in the frozen schedule')
        args.output = args.capture_root / selected['batch'] / (args.trial_id + '.csv')
        if args.retry:
            try:
                attempts = trial_attempts(args.capture_root.resolve(), selected)
                ready, _ = select_trial_capture(attempts, selected, digest, source='esp_csi_serial',
                                                window_seconds=args.window_seconds)
            except ValueError as exc:
                parser.error(str(exc))
            if not attempts:
                parser.error('No earlier capture exists. Omit --retry for the first capture.')
            if ready is not None:
                parser.error('This trial already has a complete eligible capture.')
            suffix = attempts[-1].name.removesuffix('.metadata.json').removeprefix(args.trial_id)
            next_number = int(suffix.removeprefix('.attempt-')) + 1 if suffix else 2
            if next_number > 999:
                parser.error('This trial has reached the maximum number of attempts.')
            args.output = args.output.with_name(f'{args.trial_id}.attempt-{next_number:03d}.csv')
        args.room, args.initial_state, args.action, args.visibility = (
            selected[key] for key in ('area_id', 'initial_state', 'action', 'visibility'))
        schedule = {'sha256': digest, 'condition': selected['condition']}
        position = '中途停止窗帘' if selected['stop_early'] else '按计划完整执行'
        print(f"试次 {args.trial_id}，初态 {args.initial_state}，动作 {args.action}，可见性 {args.visibility}。{position}。")
    elif args.retry or args.output is None or any(value is None for value in manual):
        parser.error('Without --schedule, set --output, --room, --initial-state, --action and --visibility')
    if not 0.000001 <= args.window_seconds <= 600:
        parser.error('--window-seconds must be between one microsecond and 600 seconds')
    verifier = None
    if args.ha_url or args.position_sensor:
        from platform_execution import HAClient
        from sensing_runtime import PositionVerifier

        token = os.environ.get('SENSEHOME_HA_TOKEN')
        if not args.ha_url or not args.position_sensor or not token:
            parser.error('Independent positions require --ha-url, --position-sensor and SENSEHOME_HA_TOKEN')
        if args.action_prompt_seconds + args.window_seconds + POSITION_WINDOW_GRACE_SECONDS >= args.duration_seconds:
            parser.error('Capture duration must leave time for the full action window and position reading')
        try:
            client = HAClient(args.ha_url, token)
            verifier = PositionVerifier({args.room: args.position_sensor}, client.get_state_with_timeout)
        except ValueError as exc:
            parser.error(str(exc))
    markers = SimpleQueue()

    def collect_operator_markers():
        try:
            input('执行指定动作时按回车，记录动作标记：')
            action_at, action_utc = time.monotonic(), datetime.now(timezone.utc)
            markers.put(dict(kind='action_started', monotonic=action_at, captured_at_utc=action_utc.isoformat()))
            if verifier is not None:
                marker = read_position_marker(verifier, args.room, action_at, action_utc, args.window_seconds)
                if marker is None:
                    print('该动作窗口未收到独立位置读数，试次会保留为标签不完整。', flush=True)
                else:
                    markers.put(marker)
                return
            while True:
                state = input('独立核验窗帘位置后输入 open / closed / partial，再按回车：').strip().lower()
                if state in _OBSERVED_STATES:
                    markers.put(dict(kind='ground_truth_observed', state=state,
                                     monotonic=time.monotonic(),
                                     captured_at_utc=datetime.now(timezone.utc).isoformat()))
                    return
                print('请输入 open、closed 或 partial。', flush=True)
        except EOFError:
            return

    def prompt():
        if sys.stdin.isatty():
            Thread(target=collect_operator_markers, daemon=True).start()
        else:
            print('非交互终端，当前试验只采集 CSI 帧。', flush=True)

    try:
        result = capture_serial(
            args.port, args.output,
            trial={
                'trial_id': args.trial_id,
                'room': args.room,
                'board': args.board,
                'channel': args.channel,
                'distance_cm': args.distance_cm,
                'placement_notes': args.placement_notes,
                'initial_state': args.initial_state,
                'action': args.action,
                'ground_truth_state': 'unknown',
                'visibility': args.visibility,
            },
            duration_seconds=args.duration_seconds,
            baudrate=args.baudrate,
            action_prompt_seconds=args.action_prompt_seconds,
            marker_source=markers,
            prompt_callback=prompt,
            schedule=schedule,
            firmware=args.firmware,
            position_sensor=args.position_sensor,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f'采集失败：{exc}\n')
    except KeyboardInterrupt:
        parser.exit(130, '采集已中断。\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get('capture_status') == 'no_data':
        parser.exit(1, '未收到 CSI_DATA 帧，请核对端口、波特率和接收端固件。\n')
    if (args.schedule or verifier is not None) and result.get('label_status') == 'incomplete':
        parser.exit(1, '本次采集缺少有效位置标签，可以补采该试次。\n')


if __name__ == '__main__':
    main()
