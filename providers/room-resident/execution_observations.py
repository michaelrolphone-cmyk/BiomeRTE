"""Scoped sensory reads on either side of the Room's existing tunnel."""
import hashlib
import http.client
import json
import math
import time
from urllib.parse import urlsplit

from observation_transport import ObservationRoute, ObservationUnavailable, Stream


def _route(grant, consumer, request, authorize, current, name, load, *, latest=False):
    epoch, producer = grant['epoch'], grant['host_id']
    if request['epoch'] != epoch or not current(producer, epoch):
        raise ObservationUnavailable('Retired grant')
    stream = Stream(name, '1', 'room', producer, str(epoch),
                    grant['network_url'], grant.get('local_url'))

    def receive(endpoint, q):
        dest = urlsplit(endpoint)
        if (dest.scheme != 'http' or dest.hostname != '127.0.0.1' or not dest.port
                or dest.username or dest.password or dest.path not in ('', '/') or dest.query or dest.fragment):
            raise ObservationUnavailable('Expected existing private loopback endpoint')
        conn = http.client.HTTPConnection(dest.hostname, dest.port, timeout=3)
        try:
            return load(conn, q, {'X-Room-Epoch': str(epoch), 'Content-Type': 'application/json',
                                'Authorization': 'Bearer '+grant['sense_key']})
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as exc:
            raise ObservationUnavailable('Unavailable or invalid sensory response') from exc
        finally:
            conn.close()

    route = ObservationRoute(authorize, receive, receive)
    # The network endpoint is a loopback forward on the controller, never a
    # second port to try on the producer. This also avoids sending credentials
    # to an unrelated local process on a missed sample or expired lease.
    if name == 'room.eye':
        result = route.read(stream, consumer, request, latest=latest, fallback=False)
    else:
        result = route.receive(stream, consumer, request, fallback=False)
    if not current(producer, epoch):
        raise ObservationUnavailable('Owner changed during observation')
    return result


def _state_hash(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _eye(grant, consumer, request, authorize, current, *, latest):
    def read(conn, q, headers):
        if (type(q['minSequence']) is not int or q['minSequence'] < 0 or
                not math.isfinite(q['notBefore']) or not math.isfinite(q['maxAge']) or q['maxAge'] <= 0):
            raise ObservationUnavailable('Invalid eye freshness request')
        body = json.dumps(dict(after=q['minSequence']-1, notBefore=q['notBefore'],
                               maxAge=q['maxAge']), allow_nan=False).encode()
        conn.request('POST', '/host/eye', body, headers)
        response = conn.getresponse()
        raw = response.read((2 << 20)+1)
        if (response.status != 200 or not 5 <= len(raw) <= 2 << 20
                or response.getheader('Content-Type') != 'application/x-room-eye'):
            raise ObservationUnavailable('No new eligible eye sample')
        n = int.from_bytes(raw[:4], 'big')
        if not 2 <= n <= 65536:
            raise ObservationUnavailable('Invalid eye metadata')
        meta, payload = json.loads(raw[4:4+n]), raw[4+n:]
        identity = {k: v for k, v in meta.items() if k not in ('epoch','host','sha256','stateHash')}
        if (meta['epoch'] != grant['epoch'] or meta['host'] != grant['host_id']
                or meta['pending'] is not False or meta['material']['pending'] is not False
                or meta['material']['bodyClock'] != meta['bodyClock']
                or type(meta['sequence']) is not int or meta['sequence'] < 1
                or meta['bodyFrame'] != str(meta['epoch'])+'/'+str(meta['sequence'])
                or meta['stateHash'] != _state_hash(identity)
                or meta.get('sha256') != hashlib.sha256(payload).hexdigest()
                or not 0 <= time.time()-meta['capturedAt'] <= q['maxAge']
                or not payload.startswith(b'\xff\xd8') or not payload.endswith(b'\xff\xd9')):
            raise ObservationUnavailable('Retired, stale or inconsistent sample')
        return meta, payload, dict(bytes=len(body)+len(raw))

    return _route(grant, consumer, request, authorize, current, 'room.eye', read, latest=latest)


def read_eye(grant, consumer, request, authorize, current):
    """Read the exact bodyFrame and stateHash supplied by a pinned observation."""
    return _eye(grant, consumer, request, authorize, current, latest=False)


def observe(grant, consumer, authorize, current, *, after=0, not_before=0, max_age=5):
    """Fetch one eligible JPEG plus its identity in one request.

    A read with no fresh sample activates capture at a completed physical
    boundary and raises ObservationUnavailable. It never returns a preview.
    The caller retains the last sequence per epoch and per consumer.
    """
    request = dict(stream='room.eye', version='1', epoch=grant['epoch'], minSequence=after+1,
                   notBefore=not_before, maxAge=max_age)
    return _eye(grant, consumer, request, authorize, current, latest=True)


def read_events(grant, consumer, authorize, current, *, after=0):
    """Read ordered sensory, message and action events, retaining provisional flags."""
    if type(after) is not int or after < 0:
        raise ObservationUnavailable('Invalid event cursor')
    request = dict(stream='room.events', version='1', epoch=grant['epoch'], after=after)

    def read(conn, q, headers):
        body = json.dumps(dict(after=q['after'])).encode()
        conn.request('POST', '/host/events', body, headers)
        response = conn.getresponse()
        raw = response.read((8 << 20)+1)
        if response.status != 200 or len(raw) > 8 << 20:
            raise ObservationUnavailable('No event batch')
        meta = json.loads(raw)
        rows = meta['events']
        if (meta['host'] != grant['host_id'] or meta['epoch'] != grant['epoch'] or meta['gap']
                or not isinstance(rows, list) or meta['lastSequence'] != after+len(rows)
                or any(row['epoch'] != grant['epoch'] or row['sequence'] != n
                       for n, row in enumerate(rows, after+1))):
            raise ObservationUnavailable('Retired or discontinuous event batch')
        return None, rows, dict(bytes=len(body)+len(raw))

    _, rows, counts = _route(grant, consumer, request, authorize, current, 'room.events', read)
    return rows, counts


def header(room, meta):
    # The hash covers the captured observation identity. It is distinct from
    # the durable checkpoint digest and from the compressed pixel digest.
    row = dict(meta, stream='room.eye', version='1', producer='room', producerHost=room.host,
               producerResource=str(room.epoch), bodyFrame=str(room.epoch)+'/'+str(meta['sequence']))
    row['stateHash'] = _state_hash(row)
    return row
