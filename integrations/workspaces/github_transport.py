"""Authenticated Git smart HTTP for one repository during one provider operation."""
import base64
import contextlib
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import threading


def project_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', value):
        raise ValueError('Expected a GitHub owner/repository')
    if value.split('/')[1] in ('.', '..'):
        raise ValueError('Invalid GitHub repository name')
    return value


def source_url(project):
    return 'https://github.com/' + project_name(project) + '.git'


def host_token():
    """Resolve the provider credential at use time so rotations reach running workers."""
    dedicated = os.environ.get('BIOME_GITHUB_TOKEN_FILE')
    origin = os.environ.get('BIOME_GIT_CONFIG_URL')
    binding = Path(__file__).with_name('github-config-source.json')
    if origin is not None or binding.exists():
        # The standalone installer places the client next to this module.
        if Path(__file__).with_name('configuration_client.py').is_file():
            from configuration_client import ConfigurationClient
        else:
            from biomerte.configuration_client import ConfigurationClient
        if origin is not None:
            key_file = os.environ.get('BIOME_GIT_CONFIG_KEY_FILE')
            ca_file = os.environ.get('BIOME_GIT_CONFIG_CA_FILE')
        else:
            try:
                config = json.loads(binding.read_bytes())
                origin, key_file, ca_file = config['url'], config['key_file'], config.get('ca_file')
            except (AttributeError, KeyError, TypeError, ValueError, OSError):
                raise RuntimeError('Invalid configuration bootstrap for the Git provider') from None
        if not key_file:
            raise RuntimeError('Configure a namespace read key for the Git provider')
        client = ConfigurationClient(origin, key_file=key_file, ca_file=ca_file)
        record = client.get('git.mcp.call:1', 'github_token')
        if record.get('visibility') != 'protected' or not isinstance(record.get('value'), str):
            raise RuntimeError('Expected a protected GitHub credential')
        token = record['value'].strip()
    elif dedicated:
        token = Path(dedicated).read_text().strip()
    else:
        config = Path.home() / '.local/share/biomerte-registry/config.json'
        try:
            auth = json.loads(config.read_text())['auths']['ghcr.io']['auth']
            _, separator, token = base64.b64decode(auth, validate=True).decode().partition(':')
            if not separator:
                raise ValueError('Missing password')
        except (KeyError, ValueError, OSError):
            raise RuntimeError('Configure a GitHub credential for the Biome Git provider') from None
    if not token or any(c.isspace() for c in token):
        raise RuntimeError('Invalid GitHub credential')
    return token


def request_body(stream, headers):
    if headers.get('Transfer-Encoding', '').lower() == 'chunked':
        while True:
            line = stream.readline(128)
            if not line.endswith(b'\r\n'):
                raise ValueError('Invalid HTTP chunk size')
            size = int(line.partition(b';')[0].strip(), 16)
            if size <= 0:
                if size or stream.readline(8192) != b'\r\n':
                    raise ValueError('Invalid final HTTP chunk')
                return
            yield from read_bytes(stream, size)
            if stream.read(2) != b'\r\n':
                raise ValueError('Invalid HTTP chunk end')
    else:
        yield from read_bytes(stream, int(headers.get('Content-Length', 0)))


def read_bytes(stream, remaining):
    while remaining > 0:
        chunk = stream.read(min(remaining, 65536))
        if not chunk:
            raise ValueError('Truncated Git request')
        remaining -= len(chunk)
        yield chunk


class GitRequest(http.server.BaseHTTPRequestHandler):
    # Only Git smart HTTP verbs are forwarded. Never echo paths, auth or upstream errors.
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.forward('GET')

    def do_POST(self):
        self.forward('POST')

    def forward(self, method):
        prefix = self.server.prefix
        suffixes = ('/info/refs?service=git-upload-pack', '/info/refs?service=git-receive-pack') if method == 'GET' else ('/git-upload-pack', '/git-receive-pack')
        if not self.path.startswith(prefix) or self.path[len(prefix):] not in suffixes:
            self.send_error(404)
            return
        suffix = self.path[len(prefix):]
        headers = {key: self.headers[key] for key in ('Content-Type', 'Content-Length', 'Content-Encoding', 'Git-Protocol', 'Accept') if key in self.headers}
        headers['Authorization'] = self.server.authorization
        headers['User-Agent'] = 'git/BiomeRTE'
        upstream = http.client.HTTPSConnection('github.com', timeout=120)
        started = False
        try:
            body = request_body(self.rfile, self.headers) if method == 'POST' else None
            upstream.request(method, self.server.repo_path + suffix, body=body, headers=headers,
                             encode_chunked=body is not None and 'Content-Length' not in headers)
            response = upstream.getresponse()
            if response.status != 200:
                self.send_error(response.status if 400 <= response.status <= 599 else 502)
                return
            self.send_response(200)
            for key in ('Content-Type', 'Content-Length', 'Cache-Control', 'Content-Encoding'):
                if response.getheader(key):
                    self.send_header(key, response.getheader(key))
            self.end_headers()
            started = True
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (OSError, ValueError, http.client.HTTPException):
            if not started:
                self.send_error(502)
        finally:
            upstream.close()


def public_output(raw, options):
    text = raw.decode(errors='replace')
    for option in options:
        if option.startswith('url.http://') and '.insteadOf=https://github.com/' in option:
            bridge, source = option[4:].split('.insteadOf=', 1)
            return text.replace(bridge, source)
    return text


@contextlib.contextmanager
def git_config(project, container=False):
    url = source_url(project)
    repo = '/' + project + '.git'
    # Docker Desktop forwards host.docker.internal to Mac loopback. Nothing is
    # published on the LAN. The short-lived URL cannot be reused after this call.
    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), GitRequest) as server:
        server.repo_path = repo
        server.prefix = '/' + secrets.token_hex(24) + repo
        server.authorization = 'Basic ' + base64.b64encode(('x-access-token:' + host_token()).encode()).decode()
        host = 'host.docker.internal' if container else '127.0.0.1'
        local = 'http://%s:%d%s' % (host, server.server_port, server.prefix)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            yield ['-c', 'credential.helper=', '-c', 'url.' + local + '.insteadOf=' + url,
                   '-c', 'url.' + local + '.insteadOf=' + url.removesuffix('.git'),
                   '-c', 'http.followRedirects=false', '-c', 'user.name=Biome Agent',
                   '-c', 'user.email=biome-agent@biome.local']
        finally:
            server.shutdown()
            thread.join()
