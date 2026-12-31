"""Exercise the same replica upload over pinned TLS and over the relay fallback."""
import argparse
import asyncio
import hashlib
import json
import pathlib
from collections import Counter

from biomerte import checkpoint_peer
from biomerte.runtime_metrics import metrics
from replica import Replica


async def check():
    site = Replica()
    try:
        await site.setup_cluster(use_lan=True)
        owner, standby = site.helpers['mac'], site.helpers['pi']
        target = {'worker_id':'pi','worker_incarnation':'pi-1'}
        # Resolve the same link registry used by publication, including its pin.
        await owner.status()
        assert ('pi','pi-1') in owner.lan_peers
        site.measuring = True
        results = []
        for route in ('lan', 'fallback'):
            if route=='fallback':
                await site.lan_runners['pi'].cleanup()
            blocks = {}
            for i in range(50):
                data = f'{route}-block-{i}'.encode()
                digest = hashlib.sha256(data).hexdigest()
                owner.store.chunks.put(data, digest)
                blocks[digest] = len(data)
            before_lan, before_gateway = Counter(site.lan_paths), Counter(site.paths)
            await checkpoint_peer.replicate(owner, target, site.binding, blocks, metrics)
            assert not standby.store.chunks.missing(blocks)
            lan = site.lan_paths-before_lan
            relay = {k:v for k,v in (site.paths-before_gateway).items() if 'chunk-' in k}
            lan_calls, relay_calls = sum(lan.values()), sum(relay.values())
            assert (lan_calls,relay_calls) == ((2,0) if route=='lan' else (0,2)), (lan,relay)
            results.append(dict(route=route, distinct_verified_blocks=50, lan_requests=dict(lan),
                                relay_requests=relay))
        return dict(format='managed-checkpoint-batch/1', results=results)
    finally:
        await site.cleanup()
        if hasattr(site,'daemon'):
            await site.daemon.execution.close()
        site.directory.cleanup()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=pathlib.Path,required=True)
    args=parser.parse_args()
    Replica.setUpClass()
    try:
        report=asyncio.run(check())
        args.out.write_text(json.dumps(report,indent=2)+'\n')
    finally:
        Replica.tearDownClass()
