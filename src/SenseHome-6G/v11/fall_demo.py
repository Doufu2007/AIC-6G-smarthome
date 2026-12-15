"""Single-person fall candidate demo. No raw images leave the computer."""
import argparse
import json
import os
from pathlib import Path
import time
import uuid
from http.client import HTTPConnection


class FallCandidate:
    def __init__(self):
        self.upright = self.horizontal = None
        self.last = None
        self.history = []

    def observe(self, seconds, dx, dy, hip_height):
        if self.last is not None and (seconds < self.last or seconds - self.last > .6):
            self.upright = self.horizontal = None
            self.history.clear()
        self.last = seconds
        shoulder_y = hip_height - dy
        if abs(dy) > 1.4 * abs(dx) and dy > .08:
            self.history = [r for r in self.history if seconds - r[0] <= 1.2]
            self.history.append((seconds, shoulder_y))
            self.upright = (seconds, min(r[1] for r in self.history))
            self.horizontal = None
        elif (self.upright and seconds - self.upright[0] <= 3
              and abs(dx) > 1.35 * abs(dy) and abs(dx) > .06
              and shoulder_y - self.upright[1] > .15):
            if self.horizontal is None:
                self.horizontal = seconds
            if seconds - self.horizontal >= .65:
                self.upright = self.horizontal = None
                self.history.clear()
                return True
        else:
            self.horizontal = None
        return False


def replay():
    conn = HTTPConnection('127.0.0.1', 8765, timeout=4)
    try:
        body = json.dumps(dict(event_id=uuid.uuid4().hex, area_id='模拟家庭', scenario='fall'))
        conn.request('POST', '/api/v1/care/events', body, {
            'Authorization': 'Bearer ' + os.environ['SENSEHOME_OPERATOR_KEY'],
            'X-SenseHome-Session': uuid.uuid4().hex, 'Content-Type': 'application/json'})
        res = conn.getresponse()
        if res.status != 200 or json.load(res).get('type') != 'fall':
            raise RuntimeError('Local inbox did not confirm receipt')
        if os.name == 'nt':
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    finally:
        conn.close()


def main():
    import cv2
    import mediapipe as mp
    p = argparse.ArgumentParser()
    p.add_argument('--model', required=True, type=Path)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument('--video', type=Path)
    source.add_argument('--camera', type=int)
    p.add_argument('--seconds', type=int, default=60)
    p.add_argument('--replay', action='store_true')
    args = p.parse_args()
    if args.video and not args.video.is_file():
        p.error('local video file required')
    if not 1 <= args.seconds <= 300:
        p.error('duration must be between 1 and 300 seconds')
    vision = mp.tasks.vision
    opts = vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=args.model.read_bytes()),
        running_mode=vision.RunningMode.VIDEO, num_poses=1)
    cap = cv2.VideoCapture(str(args.video) if args.video else args.camera)
    state = FallCandidate()
    frames = visible = 0
    events = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25
        with vision.PoseLandmarker.create_from_options(opts) as detector:
            start = time.monotonic()
            previous = -1
            while cap.isOpened():
                ok, frame = cap.read()
                if not ok:
                    break
                sec = frames / fps if args.video else time.monotonic() - start
                if sec >= args.seconds:
                    break
                frames += 1
                stamp = max(previous + 1, round(sec * 1000))
                previous = stamp
                image = mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                poses = detector.detect_for_video(image, stamp).pose_landmarks
                if not poses or min(poses[0][i].visibility for i in (11, 12, 23, 24)) < .45:
                    state.horizontal = None
                    continue
                visible += 1
                a, b, c, d = (poses[0][i] for i in (11, 12, 23, 24))
                dx = (c.x+d.x-a.x-b.x) * frame.shape[1] / (2 * frame.shape[0])
                if state.observe(sec, dx, (c.y+d.y-a.y-b.y)/2, (c.y+d.y)/2):
                    events.append(round(sec, 2))
                    if args.replay:
                        replay()
        if not frames:
            raise RuntimeError('No decodable frames')
        print(json.dumps(dict(frames=frames, visible=visible, candidates=events)))
    finally:
        cap.release()


if __name__ == '__main__':
    main()
