"""Observation grant for a model process on either side of a Room tunnel."""
import hashlib
import http.client
import json
import time
from urllib.parse import urlsplit

from observation_transport import ObservationRoute, ObservationUnavailable, Stream


def read_eye(grant, consumer, request, authorize, current):
    """Use in the consumer process. local_url belongs to the producer's loopback.

    Consumers outside that host use the already authenticated tunnel. Matching
    host identity does not grant read access. Both paths pin the same captured
    body frame, revision, digest, monotone sequence and ownership epoch.
    """
    epoch, producer = grant['epoch'],grant['host_id']
    stream = Stream('room.eye','1','room',producer,str(epoch),
                    grant['network_url'],grant.get('local_url'))

    def read(endpoint,q):
        dest = urlsplit(endpoint)
        if dest.scheme!='http' or dest.hostname!='127.0.0.1' or not dest.port:
            raise ObservationUnavailable('Expected existing private loopback endpoint')
        conn = http.client.HTTPConnection(dest.hostname,dest.port,timeout=3)
        try:
            body = json.dumps(dict(after=q['minSequence']-1,notBefore=q['notBefore'],
                                   maxAge=q['maxAge']),allow_nan=False).encode()
            conn.request('POST','/host/eye',body,{'X-Room-Epoch':str(epoch),
                         'Authorization':'Bearer '+grant['sense_key']})
            response = conn.getresponse()
            raw = response.read(2<<20)
            if response.status != 200 or len(raw)<5:
                raise ObservationUnavailable('No new eligible eye sample')
            n = int.from_bytes(raw[:4],'big')
            meta,payload = json.loads(raw[4:4+n]),raw[4+n:]
            if (meta['epoch']!=epoch or meta['host']!=producer or meta['pending']
                    or not current(producer,epoch) or time.time()-meta['capturedAt']>q['maxAge']):
                raise ObservationUnavailable('Retired or stale sample')
            return meta,payload,dict(bytes=len(body)+len(raw))
        finally:
            conn.close()

    if request['epoch']!=epoch or not current(producer,epoch):
        raise ObservationUnavailable('Retired grant')
    route = ObservationRoute(authorize,read,read)
    meta,pixels,counts = route.read(stream,consumer,request)
    if not current(producer,epoch):
        raise ObservationUnavailable('Owner changed during observation')
    return meta,pixels,counts


def header(room,meta):
    # The hash covers the captured observation identity. It is distinct from
    # the durable checkpoint digest and from the compressed pixel digest.
    row = dict(meta,stream='room.eye',version='1',producer='room',producerHost=room.host,
               producerResource=str(room.epoch),bodyFrame=str(room.epoch)+'/'+str(meta['sequence']))
    row['stateHash'] = hashlib.sha256(json.dumps(row,sort_keys=True,allow_nan=False).encode()).hexdigest()
    return row
