"""Switch the existing Mac Git and workspace adapters to the GitHub backend."""
import argparse
import ast
import hmac
import json
import sys
import os
import subprocess
from pathlib import Path
import tempfile


SRC = Path(__file__).resolve().parent
SHARE = Path.home() / '.local/share'
WORKSPACE = SHARE / 'biome-workspaces'
GIT = SHARE / 'biome-gitlab'


def replace(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        os.fchmod(f.fileno(), path.stat().st_mode & 0o777 if path.exists() else 0o600)
    os.replace(f.name, path)


def bind(path, hook, before_main=False):
    text = path.read_text()
    marker = 'from github_provider import ' + hook
    if marker in text:
        return
    tree = ast.parse(text)
    index = len(text.splitlines(keepends=True))
    if before_main:
        guarded = [n for n in tree.body if isinstance(n, ast.If) and '__name__' in ast.unparse(n.test)]
        if len(guarded) != 1:
            raise RuntimeError('Unrecognized Git provider entry point')
        index = guarded[0].lineno - 1
    lines = text.splitlines(keepends=True)
    lines.insert(index, '\nimport sys\nsys.path.insert(0, ' + repr(str(WORKSPACE)) + ')\n' + marker + '\n' + hook + '(globals())\n')
    updated = ''.join(lines)
    compile(updated, str(path), 'exec')
    replace(path, updated.encode())


def install():
    for path in (GIT / 'proxy.py', GIT / 'agent_tools.py', WORKSPACE / 'provider.py'):
        if not path.is_file():
            raise RuntimeError('Missing existing Biome integration: ' + str(path))
    replace(WORKSPACE / 'configuration_client.py',
            (SRC.parents[1] / 'biomerte/configuration_client.py').read_bytes())
    for name in ('github_transport.py', 'workflow_client.py', 'source_inspection.py', 'github_provider.py', 'manager.py', 'schemas.json'):
        replace(WORKSPACE / name, (SRC / name).read_bytes())
    replace(WORKSPACE / 'workspace_agent_tools.py', (SRC / 'agent_tools.py').read_bytes())
    bind(GIT / 'proxy.py', 'bind_proxy', before_main=True)
    bind(GIT / 'agent_tools.py', 'bind_agent_tools')
    http = SHARE / 'biome-lmstudio/coding_http.mjs'
    if http.is_file():
        old = http.read_text()
        new = old.replace('Discover GitLab MCP tools and native Git capabilities through Biome.',
                          'Discover GitHub pull request tools and native Git capabilities through Biome.')
        if old != new:
            replace(http, new.encode())
            target = 'gui/' + str(os.getuid()) + '/org.biomerte.lmstudio-coding-mcp'
            if subprocess.run(['launchctl', 'print', target], capture_output=True).returncode == 0:
                subprocess.run(['launchctl', 'kickstart', '-k', target], check=True)


def centralize_token(url, writer, reader, ca_file):
    # Import locally on the provider host. Sensitive values never become CLI arguments.
    sys.path.insert(0, str(SRC.parents[1]))
    from biomerte.configuration_client import ConfigurationClient, ConfigurationError
    from github_transport import host_token
    if not (WORKSPACE / 'github_transport.py').is_file():
        raise RuntimeError('Install the GitHub provider before migrating its credential')
    if any(name in os.environ for name in ('BIOME_GIT_CONFIG_URL', 'BIOME_GIT_CONFIG_KEY_FILE')):
        raise RuntimeError('Use either the provider bootstrap or its environment override')
    writer_client = ConfigurationClient(url, key_file=writer, ca_file=ca_file)
    reader_client = ConfigurationClient(url, key_file=reader, ca_file=ca_file)
    namespace, key = 'git.mcp.call:1', 'github_token'
    binding = WORKSPACE / 'github-config-source.json'
    settings = {'url': url, 'key_file': str(reader.resolve())}
    if ca_file:
        settings['ca_file'] = str(ca_file.resolve())
    if binding.exists() and json.loads(binding.read_bytes()) != settings:
        raise RuntimeError('The Git provider already has a different configuration bootstrap')
    if not binding.exists():
        source = host_token()
        try:
            writer_client.put(namespace, key, source, visibility='protected', create_only=True)
        except ConfigurationError as error:
            if error.status != 412:
                raise
        record = reader_client.get(namespace, key)
        if (record.get('visibility') != 'protected' or not isinstance(record.get('value'), str)
                or not hmac.compare_digest(record['value'], source)):
            raise RuntimeError('Existing central Git credential differs from the configured provider')
    else:
        if reader_client.get(namespace, key).get('visibility') != 'protected':
            raise RuntimeError('Missing protected GitHub credential')
    replace(WORKSPACE / 'configuration_client.py', (SRC.parents[1] / 'biomerte/configuration_client.py').read_bytes())
    replace(WORKSPACE / 'github_transport.py', (SRC / 'github_transport.py').read_bytes())
    replace(binding, (json.dumps(settings) + '\n').encode())
    print('Git provider now reads its protected token from ' + namespace)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--configuration-url')
    parser.add_argument('--writer-key-file', type=Path)
    parser.add_argument('--reader-key-file', type=Path)
    parser.add_argument('--ca-file', type=Path)
    args = parser.parse_args()
    if args.configuration_url:
        if not args.writer_key_file or not args.reader_key_file:
            parser.error('Supply both the writer and the Git namespace reader key files')
        centralize_token(args.configuration_url, args.writer_key_file, args.reader_key_file, args.ca_file)
    else:
        if args.writer_key_file or args.reader_key_file or args.ca_file:
            parser.error('Supply a configuration URL to migrate the Git provider')
        install()
