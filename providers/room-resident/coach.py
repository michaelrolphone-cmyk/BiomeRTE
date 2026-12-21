"""Local text-only client for the Room routine coach."""
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import sys

DATA=Path.home()/'.local/share/biome-room/data'

def exchange(data=DATA,port=18765,*,delivery=None,text=None):
    key=(data/'coach.token').read_text().strip()
    client=HTTPConnection('127.0.0.1',port,timeout=12)
    try:
        body=None if delivery is None else json.dumps({'id':delivery,'text':text}).encode()
        client.request('GET' if body is None else 'POST','/api/coach/thread',body,
                       {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        res=client.getresponse()
        if res.status!=200:
            raise RuntimeError('Room coach endpoint returned HTTP '+str(res.status))
        result=json.loads(res.read())
        if delivery is not None and result.get('sender')!='coach':
            raise RuntimeError('Coach delivery unconfirmed')
        return result
    finally:
        client.close()

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('command',choices=('read','send'))
    cli.add_argument('--id',help='Stable delivery ID for retries. Read the message from standard input.')
    args=cli.parse_args()
    if (args.command=='send')!=bool(args.id):
        cli.error('Use --id only with send. It is required for delivery.')
    try:
        result=exchange(delivery=args.id,text=sys.stdin.read(2002).removesuffix('\n') if args.id else None)
    except (OSError,ValueError,RuntimeError) as exc:
        sys.exit(str(exc))
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    main()
