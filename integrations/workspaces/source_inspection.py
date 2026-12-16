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
DOCS_PER_CHECK = 128
SCRIPT_COMMAND = re.compile(r'^\s*(?:python3?|bash|sh)\s+(?:\./)?((?:scripts|tools|tests?)/[\w./-]+\.(?:py|sh))(?=\s|$)', re.ASCII)
PROBE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'properties': {
    'commit': {'type': 'string'}, 'path': {'type': 'string'}, 'line': {'type': 'integer'},
    'ordinary_next': {'type': 'boolean'}, 'complete': {'type': 'boolean'}}}
SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['mode', 'project', 'base_branch'],
    'properties': {
        'mode': {'type': 'string', 'enum': ['scan', 'context', 'proof']},
        'project': {'type': 'string'}, 'base_branch': {'type': 'string'},
        'cursor': {'type': 'object', 'additionalProperties': False, 'properties': {
            'path': {'type': 'string'}, 'line': {'type': 'integer', 'minimum': 1}}},
        'commit': {'type': 'string', 'pattern': '^[0-9a-f]{40}$'},
        'path': {'type': 'string'}, 'line': {'type': 'integer', 'minimum': 1},
        'symbol': {'type': 'string'}, 'related_paths': {'type': 'array', 'items': {'type': 'string'}},
        'query': {'type': 'string'}, 'inspect_path': {'type': 'string'},
        'probe': PROBE_SCHEMA,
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
        if (args.keys() - {'mode', 'project', 'base_branch', 'cursor', 'probe'} or not isinstance(cursor, dict)
                or (cursor and (cursor.keys() != {'path', 'line'} or not valid_path(cursor['path'])
                    or type(cursor['line']) is not int or cursor['line'] < 1))):
            raise ValueError('Invalid source cursor')
        if 'probe' in args:
            probe = args['probe']
            if (not isinstance(probe, dict) or probe.keys() - PROBE_SCHEMA['properties'].keys()
                    or probe and not re.fullmatch(r'[0-9a-f]{40}', str(probe.get('commit', '')))
                    or 'path' in probe and not valid_path(probe['path'])
                    or 'line' in probe and (type(probe['line']) is not int or probe['line'] < 0)
                    or any(type(probe[k]) is not bool for k in ('ordinary_next', 'complete') if k in probe)):
                raise ValueError('Invalid document inspection cursor')
    elif args['mode'] in ('context', 'proof'):
        fields = {'mode', 'project', 'base_branch', 'commit', 'path', 'line'}
        fields.update(('query', 'inspect_path') if args['mode'] == 'proof' else ('related_paths', 'symbol'))
        if (args.keys() - fields
                or not isinstance(args.get('commit'), str) or not re.fullmatch(r'[0-9a-f]{40}', args['commit'])
                or not valid_path(args.get('path')) or type(args.get('line')) is not int or args['line'] < 1):
            raise ValueError('Context requires an exact commit and source location')
        paths = args.get('related_paths', [])
        if not isinstance(paths, list) or len(paths) > 8 or not all(valid_path(p) for p in paths):
            raise ValueError('Invalid related source paths')
        if 'symbol' in args and (not isinstance(args['symbol'], str) or len(args['symbol']) > 160):
            raise ValueError('Invalid source symbol')
        if args['mode'] == 'proof':
            query = args.get('query')
            if (not isinstance(query, str) or not 2 <= len(query) <= 128 or not query.isprintable()
                    or not query.strip() or 'inspect_path' in args and not valid_path(args['inspect_path'])):
                raise ValueError('Proof requires a bounded literal and an eligible optional path')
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


def inventory(repo, commit, tracked=None):
    result = {}
    for entry in git(repo, 'ls-tree', '-rlz', commit).split(b'\0'):
        if not entry:
            continue
        header, raw = entry.split(b'\t', 1)
        mode, kind, blob, size = header.split()
        path = raw.decode('utf-8', 'replace')
        if tracked is not None:
            # Include symlinks, submodules, excluded and oversized files when
            # determining presence. Only eligible blobs may supply source text.
            tracked.add(path)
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


def script_check(path, line, text, tracked):
    match = SCRIPT_COMMAND.match(text)
    if not match or not valid_path(match[1]):
        return None
    target = match[1]
    locations = list(dict.fromkeys([target, str(PurePosixPath(path).parent / target)]))
    # A tracked parent can be a symlink or a submodule. Its descendants need
    # separate interpretation. The read-only scan never follows it.
    if any(str(p) in tracked for location in locations
           for p in (PurePosixPath(location), *PurePosixPath(location).parents)):
        return None
    return {'kind': 'missing_documented_script', 'path': path, 'line': line,
            'script': target, 'absent_at': locations}


def inspect_documents(repo, commit, index, tracked, cursor, probe):
    """Look for a reproducible checkout failure, retaining independent ordinary coverage."""
    if probe.get('ordinary_next'):
        return dict(scan(repo, index, cursor), next_probe=dict(probe, ordinary_next=False))
    if probe.get('commit') != commit:
        probe = {'commit': commit}
    if probe.get('complete'):
        return dict(scan(repo, index, cursor), next_probe=probe)
    docs = sorted(p for p in index if PurePosixPath(p).suffix.lower() in ('.md', '.rst'))
    start = bisect.bisect_left(docs, probe.get('path', ''))
    page = docs[start:start + DOCS_PER_CHECK]
    if page:
        output = git(repo, '--literal-pathspecs', 'grep', '-n', '-z', '-I', '-E', '-e',
                     r'^[[:space:]]*(python3?|bash|sh)[[:space:]]+(\./)?(scripts|tools|tests?)/',
                     commit, '--', *page, allow_no_match=True)
        for row in output.splitlines():
            fields = row.split(b'\0', 2)
            if len(fields) != 3:
                continue
            path = fields[0][len(commit)+1:].decode('utf-8', 'replace')
            number = int(fields[1])
            if path == probe.get('path') and number <= probe.get('line', 0):
                continue
            check = script_check(path, number, fields[2].decode('utf-8', 'replace'), tracked)
            if check:
                lines = read_lines(repo, index[path])
                if not 1 <= number <= len(lines) or script_check(path, number, lines[number-1], tracked) != check:
                    continue
                source = around(path, index[path], lines, number, 5, 2600)
                if source and number not in source.get('partial_lines', []):
                    return {'excerpts': [source], 'nearby_paths': [], 'checkout_check': check,
                            'next_cursor': cursor, 'next_probe': {'commit': commit, 'path': path,
                            'line': number, 'ordinary_next': True}}
    next_page = start + len(page)
    next_probe = ({'commit': commit, 'path': docs[next_page], 'line': 0} if next_page < len(docs)
                  else {'commit': commit, 'complete': True})
    return dict(scan(repo, index, cursor), next_probe=next_probe)


IDENTIFIER = r'[A-Za-z_][A-Za-z0-9_]{2,95}'
SYMBOL_REF = re.compile(r'`(?:[A-Za-z_0-9]+(?:::|\.))*(' + IDENTIFIER + r')(?:\(\))?`|\b(' + IDENTIFIER + r')\s*\(')
COMMON_SYNTAX = {'for', 'while', 'switch', 'return', 'sizeof', 'static_cast', 'if', 'else',
                 'assert', 'raise', 'range', 'len', 'print', 'function', 'defined'}


def source_symbols(lines, line, supplied):
    if re.fullmatch(IDENTIFIER, supplied):
        return [supplied], {supplied}
    found, focal = [], set()
    for distance in (0, -1, 1, -2, 2, -3, 3, -4, 4):
        at = line - 1 + distance
        if 0 <= at < len(lines):
            text = lines[at][:2048]
            candidates = [m[1] or m[2] for m in SYMBOL_REF.finditer(text)]
            if distance == 0:
                # Distinctive named thresholds and flags identify the surrounding
                # contract even when its helper calls occur all over the project.
                constants = re.findall(r'\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b', text)
                candidates.extend(sorted(dict.fromkeys(constants), key=len, reverse=True))
            for symbol in candidates:
                if len(symbol) <= 96 and symbol not in COMMON_SYNTAX and symbol not in found:
                    found.append(symbol)
                    if distance == 0:
                        focal.add(symbol)
                    if len(found) == 3:
                        return found, focal
    return found, focal


def name_terms(name):
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', name)
    return set(re.findall(r'[a-z0-9]+', spaced.lower()))


def context_role(path):
    terms = name_terms(path)
    if terms & {'bench', 'benchmark', 'benchmarks', 'fixture', 'fixtures', 'mock', 'mocks', 'examples', 'testdata'}:
        return 'support'
    if PurePosixPath(path).suffix.lower() in ('.md', '.rst') or terms & {'docs', 'documentation'}:
        return 'doc'
    if terms & {'test', 'tests', 'spec', 'specs'}:
        return 'test'
    return 'source'


def local_definition(lines, symbols, focal, primary):
    """Find an unambiguous same-file definition beyond the primary excerpt."""
    for symbol in symbols:
        if symbol not in focal:
            continue
        name = re.escape(symbol)
        definition = re.compile(r'^\s*(?:(?:(?:async\s+)?def|fn|func|function)\s+' + name
                                + r'\s*\(|(?!(?:if|return|while|for|else|switch)\b)'
                                + r'[\w:*&,<> ]+\s+[*&]*' + name + r'\s*\([^;{}]*\)\s*(?:const\s*)?\{)')
        locations = [n for n, text in enumerate(lines, 1) if definition.match(text[:LINE_CHARS])]
        if len(locations) == 1 and not primary['start_line'] <= locations[0] <= primary['end_line']:
            return locations[0]
    return None


def symbol_anchors(repo, commit, index, path, symbols, focal, hints, read_peer):
    if not symbols:
        return {}
    # Only eligible tracked files participate in the literal Git search. Bound the
    # follow-up blob reads even when a common name occurs in thousands of files.
    paths = list(index)
    # Keep individual matches before applying each role's read budget. A
    # neighboring identifier alone must not displace files with exact focal hits.
    matches = {}
    prefix = (commit + ':').encode()
    for symbol in symbols:
        for start in range(0, len(paths), 128):
            raw = git(repo, '--literal-pathspecs', 'grep', '-I', '-F', '-w', '-l', '-z', '-e', symbol,
                      commit, '--', *paths[start:start+128], allow_no_match=True)
            for entry in raw.split(b'\0'):
                if entry.startswith(prefix):
                    candidate = entry[len(prefix):].decode('utf-8', 'replace')
                    if candidate != path and candidate in index:
                        matches.setdefault(candidate, set()).add(symbol)
    terms = set().union(*(name_terms(s) for s in symbols))
    refs = re.compile(r'\b(?:' + '|'.join(map(re.escape, symbols)) + r')\b', re.ASCII)
    definitions = re.compile(r'\b(?:def|fn|func|function|class|struct)\s+' + refs.pattern
                             + r'|' + refs.pattern + r'\s*\([^;{}]*\)\s*(?:const\s*)?(?:\{|=>)')
    assertion = re.compile(r'\b(?:assert\w*|EXPECT_\w+|ASSERT_\w+|REQUIRE|CHECK|expect)\b', re.I)
    by_role = {}
    implementation_terms = set()

    def file_priority(candidate):
        matched = matches[candidate]
        stem = name_terms(PurePosixPath(candidate).stem)
        return (-len(matched & focal), -len(matched), -len(stem & implementation_terms),
                -len(stem & terms), candidate not in hints, min(symbols.index(name) for name in matched))

    for role, limit in (('source', 3), ('test', 2), ('doc', 2), ('support', 1)):
        candidates = [p for p in matches if context_role(p) == role]
        candidates.sort(key=lambda p: (file_priority(p), p))
        ranked = []
        for candidate in candidates[:limit]:
            best = None
            for n, text in enumerate(read_peer(candidate), 1):
                text = text[:LINE_CHARS]
                hits = set(refs.findall(text))
                if not hits:
                    continue
                # Prefer co-occurring identifiers, then a declaration or assertion.
                strong = (role == 'source' and bool(definitions.search(text))
                          or role == 'test' and bool(assertion.search(text)))
                priority = (-len(hits), not strong, -len(hits & focal), min(symbols.index(s) for s in hits), n)
                if best is None or priority < best:
                    best = priority
            if best:
                rank = file_priority(candidate)
                ranked.append((rank[:2], best[:-1], rank[2:], candidate, best[-1]))
        by_role[role] = [(p, anchor) for *_, p, anchor in sorted(ranked)]
        if role == 'source' and by_role[role]:
            primary_path = by_role[role][0][0]
            implementation_terms = name_terms(PurePosixPath(primary_path).stem)
    # Spend the first two peer windows on production behavior and its check. The
    # third can show a caller or documented contract before considering weak hints.
    first = by_role['source'][:1] + by_role['test'][:1]
    remaining = (by_role['source'][1:] + by_role['doc'] if context_role(path) == 'doc'
                 else by_role['doc'] + by_role['source'][1:])
    peers = first + remaining + by_role['test'][1:]
    peers.sort(key=lambda pair: not (matches[pair[0]] & focal))
    return dict(peers + by_role['support'])


def context(repo, commit, index, args, tracked=None):
    path, line = args['path'], args['line']
    if path not in index:
        raise ValueError('Location is not an eligible source blob')
    lines = read_lines(repo, index[path])
    if line > len(lines):
        raise ValueError('Location outside pinned source')
    primary = around(path, index[path], lines, line, 45, 5200)
    check = None
    companions = {}
    if tracked is not None and PurePosixPath(path).suffix.lower() in ('.md', '.rst'):
        check = script_check(path, line, lines[line-1], tracked)
        if check:
            for neighbor in lines[max(0, line-10):line+9]:
                match = SCRIPT_COMMAND.match(neighbor)
                if match and match[1] in index:
                    companions[match[1]] = 1
    hints = [p for p in args.get('related_paths', []) if p in index and p != path]
    cached = {}

    def read_peer(candidate):
        if candidate not in cached and len(cached) < 8:
            cached[candidate] = read_lines(repo, index[candidate])
        return cached.get(candidate, ())

    symbols, focal = source_symbols(lines, line, args.get('symbol', ''))
    anchors = {} if check else symbol_anchors(repo, commit, index, path, symbols, focal, hints, read_peer)
    peers = nearby(index, path)
    candidates = list(dict.fromkeys([*companions, *anchors, *hints, *peers]))
    excerpts = [primary]
    definition = local_definition(lines, symbols, focal, primary) if context_role(path) == 'source' else None
    if definition:
        part = around(path, index[path], lines, definition, 12, 1450)
        part['relationship'] = 'same-file definition of focal symbol'
        excerpts.append(part)
    for candidate in candidates[:8]:
        other = read_peer(candidate)
        if not other:
            continue
        anchor = anchors.get(candidate, 1)
        part = around(candidate, index[candidate], other, anchor, 14, 1450)
        part['relationship'] = ('neighboring documented command' if candidate in companions else
                                'symbol reference' if candidate in anchors else
                                'requested context' if candidate in hints else 'related name or directory')
        excerpts.append(part)
        if len(excerpts) >= 4:
            break
    result = {'excerpts': excerpts, 'nearby_paths': peers}
    if check:
        result['checkout_check'] = check
    return result


def proof(repo, commit, index, args, tracked):
    """Look for evidence for or against the estimate without executing repository code."""
    page = context(repo, commit, index, args, tracked)
    query, requested = args['query'], args.get('inspect_path', '')
    paths = sorted(index)
    prefix = (commit + ':').encode()

    def matching_files(literal):
        matches = []
        for start in range(0, len(paths), 128):
            raw = git(repo, '--literal-pathspecs', 'grep', '-I', '-F', '-l', '-z', '-e', literal, commit,
                      '--', *paths[start:start + 128], allow_no_match=True)
            matches.extend(p[len(prefix):].decode() for p in raw.split(b'\0') if p.startswith(prefix))
        return matches

    hits = matching_files(query)
    # A model can request a literal that does not occur in source. Check the
    # documented filename independently when the tracked-tree witness found it missing.
    script = page.get('checkout_check', {}).get('script', '').rsplit('/', 1)[-1]
    script_hits = (hits if query == script else matching_files(script)) if script else []
    windows = []
    for path in dict.fromkeys([requested, *script_hits[:4], *hits[:5]]):
        if path not in index:
            continue
        lines = read_lines(repo, index[path])
        if lines:
            literal = script if path in script_hits else query
            anchor = next((n for n, line in enumerate(lines, 1) if literal in line), 1)
            window = around(path, index[path], lines, anchor, 10, 1800)
            windows.append(window)
    # Keep the anchor and the original behavioral evidence even if the requested
    # literal also occurs in a lengthy list of unrelated call sites.
    excerpts = page['excerpts'][:1]
    for part in windows + page['excerpts'][1:]:
        if (script and part['path'] != requested and part['path'] != args['path']
                and part['path'] not in script_hits and part['path'] not in hits):
            continue
        if any(prior['path'] == part['path'] and prior['start_line'] <= part['start_line']
               and prior['end_line'] >= part['end_line'] for prior in excerpts):
            continue
        excerpts.append(part)
    page['excerpts'] = excerpts
    page['proof_search'] = {'query': query, 'requested_path': requested,
                            'path_tracked': requested in tracked if requested else None,
                            'eligible_files': len(paths), 'matching_files': len(hits),
                            'example_paths': hits[:8], 'scope': 'eligible tracked text at this commit'}
    if script:
        page['proof_search']['documented_script'] = {
            'literal': script, 'matching_files': len(script_hits), 'example_paths': script_hits[:8]}
    return page


def inspect_source(args, cache):
    validate(args)
    with snapshot(cache, args) as (repo, commit):
        tracked = set()
        index = inventory(repo, commit, tracked)
        if args['mode'] == 'proof':
            result = proof(repo, commit, index, args, tracked)
        elif args['mode'] == 'context':
            result = context(repo, commit, index, args, tracked)
        elif 'probe' in args:
            result = inspect_documents(repo, commit, index, tracked, args.get('cursor', {}), args['probe'])
        else:
            result = scan(repo, index, args.get('cursor', {}))
        return dict(result, project=args['project'], base_branch=args['base_branch'], commit=commit)
