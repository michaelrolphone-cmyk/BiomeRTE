"""Controller-native rental CPU provider entry point (Mac; never on rented hosts)."""
import argparse, hashlib, json, os, pathlib, sys, time
import rental_cpu as cpu
import vast_compute as vast

class Remote:
    realm="site"
    def __init__(self,provider,settings,transport,site,adapter,wheel=None):
        self.node=provider;self.settings=settings;self.transport=transport;self.site=site;self.adapter=adapter
        self.next_refresh=0;self.signature=None;self.qualified={};self.pending=None;self.wheel=wheel;self.setup_attempted=set()
    def refresh(self):
        try:
            hosts=cpu.inventory(self.settings)
            keys={h.key for h in hosts};self.qualified={k:v for k,v in self.qualified.items() if k in keys};self.setup_attempted.intersection_update(keys)
            limits={}
            for h in hosts:
                prior=self.qualified.get(h.key)
                value=cpu.measure(self.settings,h,prior) if prior else cpu.probe(self.settings,h)
                if value:self.qualified[h.key]=value.get("runtimes",["python"])
                else:self.qualified.pop(h.key,None)
                if not value and self.wheel and h.key not in self.setup_attempted:
                    # One explicit configured code-only provisioning attempt
                    # per exact lease; never create or extend a rental.
                    self.setup_attempted.add(h.key)
                    try:cpu.install_portable(self.settings,h,self.wheel);value=cpu.probe(self.settings,h)
                    except (OSError,ValueError,RuntimeError):pass
                    if value:self.qualified[h.key]=value.get("runtimes",["python"])
                limits[h.key]=value
        except (OSError,ValueError):
            hosts=[];limits={}
        offer=cpu.offer(self.node,self.adapter,self.settings.data,hosts,limits)
        # Publish only a meaningful availability/capacity/lease change, not
        # every tiny measurement variation. Every actual task remeasures.
        signature=(offer["state"],offer["capacity"],tuple(sorted((x["lease"],tuple(x["runtimes"])) for x in offer["configuration"]["hosts"])))
        if signature!=self.signature:
            args={k:v for k,v in offer.items() if k!="argv"}
            args["provider"]=self.node
            if self.pending is None or self.pending[0]!=signature:
                self.pending=(signature,args,"rental-cpu-offer-"+cpu.identity([self.node,signature,time.time_ns()]))
            self.transport("cap.offer",self.pending[1],self.pending[2])
            self.signature=signature;self.pending=None
        self.next_refresh=time.monotonic()+vast.VAST_STATUS_INTERVAL
    def call(self,name,args,rid=None):
        if name=="provider.poll" and time.monotonic()>=self.next_refresh:self.refresh()
        return self.transport(name,args,rid)

def configuration(provider,data,adapter):
    return dict(offers=[cpu.offer(provider,adapter,data,[],{})],timeout=None,
                parallelism=max(1,os.cpu_count() or 1),poll_seconds=2,retry_seconds=5)

def main():
    p=argparse.ArgumentParser();p.add_argument("action",choices=("describe","run"))
    p.add_argument("--provider",required=True);p.add_argument("--data",required=True)
    p.add_argument("--state",required=True);p.add_argument("--gateway-runtime",required=True);p.add_argument("--portable-wheel")
    a=p.parse_args()
    if len(a.provider)!=64 or any(c not in "0123456789abcdef" for c in a.provider):raise ValueError("Exact native provider identity required")
    adapter=pathlib.Path(cpu.__file__).resolve();cfg=configuration(a.provider,a.data,adapter)
    if a.action=="describe":
        print(json.dumps({"contract":cpu.definition(),"offer":cfg["offers"][0],"provider":a.provider,
             "required_grants":["offer:"+cpu.CONTRACT,"resource:"+cfg["offers"][0]["resource"]]}));return
    # Use existing enrolled Mac gateway machine-key transport, never provision
    # credentials on a rented GPU and never fall back to the owner OAuth token.
    sys.path.insert(0,a.gateway_runtime)
    from mac_provider import machine_identity,invoke_provider
    identity=machine_identity(a.provider)
    if identity is None:raise RuntimeError("Dedicated CPU provider machine enrollment is required")
    site=identity[0]
    def transport(name,args,rid):return invoke_provider(name,args,rid,provider=a.provider)
    remote=Remote(a.provider,vast.Settings(a.data),transport,site,adapter,a.portable_wheel)
    state=pathlib.Path(a.state);state.mkdir(mode=0o700,parents=True,exist_ok=True)
    from biomerte.worker import run_worker
    run_worker(str(state),remote,cfg,False)
if __name__=="__main__":main()
