"""Serve the Room owner view through the existing BiomeRTE stream gateway."""
import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path.home()/'.local/share/biome-room'
HOME = ROOT/'away'
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(ROOT/'current/providers/room-resident'))
import lan

SEEN = {}


def config():
    path = HOME/'config.json'
    if path.is_symlink() or path.stat().st_mode & 0o077 or HOME.stat().st_mode & 0o077:
        raise ValueError('Private configuration permissions required')
    value = json.loads(path.read_bytes())
    if not re.fullmatch(r'https://[a-z0-9.-]+\.herokuapp\.com',value['gateway']):
        raise ValueError('Unexpected gateway')
    return value


def unpack(envelope, secret, now):
    payload=envelope['payload']
    tag=hmac.new(secret,b'request:'+payload.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(tag,envelope['tag']):
        raise PermissionError('Bad signature')
    packet=json.loads(payload)
    stamp, identifier = packet['ts'], packet['id']
    if not isinstance(stamp,int) or abs(now-stamp)>60000 or not re.fullmatch('[a-f0-9-]{36}',identifier):
        raise PermissionError('Expired request')
    while SEEN and next(iter(SEEN.values()))<now-125000:
        SEEN.pop(next(iter(SEEN)))
    if identifier in SEEN or len(SEEN)>=8192:
        raise PermissionError('Repeated request')
    path,verb=packet['path'],packet['method']
    route=lan.owner_route(verb,path)
    if route not in ('owner','static'):
        raise PermissionError('Not an owner route')
    body=base64.b64decode(packet['body'],validate=True)
    if (verb=='GET' and body) or (verb=='POST' and not 0<len(body)<=(131072 if path=='/api/personality-instructions' else 65536 if path=='/api/style' or path.startswith('/api/training/chunk/') else 16384)):
        raise ValueError('Invalid body size')
    SEEN[identifier]=now
    return path,verb,route,body


class Rejected:
    headers={}
    def __init__(self,status):
        self.status=status
        self.content=self
    async def iter_chunked(self,n):
        yield b''


def handler(secret):
    @asynccontextmanager
    async def serve(packet,session):
        try:
            path,method,route,body=unpack(packet,secret,int(time.time()*1000))
        except PermissionError:
            yield Rejected(403)
            return
        except (ValueError,TypeError,KeyError,AttributeError):
            yield Rejected(400)
            return
        headers={}
        if route=='owner':
            headers['Authorization']=lan.check_key(lan.DATA).decode('ascii')
        if method=='POST':
            headers['Content-Type']='application/json'
        async with session.request(method,'http://127.0.0.1:18765'+path,
                                   data=body or None,headers=headers,allow_redirects=False) as response:
            yield response if response.status==200 else Rejected(
                response.status if response.status in (400,401,403,404,409,429,503) else 502)
    return serve


if __name__=='__main__':
    from biomerte.room_transport import RoomOutbound
    os.umask(0o077)
    cfg=config()
    asyncio.run(RoomOutbound(cfg['gateway'],cfg['link'],handler(bytes.fromhex(cfg['key']))).run())
