"""Measure twenty explicitly fresh signed reads against five delayed physical-sensor stand-ins."""
import argparse
import asyncio
from collections import Counter
import json
import pathlib
import os
import time
import uuid
import sys
import socket
import secrets
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'providers/robot-vision'))
from fresh_provider import ProviderSamples
from biomerte import controller_lan

from biomerte.identity import fingerprint, generate, verify
from biomerte.store import uid, digest, encode
from replica import Replica
from telemetry import provider_envelope


async def numeric_relay(site, program, config, env, lease):
    """Exercise exact Python numbers through real TLS and the shipped Worker in both directions."""
    token = secrets.token_urlsafe(32)
    settings = dict(config, relayToken=token, tlsCert=str(site.cert), tlsKey=str(site.tls_key))
    worker = await asyncio.create_subprocess_exec('node', str(program), '--relay-server', env=env,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    worker.stdin.write(json.dumps(settings).encode())
    await worker.stdin.drain()
    worker.stdin.close()
    async def send(path, body, headers=None):
        async with site.client.post(origin+path, data=encode(body).encode(),
                    headers={'content-type':'application/json', **(headers or {})}) as response:
            return response.status, await response.json()
    try:
        line = await asyncio.wait_for(worker.stdout.readline(),5)
        if not line:
            raise RuntimeError((await worker.stderr.read()).decode())
        origin = 'https://127.0.0.1:' + str(int(line))
        args = dict(lease=lease['id'],generation=lease['generation'],not_before_ms=time.time_ns()//1_000_000)
        rpc = dict(jsonrpc='2.0', method='tools/call', id=uid(), params=dict(name='biome_sensor_read',arguments=args))
        consumer = asyncio.create_task(send('/api/mcp',rpc,{'authorization':'Bearer '+token}))
        try:
            async with asyncio.timeout(2):
                while not site.daemon.fresh_samples.requests:
                    await asyncio.sleep(.001)
            machine = config['machineActors'][lease['provider']]
            scope = {k:lease[k] for k in ('provider','contract','resource')}
            status, challenge = await send('/v1/call',provider_envelope(site,machine,'provider.read.wait',scope))
            assert status == 200, (status,challenge)
            args = {k:v for k,v in challenge['result'].items() if k!='issued_at_ms'}
            args.update(observed_at_ms=time.time_ns()//1_000_000,source_id='numeric:boot:1',
                        result={'result':{'unit':1.0,'signed_zero':-0.0,'precision':1e-7}})
            signed = provider_envelope(site,machine,'provider.read.sample',args)
            modified = json.loads(encode(signed))
            modified['arguments']['result']['result']['unit'] = 1
            # Equivalent JS numeric value, different signed Python token.
            rejected, failure = await send('/v1/call',modified)
            assert rejected == 400 and 'OpenSSL operation failed' in str(failure), (rejected,failure)
            status, acknowledgement = await send('/v1/call',signed)
            assert status == 200 and acknowledgement['result']['accepted']
            status, answer = await consumer
            assert status == 200 and not answer['result'].get('isError'), answer
            decoded = json.loads(answer['result']['content'][0]['text'])
            raw = decoded['signed_payload']
            original = {k:v for k,v in signed.items() if k!='auth'}
            assert raw.encode('utf-8') == encode(original).encode('utf-8')
            assert decoded['sample']['auth'] == signed['auth']
            assert json.loads(raw) == {k:v for k,v in decoded['sample'].items() if k!='auth'}
            verify(config['machinePublic'][machine],signed['auth']['signature'],json.loads(raw))
            return {'signed_body_exact': True, 'altered_numeric_token_http_status': rejected,
                    'verified_both_routes': ['/v1/call','/api/mcp']}
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
    finally:
        if worker.returncode is None:
            worker.terminate()
        await worker.wait()


async def run(with_mcp=False):
    site = Replica()
    providers, leases = [], []
    captures, relayed = Counter(), Counter()
    sensor_runner = None
    site.sensor_keys = {}
    machine_actors, public_keys = {}, {}
    try:
        await site.setup_cluster()
        with socket.socket() as port_picker:
            port_picker.bind(('127.0.0.1',0))
            private_url='https://127.0.0.1:'+str(port_picker.getsockname()[1])
        site.daemon.config['controller_read_lan'] = dict(url=private_url, cert_file=str(site.cert), key_file=str(site.tls_key))
        sensor_runner = await controller_lan.start(site.daemon)
        loop=asyncio.get_running_loop()
        url = site.origin + '/api/controller-runtimes/' + site.identity['node'] + '/call'
        for index in range(5):
            name = 'fresh-' + str(index)
            contract = ('robot.vision.status:1', 'robot.ahrs.status:1')[index % 2]
            signing_key = str(site.root / (name + '.key'))
            public = generate(signing_key)
            actor = digest(['provider', name])
            machine = machine_actors[actor] = fingerprint(public)
            site.sensor_keys[machine] = signing_key
            public_keys[machine] = public
            site.daemon.app.call('cap.offer', dict(contract=contract, provider=actor, resource=name, capacity=1,
                                 lease_class='persistent', configuration=dict(write=False, fresh_samples=True)),
                                 uuid.uuid4().hex)
            site.daemon.app.call('peer.bind_provider_key',dict(public_key=public,provider=actor,
                                  resources=[name],contracts=[contract]),uid())
            lease = site.daemon.authority.call(site.signed('cap.acquire', dict(task=name, resource=name,
                                                 contract=contract), consumer=True), False)
            site.daemon.authority.call(provider_envelope(site, machine, 'cap.fenced', dict(provider=actor,
                                                lease=lease['id'], generation=lease['generation'])), False)
            leases.append(lease)
            def call(operation, arguments, machine=machine):
                relayed[operation] += 1
                msg = provider_envelope(site, machine, operation, arguments)
                code, body = asyncio.run_coroutine_threadsafe(site.post(url,msg),loop).result(10)
                if code != 200:
                    raise RuntimeError((code,body))
                return body['result']
            def measure(operation, inputs, name=name):
                if inputs != {}:
                    raise AssertionError('Unexpected local sensor inputs')
                time.sleep(.1)
                captures[name] += 1
                now = time.monotonic()
                sequence = captures[name]
                if operation == 'robot.vision.snapshot':
                    return {'snapshot':{'frame':{'frame_id':f'{name}:{sequence}','sequence':sequence,
                            'capture_host_monotonic_interval_s':[now-.001,now], 'sensor_packet':{
                            'receiver_id':name,'boot_id':'fixture','capture_monotonic_us':sequence}}}}
                return {'snapshot':{'fresh':True,'sensors':{'attitude':{'valid':True, 'effective_age_ms':0.,
                        'data':{'receiver_id':name,'boot_id':'fixture','observed_monotonic_us':sequence,
                                'quaternion_wxyz':[1.0,-0.0,1e-7,0.0],'report_sequence':sequence}}}}}
            def relay(target, envelope):
                assert target == site.origin + '/v1/call'
                relayed[envelope['operation']] += 1
                code, body = asyncio.run_coroutine_threadsafe(site.post(url,envelope),loop).result(10)
                if code != 200:
                    raise RuntimeError((code,body))
                return body
            remote=SimpleNamespace(node=actor,call=call,gateway=SimpleNamespace(ORIGIN=site.origin, request=relay,
                machine_identity=lambda provider,identity=(site.daemon.app.site,machine,signing_key):identity))
            responder=ProviderSamples(remote, SimpleNamespace(query=measure), name, (contract,))
            providers.append(responder)
            poll=await asyncio.to_thread(call,'provider.poll',dict(provider=actor))
            responder.update(poll)
        await site.daemon.publish()
        async def registered():
            async with asyncio.timeout(3):
                while len(getattr(getattr(site.daemon, 'fresh_samples', None), 'waiting', {})) < len(providers):
                    await asyncio.sleep(.001)
        async def wave(count, resource_count=5):
            await registered()
            minimum = time.time_ns() // 1_000_000
            frames = [site.signed('cap.read', dict(lease=leases[i%resource_count]['id'], generation=leases[i%resource_count]['generation'],
                                                not_before_ms=minimum), consumer=True) for i in range(count)]
            previous = captures.copy()
            start = time.monotonic()
            replies = await asyncio.gather(*(site.post(url, frame) for frame in frames))
            elapsed = round((time.monotonic()-start)*1000,3)
            for i,(code,body) in enumerate(replies):
                if code != 200:
                    raise AssertionError((code, body, dict(relayed)))
                sample = body['result']['sample']
                rec = sample['arguments']
                lease=leases[i%resource_count]
                assert rec['lease'] == lease['id'] and rec['generation'] == lease['generation']
                assert sample['auth']['actor'] == machine_actors[lease['provider']] and rec['observed_at_ms'] >= minimum
                projection = rec['result']['result']
                measured = projection.get('camera',projection.get('attitude'))
                assert measured['receiver_id'] == lease['resource']
                assert measured.get('sequence',measured.get('report_sequence')) == previous[lease['resource']] + 1
            observed = captures-previous
            assert sum(observed.values()) == min(count,resource_count)
            return dict(elapsed_ms=elapsed, callers=count, new_captures=sum(observed.values()))
        results = []
        for _ in range(3):
            solo, fleet = await wave(1), await wave(20)
            results.append(dict(solo=solo, fleet=fleet, ratio=round(fleet['elapsed_ms']/solo['elapsed_ms'],3)))
        same_lease = await wave(20, resource_count=1)
        if not with_mcp:
            return dict(native=results, same_lease=same_lease)
        await registered()
        legacy_actor = leases[0]['provider']
        legacy_args = dict(provider=legacy_actor, resource='legacy-read', contract='robot.vision.status:1')
        site.daemon.app.call('cap.offer',dict(legacy_args, lease_class='persistent',
                             configuration={'write':False}),uid())
        legacy = site.daemon.authority.call(site.signed('cap.acquire',dict(task='legacy',resource='legacy-read',
                                           contract=legacy_args['contract']),consumer=True),False)
        site.daemon.authority.call(provider_envelope(site,machine_actors[legacy_actor],'cap.fenced',dict(provider=legacy_actor,
                                   lease=legacy['id'],generation=legacy['generation'])),False)
        program = pathlib.Path(__file__).with_name('fresh_mcp.mjs')
        env = dict(os.environ, NODE_EXTRA_CA_CERTS=str(site.cert))
        node = await asyncio.create_subprocess_exec('node',str(program),env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        config = dict(site=site.daemon.app.site, origin=site.origin, ephemeralKey=site.consumer_key, leases=leases, legacy=legacy, machineActors=machine_actors, machinePublic=public_keys,
            declaration=dict(service_id='load-controller', authority=site.identity['node'],
                             controller_aliases=['1'*64,'2'*64], operator_actor=site.consumer_actor))
        out, err = await node.communicate(json.dumps(config).encode())
        if node.returncode:
            raise RuntimeError(err.decode())
        # Cross one complete idle private-wait renewal across all five providers.
        idle_before = relayed.copy()
        await asyncio.sleep(8.1)
        if relayed != idle_before:
            raise AssertionError('The private route made an idle gateway request')
        if set(relayed) != {'provider.poll'}:
            raise AssertionError('LAN sampling sent a provider sensor RPC through the cloud relay')
        for provider in providers:
            provider.stop()
        async with asyncio.timeout(2):
            while site.daemon.fresh_samples.waiting:
                await asyncio.sleep(.001)
        numeric = await numeric_relay(site, program, config, env, leases[1])
        return dict(native=results, same_lease=same_lease, mcp=json.loads(out), numeric_roundtrip=numeric,
                    initial_existing_provider_polls=relayed['provider.poll'],
                    idle_observation_s=8.1, hosted_idle_sensor_calls=0, hosted_idle_sensor_waits=0)
    finally:
        for provider in providers:
            provider.stop()
        if sensor_runner:
            await sensor_runner.cleanup()
        execution = getattr(getattr(site, 'daemon', None), 'execution', None)
        await site.cleanup()
        if execution is not None:
            await execution.close()
        site.directory.cleanup()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=pathlib.Path, required=True)
    parser.add_argument('--mcp', action='store_true')
    opts = parser.parse_args()
    Replica.setUpClass()
    try:
        opts.out.write_text(json.dumps(asyncio.run(run(opts.mcp)), indent=2)+'\n')
    finally:
        Replica.tearDownClass()
