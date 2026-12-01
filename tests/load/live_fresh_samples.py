"""Qualify already enabled fresh camera/BNO observations via the enrolled Mac OAuth client."""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import time
import uuid

import aiohttp
from biomerte.identity import fingerprint, verify
from biomerte.store import encode


def uid():
    return uuid.uuid4().hex


def clock_ms():
    return time.time_ns() // 1_000_000


def save(path, report):
    temporary = path.with_suffix('.partial')
    temporary.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    temporary.replace(path)


class Site:
    def __init__(self, gateway, token, session, transport):
        self.gateway, self.token = gateway, token
        self.session, self.transport = session, transport

    async def rpc(self, method, params, request_id):
        rpc = dict(jsonrpc='2.0', id=request_id, method=method, params=params)
        auth = {'authorization': 'Bearer ' + self.token}
        try:
            if self.transport == 'installed':
                response = await asyncio.to_thread(self.gateway.request, self.gateway.RESOURCE, rpc, False, auth)
            else:
                async with self.session.post(self.gateway.RESOURCE, json=rpc, headers=auth, allow_redirects=False) as http:
                    if http.status != 200:
                        return http.status, {'error': 'http_transport'}
                    response = await http.json()
            if response.get('id') != request_id or 'result' not in response:
                return 502, {'error':'unexpected_rpc_response'}
            result = response['result']
            if result.get('isError'):
                structured = result.get('structuredContent') or {}
                message = str((result.get('content') or [{}])[0].get('text','')).lower()
                reasons = ('fresh sample did not arrive', 'ownership', 'generation', 'bound', 'reservation',
                           'freshness', 'busy', 'capacity', 'witness', 'audited action', 'expired', 'unavailable')
                reason = next((reason for reason in reasons if reason in message), 'site_error')
                return structured.get('status',409), {'error': reason}
            if 'structuredContent' in result:
                return 200, result['structuredContent']
            if 'content' in result:
                return 200, json.loads(result['content'][0]['text'])
            return 200, result
        except Exception as error:
            return getattr(error,'status',503), {'error': type(error).__name__}

    async def call(self, op, args, rid=None):
        rid = rid or uid()
        return await self.rpc('tools/call', {'name':'biome_invoke','arguments':{
            'operation':op, 'arguments':args, 'realm':'site', 'request_id':rid}}, rid)


def verified(result, lease, public, site_id, cutoff, arrival):
    sample, raw = result['sample'], result['signed_payload']
    assert isinstance(raw, str) and len(raw.encode()) <= 140 * 1024
    actor = sample['auth']['actor']
    body = json.loads(raw)
    # Validate only the enrolled public key chosen for this specific provider.
    assert fingerprint(public) == actor
    assert encode(body) == raw
    verify(public, sample['auth']['signature'], body)
    assert body == {k:v for k,v in sample.items() if k != 'auth'}
    assert (body['realm'],body['site'],body['operation']) == ('site',site_id,'provider.read.sample')
    args = body['arguments']
    assert all(args[k] == lease[k] for k in ('resource','contract','provider','generation'))
    assert args['lease'] == lease['id'] and cutoff <= args['observed_at_ms'] <= arrival
    assert isinstance(args['nonce'],str) and len(args['nonce']) == 32
    value = args['result']['result']
    if lease['contract'] == 'robot.vision.status:1':
        assert value['kind'] == 'camera_capture'
        projection = value['camera']
        tick = projection['capture_monotonic_us']
        assert projection['frame_id'] and projection['width'] > 0 and projection['height'] > 0
    else:
        assert value['kind'] == 'attitude_report'
        projection = value['attitude']
        tick = projection['observed_monotonic_us']
        q = projection['quaternion_wxyz']
        assert len(q)==4 and all(math.isfinite(v) for v in q) and abs(sum(x*x for x in q)-1) < .02
    assert isinstance(tick,int) and tick > 0
    assert args['source_id'] == f"{projection['receiver_id']}:{projection['boot_id']}:{tick}"
    return {'kind':value['kind'],'tick_us':tick, 'observed_at_ms':args['observed_at_ms'],
            'capture_id':hashlib.sha256(args['source_id'].encode()).hexdigest()[:16],
            'device_boot':hashlib.sha256(projection['boot_id'].encode()).hexdigest()[:12],
            'nonce_id':hashlib.sha256(args['nonce'].encode()).hexdigest()[:12]}


async def run(site, targets, bundle, expected, output):
    if not __debug__:
        raise ValueError('Qualification requires assertions enabled')
    report = {'format':'qualified-live-fresh-sensor/1','started_at_ms':clock_ms(),
              'timing':'client send to complete response, excludes offline public-key verification',
              'first_burst':'first 20 on a newly held lease, before this probe has requested any sample; transport and provider may already be active. Its matched solo follows the burst.',
              'transport':site.transport,'expected_commit':expected,'offers':{},'acquires':{},
              'waves':[],'releases':{},'targets':{k:v['resource'] for k,v in targets.items()}}
    save(output, report)
    code, listing = await site.rpc('tools/list',{},uid())
    report['tool_list_status'] = code
    exported = 'biome_sensor_read' in [v['name'] for v in listing.get('tools',[])]
    report['dedicated_tool_exported'] = exported
    if code != 200 or not (exported or getattr(site,'same_native_operation',False)):
        report['blocked'] = 'sensor_tool_unavailable'
        save(output, report)
        return report
    status, info = await site.call('system.info',{})
    commit = (info.get('release') or {}).get('commit')
    report['controller_commit'] = commit
    if status != 200 or not isinstance(commit,str) or not commit.startswith(expected):
        report['blocked'] = 'controller_provenance_mismatch'
        save(output, report)
        return report

    async def own(task, contract, resource):
        status, rows = await site.call('cap.lease.list',{})
        if status != 200 or not isinstance(rows,list):
            return False,None
        return True,next((r for r in rows if (r.get('task'),r.get('contract'),r.get('resource'))==
                          (task,contract,resource)),None)

    async def acquire(name, spec, contract, tasks, leases):
        target = spec['resource']
        task = tasks[name] = 'fresh-qual-' + uid()
        record = report['acquires'][name] = {'state':'requesting','task':task}
        save(output,report)
        status, row = await site.call('cap.acquire',dict(task=task,contract=contract,resource=target,enqueue=False,
            placement={'provider':spec['provider']}),task+'-acquire')
        record['status'] = status
        if status not in (200,202):
            record['error']=row.get('error','unavailable')
        for attempt in range(24):
            if (row and (row.get('task'),row.get('contract'),row.get('resource')) == (task,contract,target)
                    and isinstance(row.get('id'),str)):
                leases[name]=row
                record.update(state=row.get('state'),lease=row['id'],generation=row.get('generation'))
                save(output,report)
                if row.get('state') in ('bound','released'):
                    return
            if status in (403,409,429) and attempt == 0:
                return
            await asyncio.sleep(.5)
            _, row = await own(task,contract,target)
        record.setdefault('state','unconfirmed')

    async def release(name, task, contract, resource, acquired):
        rid = task + '-release'
        active = acquired
        for attempt in range(4):
            known = False
            if not active:
                known, active = await own(task,contract,resource)
            if known and not active:
                report['releases'][name] = 'absent_from_actor_list'
                return
            if active and active.get('state') == 'released':
                report['releases'][name] = 'released'
                return
            if active and active.get('id'):
                status, result = await site.call('cap.release',dict(lease=active['id'],generation=active['generation']),rid)
                if status in (200,202) and result.get('id') == active['id'] and result.get('state')=='released':
                    report['releases'][name] = 'released'
                    return
            active = None
            await asyncio.sleep(attempt+1)
        report['releases'][name] = 'unconfirmed'

    tick_floor = {}
    async def wave(label, names, leases, expected_keys, contract):
        async def read(name, cutoff):
            row = leases[name]
            started=time.monotonic()
            rid = uid()
            status, result = await site.rpc('tools/call', {'name':'biome_sensor_read','arguments':{
                'lease':row['id'],'generation':row['generation'],'not_before_ms':cutoff}},rid)
            arrival = clock_ms()
            measured = getattr(site,'timings',{}).pop(rid,None)
            elapsed = round((time.monotonic()-started)*1000,3)
            if measured:
                elapsed = measured['end'] - measured['start']
                arrival = measured['end']
            return name, status, result, arrival, elapsed, measured
        async def refresh(name):
            held = leases[name]
            code, current = await site.call('cap.lease', {'lease':held['id']})
            exact = (code == 200 and current.get('state') == 'bound' and
                     all(current.get(k) == held.get(k) for k in ('id','task','contract','resource','provider','generation')))
            return name, {'status':code, 'same_bound_lease':exact}
        # The existing command-style vision reservations carry an ordinary idle
        # heartbeat. Refresh once per owned lease, outside the timed read wave.
        heartbeats = dict(await asyncio.gather(*(refresh(name) for name in sorted(set(names)))))
        cutoff, start = clock_ms(),time.monotonic()
        replies=await asyncio.gather(*(read(name,cutoff) for name in names))
        duration=round((time.monotonic()-start)*1000,3)
        records, accepted, counts = [],{},Counter()
        intervals = [r[5] for r in replies if r[5]]
        if len(intervals) == len(replies):
            duration = max(r['end'] for r in intervals) - min(r['start'] for r in intervals)
        for name,status,result,arrival,elapsed,measured in replies:
            requested_cutoff = max(cutoff,(measured or {}).get('not_before_ms',cutoff))
            record = {'target':name,'status':status,'elapsed_ms':elapsed,'not_before_ms':requested_cutoff,
                      'received_at_ms':arrival}
            if measured:
                record['sent_at_ms'] = measured['start']
            if status == 200:
                try:
                    observation=verified(result,leases[name],bundle[expected_keys[name]],info['site'],requested_cutoff,arrival)
                    order = (name,observation['device_boot'])
                    assert observation['tick_us'] > tick_floor.get(order,0)
                    accepted[order] = max(accepted.get(order,0),observation['tick_us'])
                    record.update(observation,verified=True)
                except Exception as error:
                    record.update(verified=False,error='observation_verification_'+type(error).__name__)
            else:
                record['error']=result.get('error','unavailable')
            counts[f"{name}/{record.get('verified',False)}"]+=1
            records.append(record)
        tick_floor.update(accepted)
        report['waves'].append({'scenario':label,'contract':contract,'cutoff_ms':cutoff,'duration_ms':duration,'requested':len(names),'pre_wave_reservations':heartbeats,
             'verified':sum(r.get('verified') is True for r in records),'counts':dict(counts),
             'new_verified_captures':len({r['capture_id'] for r in records if r.get('verified')}),
             'records':records})
        save(output,report)
        return [r['target'] for r in records if r.get('verified')]

    for contract in ('robot.vision.status:1','robot.ahrs.status:1'):
        status, discovered = await site.call('cap.discover',{'contract':contract})
        if status != 200:
            report['offers'][contract]={'discovery_status':status}
            continue
        candidates, keys, tasks, leases = {},{}, {},{}
        for role, spec in targets.items():
            name=role+'-'+contract.split('.')[1]
            offer=next((o for o in discovered.get('offers',[]) if o.get('resource')==spec['resource']
                        and o.get('contract')==contract and o.get('provider')==spec['provider']),{})
            conf=offer.get('configuration') or {}
            eligible=(offer.get('state')=='ready' and conf.get('fresh_samples') is True and
                      (conf.get('write') is False or conf.get('effect_class')=='read'))
            report['offers'][name]={'state':offer.get('state','undiscovered'),'sampling_enabled':eligible}
            if eligible:
                candidates[name]=spec
                keys[name]=spec['key']
        try:
            await asyncio.gather(*(acquire(n,s,contract,tasks,leases) for n,s in candidates.items()))
            active=[n for n,v in leases.items() if v.get('state')=='bound']
            if active:
                # The Spider has independently qualified camera and BNO sources.
                # Keep the initial burst on one untouched lease so an unavailable
                # second robot does not consume half of this comparison.
                first_target = next((name for name in active if name.startswith('spider-')),active[0])
                await wave('first_20_for_contract',[first_target]*20,leases,keys,contract)
                answers=[]
                for name in active:
                    answers.extend(await wave('first_solo',[name],leases,keys,contract))
                if answers:
                    order=[answers[i%len(answers)] for i in range(20)]
                    for _ in range(2):
                        for name in answers:
                            await wave('warm_solo',[name],leases,keys,contract)
                        await wave('warm_20',order,leases,keys,contract)
                    if len(active)>len(answers):
                        await wave('healthy_and_unavailable_parallel', active,leases,keys,contract)
        finally:
            await asyncio.gather(*(release(n,t,contract,candidates[n]['resource'],leases.get(n)) for n,t in tasks.items()))
            save(output,report)
    report['comparisons'] = {}
    for contract in ('robot.vision.status:1','robot.ahrs.status:1'):
        rows = [r for r in report['waves'] if r['contract'] == contract]
        bands = {}
        for scenario, burst in (('first_solo','first_20_for_contract'),('warm_solo','warm_20')):
            solos, bursts, comparisons = {}, [], []
            if scenario == 'first_solo':
                solos = {row['records'][0]['target']:row['duration_ms'] for row in rows
                         if row['scenario']==scenario and row['verified']==1}
            for row in rows:
                if row['scenario'] == scenario and row['verified'] == 1:
                    solos[row['records'][0]['target']] = row['duration_ms']
                if row['scenario'] == burst:
                    bursts.append(row['duration_ms'])
                    targets = {r['target'] for r in row['records']}
                    if row['verified'] == 20 and all(t in solos for t in targets):
                        comparisons.append(round(row['duration_ms']/max(solos[t] for t in targets),3))
            bands[burst] = {'burst_ms':bursts,'ratios_to_slowest_matched_solo':comparisons}
        report['comparisons'][contract] = bands
    report['finished_at_ms']=clock_ms()
    save(output,report)
    return report


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway-home',type=Path,default=Path.home()/'.local/share/biome-mac-terminal')
    parser.add_argument('--targets',type=Path,required=True,help='Map robot name to exact resource and enrolled public fingerprint')
    parser.add_argument('--public-keys',type=Path,required=True,help='SPKI PEMs keyed by SHA256 DER')
    parser.add_argument('--commit',required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if not re.fullmatch('[0-9a-f]{7,40}',args.commit):
        raise ValueError('Expected the named production commit')
    bundle=json.loads(args.public_keys.read_text())
    targets=json.loads(args.targets.read_text())
    for spec in targets.values():
        if fingerprint(bundle[spec['key']])!=spec['key']:
            raise ValueError('Unrecognized enrolled SPKI')
    module=importlib.util.spec_from_file_location('local_qualification_transport',args.gateway_home/'mac_provider.py')
    g=importlib.util.module_from_spec(module)
    module.loader.exec_module(g)
    token=(await asyncio.to_thread(g.credentials))['access_token']
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=32),timeout=aiohttp.ClientTimeout(total=15),
            headers={'user-agent':'BiomeRTE-Mac-Terminal/4.0'}) as session:
        site=Site(g,token,session,'pooled_https')
        code,value=await site.rpc('tools/list',{},uid())
        if code!=200:
            site.transport='installed'
        with ThreadPoolExecutor(max_workers=24,thread_name_prefix='live-fresh-probe') as executor:
            asyncio.get_running_loop().set_default_executor(executor)
            await run(site,targets,bundle,args.commit,args.out)


if __name__=='__main__':
    asyncio.run(main())
