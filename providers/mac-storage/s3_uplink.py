"""Outbound-only reverse transport to the workspace listener. No S3 secrets travel on the link."""

import asyncio
import json
import re

import aiohttp
from yarl import URL
from workspace_s3_config import settings

CHUNK = 64 * 1024
HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "expect",
}


async def transfer(session, cfg, auth, notice):
    target = notice["target"]
    if (
        not re.fullmatch(r"[a-f0-9]{32}", notice["id"])
        or not isinstance(target, str)
        or not (target.partition("?")[0] == "/s3" or target.startswith("/s3/"))
        or any(ord(c) < 32 or c == "#" for c in target)
    ):
        raise ValueError("Invalid S3 lane")
    data_url = cfg["origin"] + "/internal/workspace-s3/data/" + notice["id"]
    async with session.ws_connect(
        data_url, headers=auth, heartbeat=20, max_msg_size=CHUNK + 1024
    ) as ws:
        headers = [(k, v) for k, v in notice["headers"] if k.lower() not in HOP]

        async def body():
            async for message in ws:
                if message.type == aiohttp.WSMsgType.TEXT and message.data == "end":
                    return
                if message.type != aiohttp.WSMsgType.BINARY:
                    break
                yield message.data
            raise ConnectionError("Incomplete S3 upload")

        local = URL("http://127.0.0.1:" + str(cfg["port"]) + target, encoded=True)
        has_body = notice["method"] in ("PUT", "POST", "PATCH") or any(
            k.lower() == "content-length" and v != "0" for k, v in headers
        )
        async with session.request(
            notice["method"],
            local,
            headers=headers,
            data=body() if has_body else None,
            skip_auto_headers={"Content-Type", "Accept-Encoding", "User-Agent"},
            allow_redirects=False,
        ) as reply:
            await ws.send_json(
                {
                    "status": reply.status,
                    "headers": [(k, v) for k, v in reply.headers.items() if k.lower() not in HOP],
                }
            )
            async for chunk in reply.content.iter_chunked(CHUNK):
                await ws.send_bytes(chunk)
            await ws.send_str("end")
            # The gateway owns the lane and closes it after draining this response.
            await ws.close()


async def run(cfg):
    auth = {"Authorization": "Bridge " + cfg["bridge_key"]}
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=8)
    async with aiohttp.ClientSession(
        timeout=timeout, auto_decompress=False, trust_env=False
    ) as session:
        while True:
            tasks = {}
            try:
                async with session.ws_connect(
                    cfg["origin"] + "/internal/workspace-s3/link", headers=auth, heartbeat=15
                ) as link:
                    async for message in link:
                        if message.type != aiohttp.WSMsgType.TEXT:
                            continue
                        notice = json.loads(message.data)
                        identity = notice.get("id")
                        if notice.get("type") == "cancel":
                            if identity in tasks:
                                tasks[identity].cancel()
                        elif (
                            notice.get("type") == "s3" and identity not in tasks and len(tasks) < 32
                        ):
                            task = asyncio.create_task(transfer(session, cfg, auth, notice))
                            tasks[identity] = task

                            def done(task, identity=identity):
                                tasks.pop(identity, None)
                                if not task.cancelled():
                                    task.exception()

                            task.add_done_callback(done)
            except (aiohttp.ClientError, ConnectionError, TimeoutError):
                pass
            finally:
                pending = list(tasks.values())
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(run(settings()))
