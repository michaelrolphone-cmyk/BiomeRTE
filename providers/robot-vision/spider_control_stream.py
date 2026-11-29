"""Dispatch fenced Spider control records to the local robot vision service."""
import asyncio
import json
import math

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
        try:
            now = utc_upper()
        except RuntimeError as error:
            raise ValueError("control_clock_unavailable") from error
        if now >= grant["expires_at"] or not issued <= now < expiry <= issued + 1:
            raise ValueError("expired_intent")
        kind = request.get("type")
        inputs = {k:v for k,v in request.items() if k not in ("type","id")}
        if kind == "spider.status" and set(inputs) == {"robot_id"}:
            value = query("robot.motion.status", {})
        elif kind == "spider.command":
            value = query("robot.motion.command", inputs)
        else:
            raise ValueError("unknown_spider_request")
        if value.get("robot_id") != robot_id:
            raise ValueError("robot_identity_mismatch")
        return {**result, "type":"spider.result", "result":value}
    except (ValueError, OSError, RuntimeError) as error:
        reason = getattr(error, "code", None) or (str(error) if isinstance(error,ValueError) else "motion_unavailable")
        return {**result, "reason": str(reason)[:120]}


async def serve(wire, grant, sequences, query, robot_id, utc_upper):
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
        ack = {k:grant[k] for k in ("authority","epoch","generation")}
        ack.update(type="ack", sequence=sequences.next(grant),
                   command_sequence=record.get("sequence"), response=result)
        await wire.send(json.dumps(ack, allow_nan=False))
