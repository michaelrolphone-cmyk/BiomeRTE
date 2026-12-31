"""Locality-aware observation routing, independent of model or renderer.

Descriptors come from the existing authenticated producer/resource catalog.
This module grants no subscriber access and never asserts that a producer is
colocated merely because a consumer is on a particular rental.
"""
from dataclasses import dataclass
import hashlib
import time

class ObservationUnavailable(RuntimeError):pass
@dataclass(frozen=True)
class Stream:
    stream_id:str
    version:str
    producer:str
    host:str
    resource:str
    network_endpoint:str
    local_endpoint:str|None=None

class ObservationRoute:
    def __init__(self,authorize,local,network):
        self.authorize=authorize;self.local=local;self.network=network
    def receive(self,stream,consumer,request,*,fallback=True):
        # authorize is the existing grant verifier. The request is unchanged
        # on either transport; a local socket is not an authorization bypass.
        if not self.authorize(stream,consumer,request):raise PermissionError("Observation subscription not authorized")
        if request.get("stream")!=stream.stream_id or request.get("version")!=stream.version:
            raise ObservationUnavailable("Observation contract mismatch")
        route="network"
        if consumer["host"]==stream.host and stream.local_endpoint:
            try:
                result=self.local(stream.local_endpoint,request);route="local"
            except (OSError,ObservationUnavailable):
                if not fallback:raise
                result=self.network(stream.network_endpoint,request)
        else:result=self.network(stream.network_endpoint,request)
        header,payload,counts=result
        return header,payload,dict(counts,route=route,externalBytes=0 if route=="local" else counts["bytes"])

    def read(self,stream,consumer,request,*,fallback=True,latest=False):
        header,payload,counts=self.receive(stream,consumer,request,fallback=fallback)
        exact={"stream":stream.stream_id,"version":stream.version,"producer":stream.producer,
               "producerHost":stream.host,"producerResource":stream.resource}
        if not latest:exact.update(bodyFrame=request["bodyFrame"],stateHash=request["stateHash"])
        if any(header.get(k)!=v for k,v in exact.items()) or header.get("sequence",-1)<request["minSequence"]:
            raise ObservationUnavailable("Stale or mismatched accepted observation")
        if not isinstance(header.get("capturedAt"),(float,int)) or not request["notBefore"]<=header["capturedAt"]<=time.time():
            raise ObservationUnavailable("Observation freshness not established")
        if hashlib.sha256(payload).hexdigest()!=header.get("sha256"):raise ObservationUnavailable("Observation payload digest differs")
        return header,payload,counts
