"""Static sample of daily activities. Fetch only pose CSV ranges, never video."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

from evaluate_care import legacy_candidate
from fall_demo import FallCandidate

SOURCE = 'https://zenodo.org/records/15642257/files/Dataset.zip?download=1'
SIZE = 14771068307
TAIL = SIZE - 3100000
INDEX_SHA = 'd383f75dfbe15118b04b411e21204e3cae7d363ee1d696780db6343d1369eec9'


class PartialZip:
    """Seek within the two cached byte ranges using the original ZIP offsets."""
    def __init__(self, tail):
        self.position = 0
        self.tail = tail
        self.start = 0
        self.block = b''

    def seek(self, offset, whence=0):
        self.position = (0, self.position, SIZE)[whence] + offset
        return self.position

    def tell(self):
        return self.position

    def seekable(self):
        return True

    def read(self, n=-1):
        offset, data = (TAIL, self.tail) if self.position >= TAIL else (self.start, self.block)
        index = self.position - offset
        if not 0 <= index <= len(data):
            raise OSError('read outside the cached sample')
        result = data[index:] if n < 0 else data[index:index+n]
        self.position += len(result)
        return result


def fetch(path, start, stop, download):
    if not path.exists() and download:
        import requests
        with requests.get(SOURCE, headers={'Range': f'bytes={start}-{stop-1}'}, stream=True, timeout=40) as res:
            if (res.status_code != 206 or
                    res.headers.get('Content-Range') != f'bytes {start}-{stop-1}/{SIZE}'):
                raise ValueError('expected exact partial content, refusing full download')
            data = res.content
            if len(data) != stop - start:
                raise ValueError('partial data')
            path.write_bytes(data)
    return path.read_bytes()


def load_clips(root, download, breakfast=False):
    folder = 'PrepararDesayuno' if breakfast else 'LavadoRopa'
    if download:
        root.mkdir(exist_ok=True, parents=True)
    metadata = fetch(root / 'adl.central', TAIL, SIZE, download)
    if hashlib.sha256(metadata).hexdigest() != INDEX_SHA:
        raise ValueError('unexpected archive index')
    buffer = PartialZip(metadata)
    with ZipFile(buffer) as index:
        subjects = sorted({x.filename.split('/')[2] for x in index.infolist()
                           if f'/{folder}/' in x.filename and '/CSV/' in x.filename})
        for subject in subjects:
            rows = [x for x in index.infolist() if x.filename.startswith(
                f'Dataset/{folder}/{subject}/CSV/') and x.filename.endswith('_pose.csv')][:8 if breakfast else 12]
            if not rows:
                continue
            start = rows[0].header_offset
            stop = rows[-1].header_offset + rows[-1].compress_size + 256
            if not 0 < start < stop < SIZE or stop-start > 2_000_000:
                raise ValueError('unexpected archive structure')
            buffer.start = start
            prefix = 'breakfast-' if breakfast else ''
            buffer.block = fetch(root / f'{prefix}{subject}.part', start, stop, download)
            # ZipFile validates each CSV CRC as it reads. No extraction to disk.
            for item in rows:
                yield item.filename.split('/')[-1], index.read(item)


def assess(root, download=False, breakfast=False):
    samples = []
    for name, data in load_clips(root, download, breakfast):
        seq = []
        for row in csv.DictReader(io.StringIO(data.decode('utf8'))):
            frame = int(row['frame'])
            points = (11, 12, 23, 24)
            if any(not row[f'vis_{j}'] or not float(row[f'vis_{j}']) >= .45 for j in points):
                seq.append((frame, None))
                continue
            x, y = ([float(row[f'{axis}_{j}']) for j in points] for axis in ('x', 'y'))
            dx = (x[2] + x[3] - x[0] - x[1]) / 2
            hip = (y[2] + y[3]) / 2
            ankles = (27, 28)
            ankle_y = (sum(float(row[f'y_{j}']) for j in ankles) / 2
                       if all(float(row[f'vis_{j}']) >= .65 and 0 <= float(row[f'y_{j}']) <= 1
                              for j in ankles) else None)
            seq.append((frame, (dx * 16/9, hip - (y[0]+y[1])/2, hip, ankle_y)))
        samples.append((name, seq))
    result = []
    for fps in (25, 30):
        old = []
        new = []
        torso_only = []
        short = 0
        for name, seq in samples:
            detector = FallCandidate()
            torso = FallCandidate()
            if sum(1 for _, p in seq if p is not None) < fps:
                short += 1
            baseline = []
            for frame, p in seq:
                if p is None:
                    detector.horizontal = None
                    torso.horizontal = None
                    baseline.append((frame/fps, 0., 0., 0.))
                    continue
                baseline.append((frame/fps, *p[:3]))
                if torso.observe(frame/fps, *p[:3]) and name not in torso_only:
                    torso_only.append(name)
                if detector.observe(frame/fps, *p) and name not in new:
                    new.append(name)
            if legacy_candidate(baseline):
                old.append(name)
        result.append(dict(assumed_fps=fps, assumed_aspect='16:9', total=len(samples),
                           fewer_than_one_second_visible=short,
                           legacy_candidates=old, torso_candidates=torso_only, new_candidates=new))
    sample = 'First 8 breakfast' if breakfast else 'First 12 laundry'
    return dict(source='https://zenodo.org/records/15642257', sample=sample+' pose CSVs per subject in archive order.',
                subjects=len({int(x[0].split('_')[0].removeprefix('Sujeto')) for x in samples}),
                scope='Daily movement negative controls, not a population false alarm rate. Views and subjects repeat.',
                results=result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--breakfast', action='store_true')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    report = json.dumps(assess(args.cache, args.download, args.breakfast), indent=2)
    if args.out:
        args.out.write_text(report + '\n', encoding='utf8')
    else:
        print(report)
