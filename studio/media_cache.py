"""Bounded, project-local cache of derived (not source) video segments."""
import hashlib
import json
import os
import re
import shutil
import uuid
from pathlib import Path

MAX_BYTES = 512 * 1024**2
MIN_FREE = 1024**3
SCHEMA = 'normalized-h264-v1'
ENTRY = re.compile(r'[0-9a-f]{64}\.mp4')


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class NormalizedClipCache:
    def __init__(self, project_dir, limit=MAX_BYTES):
        self.project_dir = Path(project_dir)
        self.root = self.project_dir / '.media_cache' / SCHEMA
        self.limit = limit

    def key(self, source, *, ffmpeg_version, width, height, frames, fps, still):
        if not ffmpeg_version:
            return None
        try:
            data = dict(schema=SCHEMA, source=file_digest(source), ffmpeg=ffmpeg_version,
                        width=width, height=height, frames=frames, fps=fps, still=still,
                        encoder='libx264-fast-crf19-yuv420p')
            return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        except OSError:
            return None

    def _file(self, key):
        if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{64}', key):
            raise ValueError('invalid cache key')
        return self.root / (key + '.mp4')

    def restore(self, key, destination):
        if key is None:
            return False
        path = self._file(key)
        try:
            if not self.root.resolve().is_relative_to(self.project_dir.resolve()):
                return False
            if path.is_symlink() or path.with_suffix('.sha256').is_symlink():
                return False
            if not path.is_file() or path.stat().st_size <= 0:
                return False
            if file_digest(path) != path.with_suffix('.sha256').read_text(encoding='ascii').strip():
                return False
            # Do not hardlink: FFmpeg can overwrite a scratch file on retry.
            shutil.copyfile(path, destination)
            os.utime(path, None)
            return True
        except (OSError, UnicodeError):
            return False

    def store(self, key, source):
        if key is None:
            return False
        path = self._file(key)
        temp = path.with_name('.' + uuid.uuid4().hex + '.tmp')
        receipt = temp.with_suffix('.sha256')
        try:
            size = source.stat().st_size
            if not self.root.resolve().is_relative_to(self.project_dir.resolve()):
                return False
            if self.root.is_symlink() or size <= 0 or size > self.limit:
                return False
            self.root.mkdir(parents=True, exist_ok=True)
            entries = []
            for entry in self.root.iterdir():
                if ENTRY.fullmatch(entry.name) and entry.is_file() and not entry.is_symlink() and entry != path:
                    stat = entry.stat()
                    entries.append((stat.st_mtime, stat.st_size, entry))
            total = sum(item[1] for item in entries)
            for _, count, entry in sorted(entries):
                if total + size <= self.limit:
                    break
                entry.unlink(missing_ok=True)
                entry.with_suffix('.sha256').unlink(missing_ok=True)
                total -= count
            if shutil.disk_usage(self.root).free < MIN_FREE + size:
                return False
            shutil.copyfile(source, temp)
            receipt.write_text(file_digest(temp), encoding='ascii')
            temp.replace(path)
            receipt.replace(path.with_suffix('.sha256'))
            return True
        except OSError:
            # Derived cache must never make a healthy export fail.
            return False
        finally:
            for item in (temp, receipt):
                try:
                    item.unlink(missing_ok=True)
                except OSError:
                    pass
