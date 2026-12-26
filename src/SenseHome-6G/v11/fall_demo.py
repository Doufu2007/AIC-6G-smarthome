"""Single-person fall candidate demo. No raw images leave the computer."""
import argparse
import json
import math
import os
from pathlib import Path
import time
import uuid
from http.client import HTTPConnection


class FallCandidate:
    def __init__(self):
        self.cooldown = -1.
        self.upright = self.horizontal = None
        self.last = None
        self.history = []

    def observe(self, seconds, dx, dy, hip_height, ankle_y=None):
        if not all(map(math.isfinite, (seconds, dx, dy, hip_height))):
            self.upright = self.horizontal = None
            self.history.clear()
            return False
        if self.last is not None:
            if seconds < self.last:
                self.cooldown = -1.
            if seconds < self.last or seconds - self.last > .6:
                self.upright = self.horizontal = None
                self.history.clear()
        self.last = seconds
        if seconds < self.cooldown:
            return False
        shoulder_y = hip_height - dy
        if abs(dy) > 1.4 * abs(dx) and dy > .08:
            self.history = [r for r in self.history if seconds - r[0] <= 1.2]
            self.history.append((seconds, shoulder_y, hip_height, dy))
            self.upright = min(self.history, key=lambda r: r[1])
            self.horizontal = None
            return False
        if not self.upright or seconds - self.upright[0] > 3:
            self.horizontal = None
            return False
        # Scale displacement to the recent torso size. A bend at the waist
        # alone is insufficient. A fall towards the lens can have tiny dx.
        _, shoulder, hips, torso = self.upright
        dropped = shoulder_y - shoulder > max(.10, .72 * torso)
        descended = hip_height - hips > .20 * torso
        sideways = abs(dx) > max(1.2 * abs(dy), .35 * torso)
        foreshortened = dy < .30 * torso and hip_height - hips > .55 * torso
        legs_extended = ankle_y is not None and ankle_y - hip_height > .60 * torso
        if legs_extended or not (dropped and descended and (sideways or foreshortened)):
            self.horizontal = None
            return False
        if self.horizontal is None:
            self.horizontal = seconds
        if seconds - self.horizontal >= .65:
            self.upright = self.horizontal = None
            self.history.clear()
            self.cooldown = seconds + 3
            return True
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


def detect(model, *, video=None, camera=None, seconds=60, on_candidate=None):
    import cv2
    import mediapipe as mp
    if (video is None) == (camera is None) or (video is not None and not video.is_file()):
        raise ValueError('one local video file or an explicit camera index required')
    if not 1 <= seconds <= 300:
        raise ValueError('duration must be between 1 and 300 seconds')
    vision = mp.tasks.vision
    opts = vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=model.read_bytes()),
        running_mode=vision.RunningMode.VIDEO, num_poses=1)
    cap = cv2.VideoCapture(str(video) if video else camera)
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
                sec = frames / fps if video else time.monotonic() - start
                if sec >= seconds:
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
                ankles = poses[0][27:29]
                ankle_y = (sum(p.y for p in ankles) / 2
                           if all(p.visibility >= .65 and 0 <= p.y <= 1 for p in ankles) else None)
                if state.observe(sec, dx, (c.y+d.y-a.y-b.y)/2, (c.y+d.y)/2, ankle_y):
                    events.append(round(sec, 2))
                    if on_candidate is not None:
                        on_candidate()
        if not frames:
            raise RuntimeError('No decodable frames')
        return dict(frames=frames, visible=visible, candidates=events)
    finally:
        cap.release()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--model', required=True, type=Path)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument('--video', type=Path)
    source.add_argument('--camera', type=int)
    p.add_argument('--seconds', type=int, default=60)
    p.add_argument('--replay', action='store_true')
    args = p.parse_args()
    print(json.dumps(detect(args.model, video=args.video, camera=args.camera,
                            seconds=args.seconds, on_candidate=replay if args.replay else None)))


if __name__ == '__main__':
    main()
