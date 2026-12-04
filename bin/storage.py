"""Gzip-backed pipeline data, with stable logical names and content hashes.

Callers may use either ``corpus.json`` or ``corpus.json.gz``. Hashes always
describe the uncompressed bytes, so changing storage never invalidates text.
TeX, editable Markdown, fonts, databases and PDF/EPUB deliverables retain their
native formats. Source checkouts are read transparently but never migrated.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

DATA_SUFFIXES = {'.json', '.jsonl', '.ndjson', '.csv', '.tsv', '.xml', '.html', '.htm', '.txt', '.log', '.fls'}


def logical_path(path):
    path = Path(path)
    return path.with_suffix('') if path.suffix == '.gz' else path


def stored_path(path):
    """Prefer gzip, accepting legacy plain files during incremental migration."""
    plain = logical_path(path)
    compressed = Path(str(plain) + '.gz')
    if plain.is_file() and compressed.is_file():
        # A conversion interrupted between publication and unlink can leave
        # identical copies. Read them safely without silently choosing between
        # conflicting editorial versions.
        with plain.open('rb') as source, gzip.open(compressed, 'rb') as archived:
            same = hashlib.file_digest(source, 'sha256').digest() == hashlib.file_digest(archived, 'sha256').digest()
        if not same:
            raise ValueError(f'Ambiguous data: {plain} and {compressed} contain different text. '
                             'Compare them, preserve wanted edits, and remove the obsolete copy before retrying.')
    return compressed if compressed.is_file() else plain


def data_exists(path):
    return stored_path(path).is_file()


def open_data(path, *, encoding=None, errors=None, newline=None):
    path = stored_path(path)
    opener = gzip.open if path.suffix == '.gz' else open
    if encoding is None:
        return opener(path, 'rb')
    return opener(path, 'rt', encoding=encoding, errors=errors, newline=newline)


def read_text(path, encoding='utf-8', errors=None):
    with open_data(path, encoding=encoding, errors=errors) as stream:
        return stream.read()


def read_bytes(path):
    with open_data(path) as stream:
        return stream.read()


def read_json(path, default=None):
    if not data_exists(path):
        return default
    try:
        with open_data(path, encoding='utf-8') as stream:
            return json.load(stream)
    except (ValueError, OSError, EOFError) as error:
        raise ValueError(f'Cannot read JSON {path}[.gz]: {error}') from error


def digest(path):
    checksum = hashlib.sha256()
    with open_data(path) as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def data_glob(directory, pattern):
    """Return each logical name once, including captures stored only as gzip."""
    directory = Path(directory)
    paths = {logical_path(p) for pat in (pattern, pattern + '.gz') for p in directory.glob(pat)}
    return sorted(p for p in paths if data_exists(p))


def compressible(path):
    path = logical_path(path)
    return (path.suffix.lower() in DATA_SUFFIXES or
            path.suffix == '.md' and 'sources' in path.parts and path.name != 'README.md') and not path.name.startswith('requirements')


def write(path, value):
    """Publish complete UTF-8 data atomically, then retire any plain predecessor."""
    requested = Path(path)
    plain = logical_path(requested)
    compressed = requested.suffix == '.gz' or compressible(plain)
    path = Path(str(plain) + '.gz') if compressed else plain
    path.parent.mkdir(parents=True, exist_ok=True)
    data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '-')
    try:
        with os.fdopen(fd, 'wb') as raw:
            if compressed:
                # No filename/timestamp header: identical data produces identical gzip.
                with gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0) as stream:
                    stream.write(data.encode('utf-8'))
            else:
                raw.write(data.encode('utf-8'))
        os.replace(temp, path)
        if compressed:
            plain.unlink(missing_ok=True)
        return path
    finally:
        Path(temp).unlink(missing_ok=True)


def compress_file(path):
    """Compress external-tool text output after the tool closes it."""
    path = Path(path)
    if not path.is_file() or path.suffix == '.gz' or not compressible(path):
        return
    target = Path(str(path) + '.gz')
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.' + target.name + '-')
    try:
        with os.fdopen(fd, 'wb') as raw, path.open('rb') as source:
            with gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0) as stream:
                shutil.copyfileobj(source, stream)
        os.replace(temp, target)
        path.unlink()
    finally:
        Path(temp).unlink(missing_ok=True)


def migration_files(root):
    """Pipeline-owned data only; leave real Git checkouts and tool caches alone."""
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in {'.git', 'src', '__pycache__', 'texmf-var'})
        for name in sorted(files):
            path = Path(directory) / name
            if not path.is_symlink() and compressible(path) and path.suffix != '.gz':
                yield path


def migrate(root):
    """One-time pigz migration, verifying content before removing each original.

    Never force-overwrite an existing gzip file. A failed/interrupted conversion
    leaves the original available; reruns reuse an identical gzip predecessor.
    """
    if not shutil.which('pigz'):
        raise ValueError('pigz is required for the one-time data migration')
    count = before = after = 0
    for path in migration_files(root):
        target = Path(str(path) + '.gz')
        with path.open('rb') as stream:
            expected = hashlib.file_digest(stream, 'sha256').hexdigest()
        size = path.stat().st_size
        if not target.exists():
            fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.' + target.name + '-')
            try:
                with os.fdopen(fd, 'wb') as stream:
                    subprocess.run(['pigz', '-n', '-p', '4', '-c', '--', str(path)], stdout=stream, check=True)
                with gzip.open(temp, 'rb') as stream:
                    actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                if actual != expected:
                    raise ValueError('Compression changed content: ' + str(path))
                shutil.copystat(path, temp)
                os.replace(temp, target)
            finally:
                Path(temp).unlink(missing_ok=True)
        with gzip.open(target, 'rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Conflicting gzip file; original preserved: ' + str(path))
        path.unlink()
        count += 1
        before += size
        after += target.stat().st_size
    return dict(files=count, before_bytes=before, after_bytes=after)


if __name__ == '__main__':
    print(json.dumps(migrate(Path(__file__).resolve().parents[1])))
