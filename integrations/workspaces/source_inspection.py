"""Read tracked text at an immutable GitHub revision, without a working tree."""
import bisect
import contextlib
import fcntl
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

from github_transport import git_config, project_name, source_url


SOURCE_TYPES = set((
    '.py .c .cc .cpp .cxx .h .hh .hpp .inc .rs .go .java .kt .swift '
    '.m .mm .js .jsx .ts .tsx .mjs .rb .sh .lua .sql .cs .dart .md .rst'
).split())
EXCLUDE_DIRS = {'vendor', 'third_party', 'third-party', 'node_modules', 'dist',
                'generated', '__pycache__', 'build'}
# This unattended reader is for ordinary application maintenance.
SENSITIVE_AREAS = {'auth', 'authentication', 'authorization', 'oauth', 'credential', 'credentials',
                   'crypto', 'cryptography', 'password', 'passwords', 'secret', 'secrets', 'jwt',
                   'openssl', 'tls', 'security', 'cve', 'exploit', 'exploits', 'pentest', 'malware'}
MAX_BLOB = 512 * 1024
SCAN_FILES = 2
SCAN_LINES = 44
LINE_CHARS = 450
MAX_VISITS = 16
SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['mode', 'project', 'base_branch'],
    'properties': {
        'mode': {'type': 'string', 'enum': ['scan', 'context']},
        'project': {'type': 'string'}, 'base_branch': {'type': 'string'},
        'cursor': {'type': 'object', 'additionalProperties': False, 'properties': {
            'path': {'type': 'string'}, 'line': {'type': 'integer', 'minimum': 1}}},
        'commit': {'type': 'string', 'pattern': '^[0-9a-f]{40}$'},
        'path': {'type': 'string'}, 'line': {'type': 'integer', 'minimum': 1},
        'symbol': {'type': 'string'}, 'related_paths': {'type': 'array', 'items': {'type': 'string'}},
    },
}


def valid_path(path):
    if not isinstance(path, str) or not path or len(path) > 512 or not path.isprintable():
        return False
    parts = path.split('/')
    if any(not p or p.startswith('.') or p.casefold() in EXCLUDE_DIRS for p in parts):
        return False
    tokens = re.findall(r'[a-z]+', re.sub(r'([a-z])([A-Z])', r'\1_\2', path).lower())
    return not SENSITIVE_AREAS.intersection(tokens)


def validate(args):
    if not isinstance(args, dict) or not set(SCHEMA['required']) <= args.keys():
        raise ValueError('Supply the repository, branch and inspection mode')
    project_name(args['project'])
    branch = args['base_branch']
    if (not isinstance(branch, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}', branch)
            or subprocess.run(['/usr/bin/git', 'check-ref-format', 'refs/heads/' + branch]).returncode):
        raise ValueError('Invalid source branch')
    if args['mode'] == 'scan':
        cursor = args.get('cursor', {})
        if (args.keys() - {'mode', 'project', 'base_branch', 'cursor'} or not isinstance(cursor, dict)
                or (cursor and (cursor.keys() != {'path', 'line'} or not valid_path(cursor['path'])
                    or type(cursor['line']) is not int or cursor['line'] < 1))):
            raise ValueError('Invalid source cursor')
    elif args['mode'] == 'context':
        if (args.keys() - (SCHEMA['properties'].keys() - {'cursor'})
                or not isinstance(args.get('commit'), str) or not re.fullmatch(r'[0-9a-f]{40}', args['commit'])
                or not valid_path(args.get('path')) or type(args.get('line')) is not int or args['line'] < 1):
            raise ValueError('Context requires an exact commit and source location')
        paths = args.get('related_paths', [])
        if not isinstance(paths, list) or len(paths) > 8 or not all(valid_path(p) for p in paths):
            raise ValueError('Invalid related source paths')
        if 'symbol' in args and (not isinstance(args['symbol'], str) or len(args['symbol']) > 160):
            raise ValueError('Invalid source symbol')
    else:
        raise ValueError('Unknown source inspection mode')


def git(repo, *args, options=(), allow_no_match=False):
    command = ['/usr/bin/git', *options, '--git-dir=' + str(repo), *args]
    proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0'))
    if proc.returncode and not (allow_no_match and proc.returncode == 1):
        # A Git transport error can include an ephemeral authenticated proxy URL.
        raise ValueError('Source inspection Git operation failed: ' + args[0])
    return proc.stdout


@contextlib.contextmanager
def snapshot(cache, args):
    project = args['project']
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = hashlib.sha256(project.encode()).hexdigest()
    repo = cache / (name + '.git')
    branch = 'refs/heads/' + args['base_branch']
    with (cache / (name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (repo / 'HEAD').is_file():
            git(repo, 'init', '--bare', '--quiet')
        # Hold the last observed head until the next scan and leave source
        # history in GitHub. In-flight workflows separately retain the exact
        # repository and commit from their authoritative scan receipt.
        if args['mode'] == 'scan':
            with git_config(project) as flags:
                git(repo, 'fetch', '--no-tags', '--depth=1',
                    source_url(project), '+' + branch + ':' + branch, options=flags)
            commit = git(repo, 'rev-parse', '--verify', branch + '^{commit}').decode().strip()
        else:
            commit = args['commit']
            exists = subprocess.run(['/usr/bin/git', '--git-dir=' + str(repo), 'cat-file', '-e', commit + '^{commit}'],
                                    stderr=subprocess.DEVNULL)
            if exists.returncode:
                with git_config(project) as flags:
                    git(repo, 'fetch', '--no-tags', '--depth=1', source_url(project), commit, options=flags)
            if git(repo, 'rev-parse', '--verify', commit + '^{commit}').decode().strip() != commit:
                raise ValueError('Source context needs the exact pinned commit')
        yield repo, commit


def inventory(repo, commit):
    result = {}
    for entry in git(repo, 'ls-tree', '-rlz', commit).split(b'\0'):
        if not entry:
            continue
        header, raw = entry.split(b'\t', 1)
        mode, kind, blob, size = header.split()
        path = raw.decode('utf-8', 'replace')
        if (kind == b'blob' and mode in (b'100644', b'100755') and valid_path(path)
                and PurePosixPath(path).suffix.casefold() in SOURCE_TYPES and 0 < int(size) <= MAX_BLOB):
            result[path] = blob.decode('ascii')
    return result


def read_lines(repo, blob):
    raw = git(repo, 'cat-file', 'blob', blob)
    if b'\0' in raw:
        return []
    try:
        return raw.decode('utf-8').splitlines()
    except UnicodeDecodeError:
        return []


def excerpt(path, blob, lines, start, count, budget):
    selected = []
    clipped = []
    for n in range(start, min(start + count, len(lines) + 1)):
        line = lines[n - 1]
        fragment = line[:LINE_CHARS]
        if len(fragment.encode()) + 1 > budget and selected:
            break
        if fragment != line:
            clipped.append(n)
        selected.append(fragment)
        budget -= len(fragment.encode()) + 1
    if not selected:
        return None
    result = {'path': path, 'blob': blob, 'start_line': start, 'end_line': start + len(selected) - 1,
              'text': '\n'.join(selected)}
    if clipped:
        result['partial_lines'] = clipped
    return result


def words(path):
    return {w for w in re.findall(r'[a-z0-9]+', PurePosixPath(path).stem.lower())
            if len(w) > 2 and w not in {'test', 'tests', 'main', 'index', 'readme'}}


def nearby(index, path):
    parent = PurePosixPath(path).parent
    terms = words(path)
    def score(other):
        return 3 * len(terms & words(other)) + int(PurePosixPath(other).parent == parent)
    ranked = sorted(((score(p), p) for p in index if p != path), key=lambda row: (-row[0], row[1]))
    return [p for rank, p in ranked[:12] if rank]


def scan(repo, index, cursor):
    # Stable path hashes distribute the scan across the repository rather than
    # concentrating the first months of hourly checks in one alphabetic directory.
    def order(path):
        return hashlib.sha256(path.encode()).digest(), path
    paths = sorted(index, key=order)
    if not paths:
        return {'excerpts': [], 'nearby_paths': [], 'next_cursor': {}}
    key = cursor.get('path')
    pos = bisect.bisect_left([order(p) for p in paths], order(key)) % len(paths) if key else 0
    line = cursor['line'] if paths[pos] == key else 1
    excerpts = []
    wrapped = False
    # Every visited page advances the cursor, including invalid-text files and
    # a previous revision whose corresponding file has become shorter.
    for _ in range(MAX_VISITS):
        path = paths[pos]
        lines = read_lines(repo, index[path])
        part = excerpt(path, index[path], lines, line, SCAN_LINES, 2600)
        if part:
            excerpts.append(part)
        if part and part['end_line'] < len(lines):
            line = part['end_line'] + 1
        else:
            pos, line = (pos + 1) % len(paths), 1
            if pos == 0:
                wrapped = True
                break
        if len(excerpts) == SCAN_FILES:
            break
    related = []
    for part in excerpts:
        related.extend(nearby(index, part['path'])[:5])
    return {'excerpts': excerpts, 'nearby_paths': list(dict.fromkeys(related)),
            'next_cursor': {} if wrapped else {'path': paths[pos], 'line': line}}


def around(path, blob, lines, line, radius, budget):
    # Include the exact anchor, even when preceding lines use the byte budget.
    before = line
    remaining = budget // 2
    while before > max(1, line - radius):
        cost = len(lines[before - 2][:LINE_CHARS].encode()) + 1
        if cost > remaining:
            break
        remaining -= cost
        before -= 1
    return excerpt(path, blob, lines, before, line + radius - before + 1, budget)


def context(repo, commit, index, args):
    path, line = args['path'], args['line']
    if path not in index:
        raise ValueError('Location is not an eligible source blob')
    lines = read_lines(repo, index[path])
    if line > len(lines):
        raise ValueError('Location outside pinned source')
    primary = around(path, index[path], lines, line, 45, 5200)
    hints = [p for p in args.get('related_paths', []) if p in index and p != path]
    symbol = args.get('symbol', '')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{2,95}', symbol):
        candidates = re.findall(r'\b([A-Za-z_][A-Za-z0-9_]{2,95})\s*\(', lines[line-1])
        symbol = next((s for s in candidates if s not in {'for', 'while', 'switch', 'return', 'sizeof'}), '')
    matches = []
    if symbol:
        prefix = (commit + ':').encode()
        paths = list(index)
        for start in range(0, len(paths), 128):
            raw = git(repo, '--literal-pathspecs', 'grep', '-I', '-F', '-w', '-l', '-z',
                      '-e', symbol, commit, '--', *paths[start:start+128], allow_no_match=True)
            matches.extend(v[len(prefix):].decode('utf-8', 'replace')
                           for v in raw.split(b'\0') if v.startswith(prefix))
        matches = [p for p in matches if p in index and p != path]
        matches.sort(key=lambda p: (-len(words(p) & words(path)), p))
    peers = nearby(index, path)
    candidates = list(dict.fromkeys(hints[:1] + matches[:2] + hints[1:] + peers))
    excerpts = [primary]
    for candidate in candidates[:8]:
        other = read_lines(repo, index[candidate])
        if not other:
            continue
        anchor = next((n for n, value in enumerate(other, 1) if symbol and symbol in value), 1)
        part = around(candidate, index[candidate], other, anchor, 14, 1450)
        part['relationship'] = ('symbol reference' if candidate in matches else
                                'requested context' if candidate in hints else 'related name or directory')
        excerpts.append(part)
        if len(excerpts) >= 4:
            break
    return {'excerpts': excerpts, 'nearby_paths': peers}


def inspect_source(args, cache):
    validate(args)
    with snapshot(cache, args) as (repo, commit):
        index = inventory(repo, commit)
        result = (scan(repo, index, args.get('cursor', {})) if args['mode'] == 'scan'
                  else context(repo, commit, index, args))
        return dict(result, project=args['project'], base_branch=args['base_branch'], commit=commit)
