"""Measure independent service transport capacity through registered loopback authorities."""
import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from aiohttp import ClientSession, TCPConnector, web

source = Path(os.environ.get("GATEWAY_SOURCE") or
              Path(__file__).resolve().parents[3] / "BiomeRTE-Heorku-Gateway-Stream").resolve()
sys.path[:0] = [str(source), str(source / "tests")]
from biomerte.service_coordinator import Coordinator, grant_binding
from biomerte.service_transport import ServiceAuthorities
from test_controller_runtime_transport import LOGICAL, MAC, PI, controller_manifest
from test_service_activation import readiness, service_manifest
from test_service_coordinator import Clock, heartbeat


def p95(values):
    return sorted(values)[math.ceil(len(values) * .95) - 1]


async def measure(samples, rounds):
    clock, heads = Clock(), {}
    coordinator = Coordinator("fixture", reserved_authorities=[PI, MAC], clock=clock, max_lease_ttl_s=10,
                              checkpoint_head=heads.get)
    clock.advance(10)
    services = ServiceAuthorities(coordinator, "fixture", rpc_timeout=120)
    specs = [service_manifest(id=name, pending_limit=limit, authority=dict(
                id=char * 64, resources=[name], providers=[actor * 64]))
             for name, char, actor, limit in (("vision", "a", "d", 64), ("relay6ch", "b", "e", 32))]
    specs.append(controller_manifest(id="site-controller", pending_limit=32))
    app = web.Application()
    coordinator.mount(app)
    services.mount(app)
    runner = web.AppRunner(app, access_log=None)
    gates, entered, calls, identities, capacities = {}, {}, Counter(), {}, {}
    async with AsyncExitStack() as stack:
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        server = web.TCPSite(runner, "127.0.0.1", 0)
        await server.start()
        origin = "http://127.0.0.1:" + str(runner.addresses[0][1])
        client = await stack.enter_async_context(ClientSession(connector=TCPConnector(limit=192)))
        responders = []
        async def respond(ws, name):
            outstanding = set()
            async def answer(msg):
                calls[name] += 1
                if calls[name] == capacities[name]:
                    entered[name].set()
                await gates[name].wait()
                await ws.send_json(dict(type="call_result", id=msg["id"], binding=msg["binding"],
                                        status=200, result={"request": msg["envelope"]["id"]}))
            try:
                async for frame in ws:
                    data = frame.json()
                    if data["type"] == "call":
                        task = asyncio.create_task(answer(data))
                        outstanding.add(task)
                        task.add_done_callback(outstanding.discard)
            finally:
                await asyncio.gather(*outstanding, return_exceptions=True)
        for spec in specs:
            name = spec["id"]
            identities[name], capacities[name] = spec["authority"]["id"], spec["pending_limit"]
            gates[name], entered[name] = asyncio.Event(), asyncio.Event()
            gates[name].set()
            grant = heartbeat(coordinator, spec)["assignments"][0]
            binding = grant_binding(grant)
            heads[name] = dict(service_id=name, sequence=1, digest="a"*64, binding=binding,
                               boot_epoch=coordinator.boot_epoch)
            heartbeat(coordinator, spec, grant=grant, healthy=True, **readiness(grant))
            ws = await client.ws_connect(origin + "/service-authority/" + name + "/connect",
                                         headers={"Authorization": "Bearer " + coordinator.key})
            await ws.send_json(dict(type="register", binding=binding))
            ack = await ws.receive_json(timeout=2)
            assert ack["type"] == "registered" and ack["rpc_limit"] == capacities[name]
            responders.append(asyncio.create_task(respond(ws, name)))
        async def close():
            for gate in gates.values():
                gate.set()
            await services.close()
            await asyncio.gather(*responders, return_exceptions=True)
        stack.push_async_callback(close)

        async def rpc(name):
            request_id = uuid4().hex
            controller = name == "site-controller"
            route = "/api/controller-runtimes/" + LOGICAL + "/call" if controller else "/api/service-authorities/call"
            envelope = dict(realm="site", site="fixture", id=request_id, controller=identities[name],
                            operation="system.info" if controller else "cap.status", arguments={},
                            auth={"actor": "f"*64, "signature": "transport-fixture"})
            started = time.perf_counter_ns()
            async with client.post(origin+route, json=envelope) as response:
                raw = await response.read()
                elapsed = (time.perf_counter_ns() - started) / 1e6
                if response.status == 200 and json.loads(raw)["result"]["request"] != request_id:
                    raise AssertionError("Mismatched correlation")
                return response.status, elapsed

        async def saturate(name):
            calls[name] = 0
            entered[name].clear()
            gates[name].clear()
            tasks = [asyncio.create_task(rpc(name)) for _ in range(capacities[name])]
            await asyncio.wait_for(entered[name].wait(), 8)
            assert len(services.pending[name]) == capacities[name]
            return tasks

        async def drain(name, tasks):
            gates[name].set()
            results = await asyncio.gather(*tasks)
            assert all(status == 200 for status, _ in results)
            return len(results)

        healthy = ["relay6ch", "site-controller"]
        timings = {name: {"solo": [], "loaded": []} for name in healthy}
        statuses = {name: {"solo": Counter(), "loaded": Counter()} for name in healthy}
        for name in healthy:
            for _ in range(30):
                assert (await rpc(name))[0] == 200
        drained = 0
        for i in range(rounds):
            for band in (("solo", "loaded") if i % 2 == 0 else ("loaded", "solo")):
                held = await saturate("vision") if band == "loaded" else []
                for name in (healthy if i % 2 == 0 else reversed(healthy)):
                    for _ in range(samples):
                        status, elapsed = await rpc(name)
                        timings[name][band].append(elapsed)
                        statuses[name][band][status] += 1
                if held:
                    assert len(services.pending["vision"]) == 64
                    drained += await drain("vision", held)
        saturation = {}
        for limited in identities:
            held = await saturate(limited)
            statuses_at_capacity = {name: (await rpc(name))[0] for name in identities}
            assert statuses_at_capacity == {name: (429 if name == limited else 200) for name in identities}
            saturation[limited] = dict(pending_at_probe=capacities[limited], statuses=statuses_at_capacity,
                                       successful_replies_after_release=await drain(limited, held))
        rows = {}
        for name in healthy:
            solo, loaded = (p95(timings[name][band]) for band in ("solo", "loaded"))
            rows[name] = dict(solo_p95_ms=round(solo, 4), loaded_p95_ms=round(loaded, 4),
                loaded_change_percent=round(100*(loaded/solo-1), 2),
                status_counts=statuses[name], errors=sum(n for counts in statuses[name].values()
                                                          for code,n in counts.items() if code != 200))
        return dict(format="managed-service-bulkheads/1", companion_commit=subprocess.check_output(
            ["git", "-C", source, "rev-parse", "HEAD"], text=True).strip(), samples_per_service_per_condition=samples*rounds,
            rounds=rounds, methodology="Loopback HTTP to three grant-bound reverse WebSockets, echo handlers, "
            "one warmed probe at a time, alternating solo and loaded order. Vision replies held until all "
            "healthy probes complete. No provider execution or physical device latency.",
            admitted_vision_calls_during_timing=drained, vision_rpc_limit=64, metrics=rows, capacity_probes=saturation)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--confirmation-samples", type=int, default=500)
    parser.add_argument("--confirmation-rounds", type=int, default=10)
    args = parser.parse_args()
    if min(args.samples, args.rounds, args.confirmation_samples, args.confirmation_rounds) < 1:
        parser.error("Positive sample and round counts required")
    report = asyncio.run(measure(args.samples, args.rounds))
    report["confirmation"] = asyncio.run(measure(args.confirmation_samples, args.confirmation_rounds))
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"initial": report["metrics"], "confirmation": report["confirmation"]["metrics"]}))
