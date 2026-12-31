"""Executed by the fenced workspace provider with a repository-relative file path."""
import codecs
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
import tempfile


PAGE_BYTES = 4800


def page_result(data, offset, file_bytes, sha256):
    decoder = codecs.getincrementaldecoder('utf-8')('replace')
    eof = offset + len(data) >= file_bytes
    page = decoder.decode(data, final=eof)
    consumed = len(data) - len(decoder.getstate()[0])
    return {'text': page, 'offset': offset, 'next_offset': None if eof else offset + consumed,
            'file_bytes': file_bytes, 'sha256': sha256}


def source_file(root, request):
    root = Path(root).resolve(strict=True)
    relative = PurePosixPath(request['path'])
    if not relative.parts or relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Expected a repository-relative path')
    path = (root / relative).resolve(strict=True)
    if (not path.is_relative_to(root) or any(part.casefold() == '.git' for part in
            (*relative.parts, *path.relative_to(root).parts)) or not path.is_file()):
        raise ValueError('Expected a regular source file within the repository')
    with path.open('rb') as source:
        opened = os.fstat(source.fileno())
        sha = hashlib.sha256()
        for block in iter(lambda: source.read(65536), b''):
            sha.update(block)
        digest = sha.hexdigest()
        if request['action'] == 'read':
            offset = request['offset']
            if type(offset) is not int or not 0 <= offset <= opened.st_size:
                raise ValueError('Read offset must be within the file')
            source.seek(offset)
            return page_result(source.read(PAGE_BYTES), offset, opened.st_size, digest)
        if request['action'] != 'replace' or not request['old_text']:
            raise ValueError('Specify a nonempty exact source fragment to replace')
        if digest != request['sha256']:
            raise ValueError('Source changed since the last read. Read the file again.')
        source.seek(0)
        data = source.read()
        old = request['old_text'].encode()
        index = data.find(old)
        if index < 0 or data.find(old, index + 1) >= 0:
            raise ValueError('The old text must match exactly once. Read a more specific fragment.')
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.biome-edit-', delete=False) as dest:
            temp = Path(dest.name)
            try:
                dest.write(memoryview(data)[:index])
                dest.write(request['content'].encode())
                dest.write(memoryview(data)[index+len(old):])
                os.fchmod(dest.fileno(), stat.S_IMODE(opened.st_mode))
                dest.flush()
                current = path.stat()
                if (current.st_ino, current.st_mtime_ns, current.st_size) != (opened.st_ino, opened.st_mtime_ns, opened.st_size):
                    raise ValueError('Source changed during the edit. Read the file again.')
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
    return {'edited': True}


if __name__ == '__main__':
    try:
        result = source_file('/workspace/source', json.loads(sys.argv[1]))
    except (ValueError, OSError) as exc:
        result = {'error': str(exc)}
    print(json.dumps(result))
