"""Dispatch fenced Spider control records to the local robot vision service."""
import asyncio
import json
import math
import time

CONTRACT = "robot.motion.stream:1"


def offer(cfg, available):
    return {"provider": cfg["provider"], "resource": cfg["resource"] + ".motion",
            "contract": CONTRACT, "service": "robot-vision", "capacity": cfg["slots"],
            "state": "ready" if available else "offline",
            "configuration": {"robot_id": cfg["robot_id"], "model": cfg["model"],
                "lease_class": "persistent", "stream_only": True, "stream": {
                    "enabled": True, "direction": "server_to_provider",
                    "delivery": "supersedable", "lanes": ["control"],
                    "max_message_bytes": 16384}}}


def dispatch(query, record, grant, robot_id, utc_upper):
    result = {"type": "spider.error", "robot_id": robot_id, "id": None}
    try:
        if not isinstance(record, dict) or record.get("type") != "desired":
            raise ValueError("invalid_spider_intent")
        if any(record.get(field) != grant[field] for field in ("authority","epoch","generation")):
            raise ValueError("stale_lease")
        issued, expiry = record.get("issued_at"), record.get("expires_at")
        if any(type(v) not in (float, int) or not math.isfinite(v) for v in (issued, expiry)):
            raise ValueError("invalid_deadline")
        request = record.get("outputs")
        if not isinstance(request, dict) or request.get("robot_id") != robot_id:
            raise ValueError("wrong_robot")
        tag = request.get("id")
        if not isinstance(tag, str) or not 1 <= len(tag) <= 96:
            raise ValueError("invalid_request_id")
        result["id"] = tag
        started = time.monotonic()
        try:
            now = utc_upper()
        except RuntimeError:
            # Continue to enforce the issuer's original UTC window and the
            # actuator's independent monotonic deadline during an NTP outage.
            now = time.time()
        if now >= grant["expires_at"] or not issued <= now < expiry <= issued + 1:
            raise ValueError("expired_intent")
        kind = request.get("type")
        inputs = {k:v for k,v in request.items() if k not in ("type","id")}
        if kind == "spider.status" and set(inputs) == {"robot_id"}:
            value = query("robot.motion.status", {})
        elif kind == "spider.command":
            if set(inputs) & {"controller_fence", "session_id", "generation"}:
                raise ValueError("stream_cannot_assert_session_custody")
            if grant.get("controller_fence") is not None:
                inputs["controller_fence"] = grant["controller_fence"]
            value = query("robot.motion.command", inputs, deadline=started + (min(expiry, grant["expires_at"]) - now))
        else:
            raise ValueError("unknown_spider_request")
        if value.get("robot_id") != robot_id:
            raise ValueError("robot_identity_mismatch")
        return {**result, "type":"spider.result", "result":value}
    except (ValueError, OSError, RuntimeError) as error:
        reason = getattr(error, "code", None) or (str(error) if isinstance(error,ValueError) else "motion_unavailable")
        return {**result, "reason": str(reason)[:120]}


async def serve(wire, grant, sequences, query, robot_id, utc_upper, *, feedback=None, utc_lower=None):
    send_lock = asyncio.Lock()

    async def send(record):
        async with send_lock:
            if time.time() >= grant["expires_at"]:
                return
            record.update({k:grant[k] for k in ("authority","epoch","generation")})
            record["sequence"] = await asyncio.to_thread(sequences.next, grant)
            await wire.send(json.dumps(record, allow_nan=False))

    async def receive():
        async for raw in wire:
            if not isinstance(raw, str) or len(raw) > 16384:
                continue
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(record,dict) or record.get("type") != "desired":
                continue
            result = await asyncio.to_thread(dispatch, query, record, grant, robot_id, utc_upper)
            await send(dict(type="ack", command_sequence=record.get("sequence"), response=result))

    async def publish():
        while True:
            try:
                async for state in feedback():
                    if state.get("robot_id") != robot_id:
                        continue
                    sample_age = state.get("capture_age_upper_s")
                    captured = None
                    observed = state.get("status_observed_monotonic_s")
                    if (type(sample_age) in (int,float) and math.isfinite(sample_age) and sample_age >= 0
                            and type(observed) in (int,float) and math.isfinite(observed)):
                        queued = time.monotonic() - observed
                        if queued >= 0:
                            try:
                                captured = utc_lower() - sample_age - queued
                            except RuntimeError:
                                # Absolute age is unknown; the actuator connection state still reaches its owner.
                                pass
                    await send(dict(type="actuator_state", robot_id=robot_id,
                                    captured_at_lower=captured, state=state))
            except (OSError, ValueError, RuntimeError):
                # The command reader remains attached while the actuator reconnects.
                pass
            await asyncio.sleep(.5)

    if feedback is None:
        return await receive()
    tasks = [asyncio.create_task(receive()), asyncio.create_task(publish())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
