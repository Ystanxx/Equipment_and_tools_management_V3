"""Run as root via the equipment-backup service with the application's EnvironmentFile."""
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import unquote, urlsplit

ROOT = Path('/opt/equipment-app-backups/daily')
UPLOADS = Path('/data/equipment-app/uploads')
APP = Path('/opt/equipment-app')
KEEP = 14
MARKER = 'equipment-daily-v1'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def uploads():
    return {str(path.relative_to(UPLOADS)): digest(path) for path in UPLOADS.rglob('*')
            if path.is_file() and not path.is_symlink() and '_staging' not in path.parts}


def prune(root, keep):
    backups = []
    for path in root.iterdir():
        if not re.fullmatch(r'\d{8}T\d{6}Z-[a-z0-9_]{8}', path.name):
            continue
        if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid():
            continue
        marker = path / 'COMPLETE'
        if (marker.is_file() and not marker.is_symlink() and marker.read_text() == MARKER
                and {p.name for p in path.iterdir()} == {'COMPLETE', 'manifest.json', 'database.dump', 'files.tar.gz'}):
            backups.append(path)
    for old in sorted(backups, reverse=True)[keep:]:
        shutil.rmtree(old)


def backup():
    if os.geteuid() != 0 or ROOT.resolve() != ROOT or UPLOADS.resolve() != UPLOADS or not UPLOADS.is_dir():
        raise RuntimeError('Verify backup account and paths')
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, exist_ok=True)
    if ROOT.stat().st_uid != 0 or ROOT.stat().st_mode & 0o077:
        raise RuntimeError('Backup target must be private')
    url = urlsplit(os.environ['DATABASE_URL'])
    if (url.scheme not in ('postgresql', 'postgresql+psycopg') or url.hostname not in ('127.0.0.1', 'localhost', '::1')
            or url.query or not url.path.strip('/') or not url.username):
        raise RuntimeError('Expected a local PostgreSQL database')
    env = dict(PATH='/usr/bin:/bin', PGHOST=url.hostname, PGPORT=str(url.port or 5432),
               PGDATABASE=unquote(url.path[1:]), PGUSER=unquote(url.username), PGPASSWORD=unquote(url.password or ''),
               PGOPTIONS='-c default_transaction_read_only=on -c lock_timeout=5000', PGCONNECT_TIMEOUT='8')
    if shutil.disk_usage(ROOT).free < 3 * 1024**3:
        raise RuntimeError('Insufficient free space')
    now = dt.datetime.now(dt.timezone.utc)
    with tempfile.TemporaryDirectory(prefix='.building-', dir=ROOT) as directory:
        work = Path(directory)
        before = uploads()
        dump = work / 'database.dump'
        subprocess.run(['pg_dump', '--no-password', '-Fc', '-f', dump], check=True, env=env, timeout=300)
        subprocess.run(['pg_restore', '-f', '/dev/null', dump], check=True, env=env, timeout=300)
        archive = work / 'files.tar.gz'
        with tarfile.open(archive, 'w:gz', compresslevel=2) as tar:
            for name in sorted(before):
                tar.add(UPLOADS / name, arcname='uploads/' + name, recursive=False)
            tar.add(APP / '.env', arcname='app.env', recursive=False)
        if before != uploads():
            raise RuntimeError('Uploads changed during backup. Retry with a fresh database snapshot')
        with tarfile.open(archive) as tar:
            for member in tar:
                expected = digest(APP / '.env') if member.name == 'app.env' else before[member.name.removeprefix('uploads/')]
                if not member.isfile() or hashlib.file_digest(tar.extractfile(member), 'sha256').hexdigest() != expected:
                    raise RuntimeError('Unexpected link or changed upload in archive')
        manifest = dict(created=now.isoformat(), files=before, archive=digest(archive), dump=digest(dump),
                        release=(APP / '.deployed-commit').read_text().strip())
        (work / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True))
        (work / 'COMPLETE').write_text(MARKER)
        for path in work.iterdir():
            with path.open('rb') as f:
                os.fsync(f.fileno())
        final = ROOT / (now.strftime('%Y%m%dT%H%M%SZ-') + work.name[-8:])
        work.rename(final)
        fd = os.open(ROOT, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    prune(ROOT, KEEP)
    print(f'Database and {len(before)} uploaded files verified. Backup {final.name}.')


if __name__ == '__main__':
    with open('/run/lock/equipment-app-update.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        backup()
