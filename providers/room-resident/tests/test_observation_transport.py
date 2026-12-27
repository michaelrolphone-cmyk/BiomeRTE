import hashlib,json,pathlib,socket,struct,threading,time,unittest,tempfile
from observation_transport import Stream,ObservationRoute,ObservationUnavailable
class ObservationTest(unittest.TestCase):
    def test_actual_ipc_and_network_same_grant_and_freshness(self):
        payload=bytes(range(256))*32;now=time.time()
        stream=Stream("eye-or-geometry","1","producer","host-a","resource-a","tcp","unix")
        req={"stream":stream.stream_id,"version":"1","bodyFrame":"frame-7","stateHash":"state-7","minSequence":7,"notBefore":now-1}
        header={"stream":stream.stream_id,"version":"1","producer":"producer","producerHost":"host-a","producerResource":"resource-a","bodyFrame":"frame-7","stateHash":"state-7","sequence":7,"capturedAt":now,"sha256":hashlib.sha256(payload).hexdigest()}
        def send(local,request):
            with tempfile.TemporaryDirectory() as d:
                family=socket.AF_UNIX if local else socket.AF_INET
                listener=socket.socket(family,socket.SOCK_STREAM);listener.bind(str(pathlib.Path(d)/"ipc") if local else ("127.0.0.1",0));listener.listen(1)
                q=json.dumps(request).encode();h=json.dumps(header).encode()
                response=struct.pack("<II",len(h),len(payload))+h+payload
                def server():
                    conn,_=listener.accept()
                    with conn:
                        data=conn.makefile("rb");n=struct.unpack("<I",data.read(4))[0];self.assertEqual(json.loads(data.read(n)),request);conn.sendall(response)
                thread=threading.Thread(target=server);thread.start()
                with socket.socket(family,socket.SOCK_STREAM) as client:
                    client.connect(listener.getsockname());client.sendall(struct.pack("<I",len(q))+q);data=client.makefile("rb")
                    a,b=struct.unpack("<II",data.read(8));result=(json.loads(data.read(a)),data.read(b),{"bytes":4+len(q)+len(response)})
                thread.join();listener.close();return result
        calls=[]
        def auth(stream,consumer,request):calls.append((consumer["id"],request));return consumer["id"]!="denied"
        r=ObservationRoute(auth,lambda ep,q:send(True,q),lambda ep,q:send(False,q))
        a=r.read(stream,{"id":"one","host":"host-a"},req);b=r.read(stream,{"id":"two","host":"host-b"},req)
        self.assertEqual(a[1],b[1]);self.assertEqual(a[2]["route"],"local");self.assertEqual(a[2]["externalBytes"],0)
        self.assertEqual(b[2]["route"],"network");self.assertEqual(b[2]["externalBytes"],a[2]["bytes"])
        self.assertEqual(calls[0][1],calls[1][1])
        print("observation byte accounting",a[2],b[2])
        with self.assertRaises(PermissionError):r.read(stream,{"id":"denied","host":"host-a"},req)
        with self.assertRaises(ObservationUnavailable):r.read(stream,{"id":"one","host":"host-a"},dict(req,bodyFrame="stale"))
if __name__=="__main__":unittest.main()
