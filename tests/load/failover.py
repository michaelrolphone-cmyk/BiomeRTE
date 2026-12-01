"""Kill the current managed runtime and promote the standby from its own durable store."""
import argparse
import asyncio
import json
import pathlib
import time
import uuid

from replica import Replica, SERVICE


async def check():
    site = Replica()
    async def request(op, args, expected=(200,)):
        status, result, metrics = await site.call_measured(op, args, uuid.uuid4().hex)
        if status not in expected:
            raise AssertionError((op, status, metrics))
        return status, result
    try:
        await site.setup_cluster()
        await request('knowledge.put', {'key':'retained','body':{'value':1}})
        _, lease = await request('cap.acquire', dict(task='held-then-released',resource='load.0',
                                                     contract='core.echo:1',enqueue=False))
        _, released = await request('cap.release', {'lease':lease['id'], 'generation':lease['generation']})
        released_at = time.monotonic()
        await request('knowledge.put', {'key':'last-window','body':{'value':2}})
        local_at = time.monotonic()
        await asyncio.sleep(1)
        loss_at = time.monotonic()
        # Fail both processes on the owner. Its on-disk data remains unreachable.
        await site.stop_authority('mac')
        await site.daemon.execution.close()
        owner_task = site.helper_tasks['mac']
        owner_task.cancel()
        await asyncio.gather(owner_task, return_exceptions=True)
        await site.eventually(lambda: ('mac', SERVICE) not in site.workers.links, 'owner helper still online')
        # Continue the surviving supervisor's 1 Hz heartbeats on elapsed
        # wall time. Keep the real lease and worker deadlines intact.
        previous = loss_at
        async with asyncio.timeout(100):
            while True:
                now = time.monotonic()
                site.clock.advance(now-previous)
                previous = now
                grants = site.heartbeat('pi')['assignments']
                if grants:
                    grant = grants[0]
                    break
                await asyncio.sleep(1)
        detected_at = time.monotonic()
        await site.promote('pi',grant)
        recovery = time.monotonic()-loss_at
        _, rows = await request('cap.leases',{'task':'held-then-released'})
        assert len(rows)==1 and rows[0]['state']=='released' and rows[0]['generation']==released['generation']
        await request('knowledge.get', {'key':'retained'})
        last_status, _ = await request('knowledge.get', {'key':'last-window'}, expected=(200, 404))
        return dict(format='managed-failover/1', owner_loss_after_release_s=loss_at-released_at,
                    owner_loss_after_local_commit_s=loss_at-local_at,
                    standby_lease_state=rows[0]['state'], standby_generation=rows[0]['generation'],
                    retained_local_write=True, last_window_write_recovered=last_status==200,
                    failure_detection_elapsed_s=round(detected_at-loss_at,3), recovery_elapsed_wall_s=round(recovery,3),
                    route='signed managed runtime over TLS; standby SQLite and in-process gateway high water; owner helper and authority stopped')
    finally:
        await site.cleanup()
        if hasattr(site,'daemon') and site.daemon is not site.daemons.get('mac'):
            await site.daemon.execution.close()
        site.directory.cleanup()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=pathlib.Path,required=True)
    args=p.parse_args()
    Replica.setUpClass()
    try:
        report=asyncio.run(check())
        args.out.write_text(json.dumps(report,indent=2)+'\n')
    finally:
        Replica.tearDownClass()
