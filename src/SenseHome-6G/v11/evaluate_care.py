"""Offline fall/voice regression. Only local, explicitly selected files; no camera, microphone or notifications."""
import argparse
import csv
from hashlib import sha256, md5
from io import TextIOWrapper
import json
from pathlib import Path
import re
import subprocess
import tempfile
import wave
from zipfile import ZipFile

from fall_demo import FallCandidate, detect

HERE = Path(__file__).resolve().parent
RECORD = 'https://zenodo.org/records/12773013'
CHECKSUMS = ('6c34ff6e898b42ecead633836206a5b0', '4db506e5a541ad2de84bf5009d440f13',
             '5f3d6b4a675491904afb002b7e75502b', '76a641d4bb79488a0563dde1041f95c8',
             '2676346b213d6e0f4da6fda09f0b2b92')


def legacy_candidate(rows):
    """First candidate only, from e8d3c01. Dataset frames replayed at a constant cadence."""
    history = []
    horizontal = upright = None
    for t, dx, dy, hip in rows:
        if abs(dy) > 1.4 * abs(dx) and dy > .08:
            history = [r for r in history if t - r[0] <= 1.2]
            history.append((t, hip - dy))
            upright = (t, min(r[1] for r in history))
            horizontal = None
        elif (upright and t - upright[0] <= 3 and abs(dx) > max(.06, 1.35 * abs(dy))
              and hip - dy - upright[1] > .15):
            if horizontal is None:
                horizontal = t
            if t - horizontal >= .65:
                return True
        else:
            horizontal = None
    return False


def track(rows, fps, aspect):
    for n, row in enumerate(rows):
        def mid(a, b, axis):
            return (float(row[f'Joint{a}_{axis}']) + float(row[f'Joint{b}_{axis}'])) / 2
        hip = mid(24, 25, 'Y')
        yield n / fps, (mid(24, 25, 'X') - mid(12, 13, 'X')) * aspect, hip - mid(12, 13, 'Y'), hip


def skeletons(root, download=False):
    archives = []
    clips = []
    for subject, checksum in enumerate(CHECKSUMS, 1):
        path = root / f'SUBJECT{subject}.zip'
        if download and not path.exists():
            import requests
            response = requests.get(f'{RECORD}/files/{path.name}?download=1', timeout=45)
            response.raise_for_status()
            if md5(response.content).hexdigest() != checksum:
                raise ValueError('unexpected archive')
            root.mkdir(exist_ok=True, parents=True)
            path.write_bytes(response.content)
        if md5(path.read_bytes()).hexdigest() != checksum:
            raise ValueError('Zenodo archive checksum mismatch')
        archives.append(sha256(path.read_bytes()).hexdigest())
        with ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                with TextIOWrapper(archive.open(name), encoding='utf-8-sig') as fp:
                    rows = list(csv.DictReader(fp))
                match = re.search(r'S(\d+)A(\d+)T(\d+)', name.replace('_', ''))
                if not match or int(match.group(1)) != subject:
                    raise ValueError('unexpected subject')
                clips.append((subject, match.group(), name, rows))
    results = []
    for fps, aspect in ((10, 4/3), (15, 4/3), (10, 16/9)):
        for dev in (True, False):
            entries = []
            for subject, event, name, rows in clips:
                if (subject == 1) != dev:
                    continue
                state = FallCandidate()
                data = list(track(rows, fps, aspect))
                entries.append(dict(event=event, sample=name, old=legacy_candidate(data),
                                    new=any(state.observe(*row) for row in data)))
            results.append(dict(split='dev_subject_1' if dev else 'subjects_2_5',
                assumed_fps=fps, assumed_aspect=round(aspect, 5), sequences=len(entries),
                distinct_trials=len({x['event'] for x in entries}),
                old_candidates=sum(x['old'] for x in entries), new_candidates=sum(x['new'] for x in entries),
                gained=sum(x['new'] and not x['old'] for x in entries),
                lost=sum(x['old'] and not x['new'] for x in entries),
                missed=[x['sample'] for x in entries if not x['new']]))
    return dict(record=RECORD, sha256=archives,
                scope='Candidate coverage per camera file, not impact accuracy. Positive scenarios only. '
                      'No timestamps, aspect ratios or visibility. Camera views may share a trial.',
                results=results)


def media(root):
    import cv2
    import numpy as np
    videos = [root / 'sampleRepo' / 'video' / name for name in ('fall.mp4', 'dusme_1.mp4')]
    result = {}
    previews = []
    for path in videos:
        result[path.name] = dict(sha256=sha256(path.read_bytes()).hexdigest(),
                                 **detect(root / 'lite.task', video=path))
        cap = cv2.VideoCapture(str(path))
        frames = []
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                frames.append(cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36),
                                         interpolation=cv2.INTER_AREA))
        finally:
            cap.release()
        previews.append(np.array(frames, float))
    a, b = previews
    distance = [np.abs(a[i:i+len(b)] - b).mean() for i in range(len(a)-len(b)+1)]
    result['overlap'] = dict(best_offset=int(np.argmin(distance)), aligned_mae=round(float(min(distance)), 4),
                             unaligned_mae=round(float(distance[0]), 4), independent_clips_assumed=1)
    return result


def speech(root, temp):
    import numpy as np
    from voice_filter import filter_wave
    rng = np.random.default_rng(1215)
    manifest = []
    for label in ('help', 'normal'):
        with wave.open(str(root / (label + '.wav'))) as audio:
            settings = audio.getparams()
            x = np.frombuffer(audio.readframes(audio.getnframes()), dtype='<i2').astype(float)
        if (settings.nchannels, settings.sampwidth, settings.framerate) != (1, 2, 16000):
            raise ValueError('expected 16 kHz mono PCM16')
        for snr in (None, 20, 10, 5, 0):
            samples = x
            if snr is not None:
                noise = rng.standard_normal(x.size)
                samples = x + noise * np.sqrt((x*x).mean() / (noise*noise).mean()) * 10**(-snr / 20)
            with wave.open(str(temp / f'{len(manifest):03}.wav'), 'wb') as out:
                out.setparams(settings)
                out.writeframes(np.rint(samples).clip(-32768, 32767).astype('<i2').tobytes())
            manifest.append(dict(expected=label == 'help', snr_db=snr))
    for idx in range(24):
        (temp / f'{len(manifest):03}.wav').write_bytes((root / f'n{idx}.wav').read_bytes())
        manifest.append(dict(expected=False, narration_index=idx))
    for idx, row in enumerate(manifest.copy()):
        filter_wave(temp / f'{idx:03}.wav', temp / f'{len(manifest):03}.wav')
        manifest.append(dict(row, filtered=True))
    # A single recognizer instance, never invoking -Replay or microphone mode.
    command = '''$files=Get-ChildItem -LiteralPath $env:CARE_INPUTS -Filter '*.wav' | Sort-Object Name
    ./voice_help.ps1 -Wave $files.FullName'''
    import os
    run = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command', command],
                         env={**os.environ, 'CARE_INPUTS': str(temp)}, cwd=HERE,
                         text=True, capture_output=True, check=True, timeout=180)
    for trial, line in zip(manifest, run.stdout.splitlines(), strict=True):
        result = json.loads(line)
        trial.update(predicted=result['help'], confidence=result['confidence'])
    def stats(rows):
        return dict(false_positives=sum(not x['expected'] and x['predicted'] for x in rows),
                    false_negatives=sum(x['expected'] and not x['predicted'] for x in rows))
    return dict(scope='Windows zh-CN TTS clips. Matched noise variants are not independent voices.',
                seed=1215, raw=stats(manifest[:len(manifest)//2]),
                filtered=stats(manifest[len(manifest)//2:]), trials=manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upfall', type=Path)
    parser.add_argument('--download-upfall', action='store_true')
    parser.add_argument('--video-root', type=Path)
    parser.add_argument('--speech-root', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if not (args.upfall or args.video_root or args.speech_root):
        parser.error('select at least one dataset')
    report = {}
    if args.upfall:
        report['upfall'] = skeletons(args.upfall, args.download_upfall)
    if args.video_root:
        report['video'] = media(args.video_root)
    if args.speech_root:
        with tempfile.TemporaryDirectory() as directory:
            report['speech'] = speech(args.speech_root, Path(directory))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    else:
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
