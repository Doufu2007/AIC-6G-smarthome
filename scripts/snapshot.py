"""Capture and verify the actual local tree without staging, committing or pushing."""
import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import platform
import subprocess
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1]
MANIFEST='SNAPSHOT.json'
PACKAGES=('cryptography','websockets','numpy','mediapipe','opencv-python','opencv-contrib-python',
          'requests','pyserial','paho-mqtt','huaweicloudsdkcore','huaweicloudsdkiotda','gpiozero')


def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT).decode('utf8')


def check():
    manifest=json.loads((ROOT/MANIFEST).read_text('utf8'))
    for name,digest in manifest['files'].items():
        p=ROOT/name
        if not p.resolve().is_relative_to(ROOT) or p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
            raise ValueError('snapshot mismatch: '+name)
    print('Verified',len(manifest['files']),'files')


def build(path):
    if path.resolve().is_relative_to(ROOT):
        raise ValueError('write the archive outside this checkout')
    tracked=set(git('ls-files','-z').split('\0'))
    entries=sorted(tracked-{''})
    packages={}
    for key in PACKAGES:
        try:
            packages[key]=metadata.version(key)
        except metadata.PackageNotFoundError:
            packages[key]=None
    manifest=dict(base_commit=git('rev-parse','HEAD').strip(),source='tracked working tree; excludes untracked files',
                  python=sys.version,system=platform.platform(),packages=packages,files={},untracked=[])
    def put(archive,name,data):
        entry=ZipInfo('SenseHome/'+name)
        entry.external_attr=(0o100755 if name.endswith('.sh') else 0o100644)<<16
        archive.writestr(entry,data,compress_type=ZIP_DEFLATED)
    with ZipFile(path,'x') as z:
        for name in entries:
            p=ROOT/name
            if p.suffix.lower() in ('.docx','.pptx') or not p.exists():
                continue
            if (p.is_symlink() or not p.resolve().is_relative_to(ROOT)
                    or p.suffix.lower() in ('.key','.pem','.db','.sqlite','.log','.env','.mp4','.wav','.gguf')
                    or p.stat().st_size>5_000_000):
                raise ValueError('review unexpected file: '+name)
            data=p.read_bytes()
            manifest['files'][name]=hashlib.sha256(data).hexdigest()
            if name not in tracked:
                manifest['untracked'].append(name)
            put(z,name,data)
        # The three semantic baselines are required to rerun the paired experiment offline.
        for filename in ('catalog_planner.py','household_intents.py','checklist.py'):
            data=subprocess.check_output(['git','show','e8d3c01:src/SenseHome-6G/v11/'+filename],cwd=ROOT)
            name='baseline-e8d3c01/'+filename
            manifest['files'][name]=hashlib.sha256(data).hexdigest()
            put(z,name,data)
        put(z,MANIFEST,json.dumps(manifest,indent=2,ensure_ascii=False).encode())
    with ZipFile(path) as z:
        if z.testzip():
            raise ValueError('ZIP validation failed')
    print(len(manifest['files']),hashlib.sha256(path.read_bytes()).hexdigest())


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    group=cli.add_mutually_exclusive_group(required=True)
    group.add_argument('--verify',action='store_true')
    group.add_argument('--build',type=Path)
    args=cli.parse_args()
    check() if args.verify else build(args.build)
