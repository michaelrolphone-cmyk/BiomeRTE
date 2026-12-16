"""Set the driving rover's scan reference on its local vision service."""
import asyncio
import os
from pathlib import Path
from uuid import UUID

from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector, web
from local_robot_stream import private_endpoint


async def zero_survey(body):
    try:
        if set(body) != {'type', 'request_id', 'world_id'} or body['type'] != 'survey_zero':
            raise ValueError()
        UUID(body['request_id'])
        UUID(body['world_id'])
    except (KeyError, ValueError, TypeError, AttributeError):
        return web.json_response({'error': {'message': 'Invalid survey zero request'}}, status=400)
    state = Path(os.environ.get('ROVER_NAVIGATION_STATE', Path.home()/'.local/share/biome-robot-vision'))
    try:
        endpoint = private_endpoint(state, 'vision.sock')
        async with ClientSession(connector=UnixConnector(path=str(endpoint)), timeout=ClientTimeout(total=8)) as client:
            async with client.post('http://localhost/v1/query', json={
                'operation': 'robot.survey.zero',
                'inputs': {'robot_id': 'rover', 'world_id': body['world_id'], 'request_id': body['request_id']}
            }) as response:
                result = await response.json()
                if response.status != 200:
                    return web.json_response(result, status=response.status)
        if (result.get('ok') is not True or result.get('robot_id') != 'rover' or
                (result.get('reset_id'), result.get('world_id')) != (body['request_id'], body['world_id'])):
            raise ValueError('Unexpected scan reference')
    except (ClientError, OSError, ValueError, TypeError, AttributeError, asyncio.TimeoutError):
        return web.json_response({'error': {'message': 'Rover vision did not confirm the surveyed scan reference.'}}, status=503)
    return web.json_response(result)
