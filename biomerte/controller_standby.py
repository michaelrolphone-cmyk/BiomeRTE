"""Unserved controller standby slots, their durable selection and passive scheduler."""
import argparse
import asyncio
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import pathlib
import sys
import threading

from aiohttp import ClientError

from .checkpoint_chunks import canonical
from .controller_prestage import BOOTSTRAPPED, CLAIMED, MARKER, MIB, check_free, durable_replace, exclusive, stage
from .controller_seed_seal import receipt_path, seal
from .store import Fault
from .service_checkpoint import CheckpointError, binding as checked_binding, same_ref


def independent_mount(root, base, rows):
    def path_field(value):
        # Linux mountinfo uses fixed octal escapes for whitespace and backslash.
        for escape, char in (("040"," "),("011","\t"),("012","\n"),("134","\\")):
            value = value.replace(chr(92)+escape,char)
        return pathlib.Path(value)
    mounts = []
    for line in rows:
        fields = line.split()
        if len(fields) >= 6:
            mounts.append((path_field(fields[4]),fields[2],path_field(fields[3])))
    targets = [entry for entry in mounts if entry[0] == root]
    sources = [entry for entry in mounts if entry[0] == base or entry[0] in base.parents]
    if not targets or not sources:
        return False
    _, target_device, target_source = targets[-1]
    target_mount, source_device, source_root = max(sources,key=lambda entry:len(entry[0].parts))
    if target_device != source_device:
        return True
    physical_base = source_root / base.relative_to(target_mount)
    return (physical_base != target_source and target_source not in physical_base.parents
            and physical_base not in target_source.parents)


def mounted(root, base):
    # Bind mounts can share one native ext4 device safely. Compare their real
    # underlying mount roots to reject aliases and nested binds of live state.
    mountinfo = pathlib.Path("/proc/self/mountinfo")
    if mountinfo.is_file():
        return independent_mount(root,base,mountinfo.read_text().splitlines())
    current = base
    while not current.exists():
        current = current.parent
    return root.is_mount() and root.stat().st_dev != current.stat().st_dev

def layout(config):
    value = config.get("controller_standby_root")
    if not value:
        return None
    root = pathlib.Path(value)
    base = pathlib.Path(config["authority_home"]).resolve()
    if (not root.is_absolute() or root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o077
            or not mounted(root, base) or base == root or root in base.parents or base in root.parents):
        raise CheckpointError("A separate, mounted private controller standby filesystem is required")
    return root


def configured(config, root):
    return dict(config, controller_seed_seal_dir=str(root / "seals"))


def grant_id(b):
    return hashlib.sha256(canonical(checked_binding(b))).hexdigest()


def routing_key(config, record):
    from .service_daemon import secret
    return hmac.new(secret(config["checkpoint_key_file"]).encode(), b"biomerte/standby-routing/1\0"+canonical(record),
                    hashlib.sha256).hexdigest()


def route(config, root, name):
    from .service_daemon import scope_digest
    path = root / name
    if not path.exists():
        return None
    try:
        if path.is_symlink():
            raise ValueError()
        doc = json.loads(path.read_bytes())
        record = doc["record"]
        if (record["slot"] not in ("a","b","base") or record["scope"] != scope_digest(config)
                or not hmac.compare_digest(routing_key(config, record), doc["hmac"])):
            raise ValueError()
        return record
    except (ValueError, KeyError, TypeError) as exc:
        raise CheckpointError("Invalid private controller standby routing receipt") from exc


def install_route(config, root, filename, record):
    with exclusive(root) as fd:
        durable_replace(root / filename, canonical(dict(record=record,hmac=routing_key(config,record))), fd)


def slot_path(config, root, slot):
    if slot == "base":
        return pathlib.Path(config["authority_home"])
    if slot not in ("a","b"):
        raise CheckpointError("Invalid controller standby slot")
    path = root / "slots" / slot
    if path.parent.is_symlink() or path.is_symlink() or path.resolve().parent != root.resolve()/"slots":
        raise CheckpointError("Private standby path was redirected")
    return path


def effective_authority_home(config, binding):
    root = layout(config)
    if root is None:
        return str(config["authority_home"])
    current = route(config, root, "active.json")
    if not current or current["grant"] != grant_id(binding):
        raise CheckpointError("Controller authority has no selected home for this grant")
    home = slot_path(config,root,current["slot"])
    if not (home/"site.sqlite").is_file():
        raise CheckpointError("Selected controller authority database is missing")
    return str(home)


@contextlib.contextmanager
def hold_authority_home(config, binding):
    if not config.get("controller_standby_root"):
        yield str(config["authority_home"])
        return
    home = effective_authority_home(config,binding)
    fd = os.open(home,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
        if home != effective_authority_home(config,binding):
            raise CheckpointError("Controller standby selection changed during child startup")
        yield home
    finally:
        os.close(fd)


def passive_slot(config,root):
    active = route(config, root, "active.json")
    return "b" if active and active["slot"] == "a" else "a"


def stage_passive(config, reference):
    root = layout(config)
    if not root:
        raise CheckpointError("No automatic controller standby configured")
    config = configured(config,root)
    (root/"slots").mkdir(mode=0o700,exist_ok=True)
    (root/"seals").mkdir(mode=0o700,exist_ok=True)
    slot = passive_slot(config,root)
    home = slot_path(config,root,slot)
    if (home/CLAIMED).exists():
        # Another slot is selected. An older live process still holding this
        # directory prevents recycling even after a coordinator handover.
        with exclusive(home) as fd:
            if passive_slot(config,root) != slot:
                raise CheckpointError("Standby slot was selected during recycling")
            if not (home/MARKER).is_file():
                raise CheckpointError("Refusing to recycle an unowned controller home")
            for filename in (BOOTSTRAPPED, "controller-standby-prepared", "controller-standby-last-sealed", CLAIMED):
                (home/filename).unlink(missing_ok=True)
            os.fsync(fd)
    reserve = int(config.get("controller_standby_reserve_mib",512))*MIB
    result = stage(config,home,reference,initialize=True,reserve=reserve,
                   source_database=config.get("controller_standby_bootstrap_database"),
                   byte_limit=int(config.get("controller_standby_batch_mib",8))*MIB,
                   shard_limit=int(config.get("controller_standby_batch_shards",128)))
    if result["remaining_shards"] == 0:
        # A checkpoint is sealed once per completed target. Normal prepare
        # always authenticates the receipt and actual bytes independently.
        last = home/"controller-standby-last-sealed"
        if not last.exists() or last.read_text()!=reference or not receipt_path(config,home,reference).is_file():
            seal(config,home,reference)
        result["sealed"] = True
    return dict(result,slot=slot)


class AutomaticStandby:
    def __init__(self,helper):
        self.helper = helper
        self.process = None
        self.paused = 0
        self.revision = 0
        self.control = asyncio.Lock()
        self.status = {"state":"waiting"}

    @contextlib.asynccontextmanager
    async def preparation(self):
        async with self.control:
            self.paused += 1
            self.revision += 1
            process = self.process
        try:
            if process and process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(),3)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
            yield
        finally:
            # A cancelled wait for an exiting child must also re-enable standby work.
            self.paused -= 1

    async def cycle(self):
        helper = self.helper
        config = helper.config
        revision = self.revision
        if self.paused:
            return
        observed, _ = await helper.status()
        head = observed.get("head") or {}
        owner = head.get("binding") or {}
        if (head.get("boot_epoch") != observed.get("boot_epoch") or not head.get("boot_epoch")
                or owner.get("boot_epoch") != head["boot_epoch"] or owner.get("worker_id")==config["worker_id"]
                or owner.get("service_id") != config["service_id"] or head.get("service_id") != config["service_id"]):
            self.status = {"state":"waiting_for_remote_owner"}
            return
        current = await helper.transport.check_grant(owner,preparing=False,refresh=True)
        if current.get("valid") is not True:
            self.status = {"state":"waiting_for_remote_owner"}
            return
        durable = any(row.get("worker_id")==config["worker_id"] and row.get("status")==200
                      and row.get("result",{}).get("durable") is True and same_ref(row.get("checkpoint"),head)
                      for row in observed.get("workers",[]))
        if not durable:
            self.status = {"state":"waiting_for_witnessed_custody"}
            return
        async with self.control:
            if self.paused or self.revision != revision:
                return
            life_read, life_write = os.pipe()
            try:
                process = await asyncio.create_subprocess_exec(sys.executable,"-m","biomerte.controller_standby",
                    "--passive-update","--parent-pipe",str(life_read),pass_fds=(life_read,),
                    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
            except BaseException:
                os.close(life_write)
                raise
            finally:
                os.close(life_read)
            self.process = process
            self.status = {"state":"staging","checkpoint":head["digest"]}
        try:
            raw,_ = await process.communicate(canonical(dict(config=config,digest=head["digest"])))
            if process.returncode == 0:
                result = json.loads(raw)
                self.status = dict(state="sealed" if result.get("sealed") else "updating",checkpoint=head["digest"],
                                   remaining_shards=result["remaining_shards"],slot=result["slot"])
            else:
                self.status = {"state":"interrupted" if self.revision!=revision else "staging_failed","checkpoint":head["digest"]}
        finally:
            os.close(life_write)
            if process.returncode is None:
                process.kill()
                await process.wait()
            if self.process is process:
                self.process = None

    async def loop(self):
        interval = max(1,float(self.helper.config.get("controller_standby_interval_s",60)))
        while True:
            try:
                await self.cycle()
            except (Fault, OSError, ValueError, ClientError, asyncio.TimeoutError) as error:
                self.status = {"state":"unavailable","reason":type(error).__name__}
            await asyncio.sleep(interval)

    def choose(self,binding,ref,packet):
        from .service_daemon import scope_digest
        config = self.helper.config
        root = layout(config)
        pending = passive_slot(config,root)
        current = route(config,root,"active.json")
        candidates = [pending]
        if current and current["slot"] not in candidates:
            candidates.append(current["slot"])
        candidates.append("base")
        for slot in candidates:
            home = slot_path(config,root,slot)
            if slot==pending and (not (home/BOOTSTRAPPED).is_file() or (home/CLAIMED).exists()):
                continue
            if slot=="base":
                reserve=int(config.get("controller_standby_reserve_mib",512))*MIB
                parent=home
                while not parent.exists():
                    parent=parent.parent
                planned=0 if (home/"site.sqlite").is_file() else 3*sum(s["bytes"] for s in packet["payload"]["state"]["shards"])
                check_free(parent,reserve,planned)
            record=dict(slot=slot,grant=grant_id(binding),checkpoint=ref["digest"],scope=scope_digest(config))
            return dict(configured(config,root),authority_home=str(home)),record
        raise CheckpointError("No controller recovery target is available")

    def intent(self,record):
        config=self.helper.config
        install_route(config,layout(config),"preparing.json",record)

    def finish(self,record):
        config=self.helper.config
        install_route(config,layout(config),"active.json",record)

    def replay(self,binding,digest):
        from .controller_prestage import verify_replayed_prepare
        config=self.helper.config
        root=layout(config)
        for name in ("active.json","preparing.json"):
            record=route(config,root,name)
            if record and record["grant"]==grant_id(binding) and record["checkpoint"]==digest:
                home=slot_path(config,root,record["slot"])
                verify_replayed_prepare(home,binding,digest)
                if name=="preparing.json":
                    self.finish(record)
                return
        raise CheckpointError("Cached controller preparation has no durable home selection")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--passive-update",action="store_true",required=True)
    parser.add_argument("--parent-pipe",type=int,required=True)
    args=parser.parse_args()
    def stop_on_parent_exit():
        try:
            os.read(args.parent_pipe,1)
        finally:
            os._exit(75)
    threading.Thread(target=stop_on_parent_exit,daemon=True).start()
    data=json.load(sys.stdin)
    os.nice(10)
    print(json.dumps(stage_passive(data["config"],data["digest"])))


if __name__=="__main__":
    main()
