"""Switch the existing Mac Git and workspace adapters to the GitHub backend."""
import ast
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


if __name__ == '__main__':
    install()
