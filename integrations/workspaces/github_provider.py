"""GitHub backend for the existing Biome Git provider contracts."""
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote, urlencode

from github_transport import git_config, host_token, project_name, public_output
import source_inspection

GIT_HOME = Path.home() / '.local/share/biome-gitlab'
PR_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['project', 'head', 'base', 'title'],
    'properties': {
        **{key: {'type': 'string', 'minLength': 1} for key in ('project', 'head', 'base', 'title')},
        'body': {'type': 'string'}, 'draft': {'type': 'boolean'},
        'expected_head_sha': {'type': 'string', 'pattern': '^[0-9a-f]{40}$'},
    },
}
TOOLS = [{'name': 'create_pull_request', 'description': 'Create or recover a GitHub pull request for the published branch.', 'inputSchema': PR_SCHEMA},
         {'name': 'inspect_source', 'description': 'Read a bounded source window or supporting context at a pinned GitHub revision.',
          'inputSchema': source_inspection.SCHEMA}]


class GitHubError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__('GitHub API returned HTTP ' + str(status))


def api(method, path, payload=None):
    conn = http.client.HTTPSConnection('api.github.com', timeout=60)
    try:
        headers = {'Authorization': 'Bearer ' + host_token(), 'Accept': 'application/vnd.github+json',
                   'User-Agent': 'BiomeRTE-Git', 'Content-Type': 'application/json'}
        conn.request(method, path, json.dumps(payload).encode() if payload is not None else None, headers)
        response = conn.getresponse()
        if response.status not in (200, 201):
            raise GitHubError(response.status)
        return json.load(response)
    finally:
        conn.close()


def pull_request(args):
    if set(args) - PR_SCHEMA['properties'].keys() or any(not isinstance(args.get(k), str) or not args[k].strip() for k in PR_SCHEMA['required']):
        raise ValueError('Invalid create_pull_request arguments')
    project = project_name(args['project'])
    head, base = args['head'], args['base']
    if not re.fullmatch(r'biome/[A-Za-z0-9_-]+', head) or head == base:
        raise ValueError('Expected a dedicated Biome pull request branch')
    root = '/repos/' + project
    expected = args.get('expected_head_sha')
    if expected is not None and (not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{40}', expected)):
        raise ValueError('Invalid published head SHA')
    published = api('GET', root + '/git/ref/heads/' + quote(head, safe='/'))['object']['sha']
    if expected and published != expected:
        raise ValueError('GitHub branch has moved from the verified commit')
    query = urlencode({'state': 'open', 'head': project.split('/')[0] + ':' + head, 'base': base, 'per_page': 100})

    def existing():
        return next((pr for pr in api('GET', root + '/pulls?' + query)
                     if (pr['head'].get('repo') or {}).get('full_name', '').lower() == project.lower()
                     and pr['head']['ref'] == head and pr['base']['ref'] == base), None)

    pr = existing()
    if pr is None:
        fields = {k: args[k] for k in ('head', 'base', 'title', 'body', 'draft') if k in args}
        try:
            pr = api('POST', root + '/pulls', fields)
        except GitHubError as exc:
            if exc.status != 422:
                raise
            pr = existing()
            if pr is None:
                raise
    if pr['head']['sha'] != published:
        raise ValueError('Pull request head differs from the verified commit')
    return {'url': pr['html_url'], 'number': pr['number'], 'head_sha': pr['head']['sha'],
            'head': head, 'base': base, 'project': project}


def git_cli(legacy, tool, args):
    root, cwd = legacy.workspace(args)
    kind = tool.removeprefix('git.')
    argv = args.get('argv', []) if kind == 'cli' else [kind, *args.get('options', [])]
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise ValueError('Git needs an argv array')
    if kind == 'clone':
        if cwd == root or cwd.exists():
            raise ValueError('Clone needs a new destination')
        argv.extend(['--', args['url'], str(cwd)])
        run_dir = cwd.parent
    else:
        run_dir = cwd
    run_dir.mkdir(parents=True, exist_ok=True)
    locks = GIT_HOME / 'locks'
    locks.mkdir(exist_ok=True)
    with (locks / (hashlib.sha256(str(cwd).encode()).hexdigest() + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        candidates = [a for a in argv if a.startswith('https://github.com/')]
        if not candidates and kind != 'clone':
            origin = subprocess.run(['/usr/bin/git', 'config', '--get', 'remote.origin.url'], cwd=run_dir, capture_output=True, text=True)
            candidates = [origin.stdout.strip()] if origin.stdout.startswith('https://github.com/') else []
        flags = ['-c', 'credential.helper=', '-c', 'user.name=Biome Agent', '-c', 'user.email=biome-agent@biome.local']
        def run(options):
            return subprocess.run(['/usr/bin/git', *options, *argv], cwd=run_dir, input=args.get('stdin', '').encode(),
                                  env=dict(os.environ, GIT_TERMINAL_PROMPT='0'), capture_output=True)
        if candidates:
            project = project_name(candidates[0][len('https://github.com/'):].removesuffix('.git'))
            with git_config(project) as options:
                result = run(options)
        else:
            options = flags
            result = run(options)
        return {'ok': result.returncode == 0, 'result': {'exit_code': result.returncode, 'stdout': public_output(result.stdout, options),
                'stderr': public_output(result.stderr, options), 'workspace': str(cwd)}}


def main(tool=None):
    sys.path.insert(0, str(GIT_HOME))
    import proxy as legacy
    tool = tool or sys.argv[1]
    args = json.load(sys.stdin)['inputs']['arguments']
    try:
        if tool == 'git.mcp.tools':
            out = {'ok': True, 'result': {'tools': TOOLS}}
        elif tool == 'git.mcp.call':
            if args.get('tool') == 'create_pull_request':
                receipt = pull_request(args['arguments'])
            elif args.get('tool') == 'inspect_source':
                receipt = source_inspection.inspect_source(args['arguments'], GIT_HOME / 'source-inspection')
            else:
                raise ValueError('Unknown GitHub tool')
            out = {'ok': True, 'result': {'isError': False, 'structuredContent': receipt,
                   'content': [{'type': 'text', 'text': json.dumps(receipt)}]}}
        else:
            out = git_cli(legacy, tool, args)
    except (OSError, RuntimeError, ValueError, KeyError, http.client.HTTPException) as exc:
        out = {'ok': False, 'result': {'isError': True, 'error': str(exc)}}
    print(json.dumps(legacy.compact(out)))


def bind_proxy(namespace):
    import workflow_client
    original = namespace['adapter']
    namespace['adapter'] = lambda tool: original(tool) if tool.startswith('git.gitlab.') else main(tool)
    namespace['compact'] = workflow_client.compact


def bind_agent_tools(namespace):
    import workflow_client
    old_status = namespace['git_status']
    descriptions = {
        'git_tools': 'Discover GitHub pull request tools and native Git capabilities through Biome.',
        'git_start': 'Start a Git or GitHub operation and retain its operation ID for git_status.',
    }
    for tool in namespace.get('TOOLS', []):
        if tool.get('name') in descriptions:
            tool['description'] = descriptions[tool['name']]
    def git_tools(args):
        return {'mcp_tools': [dict(t, contract='git.mcp.call:1') for t in TOOLS],
                'native_git': workflow_client.GIT_CONTRACTS,
                'invoke': 'Use git_start({contract,arguments}) and git_status({operation}). For git.mcp.call:1 pass tool and arguments.'}
    namespace.update(git_tools=git_tools, git_start=lambda args: workflow_client.start('git', args),
                     git_status=lambda args: workflow_client.status('git', args['operation']) if args['operation'].startswith('coding-git-') else old_status(args))


if __name__ == '__main__':
    main()
