"""Schedule managed controller transactions independently of checkpoint transport."""
import asyncio
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from .api import read_operation
from .checkpoint_archive import CustodyPending
from .runtime_metrics import metrics
from .store import Fault, digest, encode


REGISTRATION_WRITES = frozenset(("cap.offer", "cap.publish", "cap.withdraw"))


def read_only(message):
    if message.get("type") in ("inspect", "capability_demand"):
        return True
    envelope = message.get("envelope") or {}
    return message.get("type") == "call" and read_operation(envelope.get("operation"), envelope.get("arguments"))


def resource_key(message):
    args = (message.get("envelope") or {}).get("arguments") or message.get("scope") or {}
    if not isinstance(args, dict):
        return None
    operation = (message.get("envelope") or {}).get("operation")
    if operation == 'cap.read' and isinstance(args.get('lease'), str):
        return ('fresh_lease', args['lease'])
    if operation in ('provider.read.wait', 'provider.read.sample') and isinstance(args.get('resource'), str):
        return ('fresh_provider', args['resource'])
    for field in ("resource_id", "resource", "lease_id", "lease", "stream_session", "session",
                  "provider_id", "provider"):
        value = args.get(field)
        if isinstance(value, str) and value:
            return (field.removesuffix("_id"), value)
    return None


def requires_witness(message, result):
    operation = (message.get("envelope") or {}).get("operation")
    if operation in REGISTRATION_WRITES:
        return True
    if operation in ("cap.acquire", "cap.renew", "cap.release", "cap.fenced", "cap.submit", "session.acquire",
                     "session.release", "robot.session.acquire", "robot.session.release", "delegation.stream_window.start"):
        return True
    return (operation == "cap.invoke" and isinstance(result, dict)
            and "relay" in str(result.get("contract", "")).lower())


def hands_out_work(message):
    operation = (message.get("envelope") or {}).get("operation")
    from .fresh_reads import OPERATIONS as fresh_operations
    return (operation in fresh_operations or message.get("type") in ("inspect", "capability_demand")
            or operation in ("provider.poll", "provider.claim", "stream.inspect", "stream.attach", "stream.resume"))


class ManagedExecution:
    def __init__(self, daemon):
        self.daemon = daemon
        self.store = daemon.app.stores["site"]
        self.reader_handles = []
        self.status_groups = {}
        self.status_tasks = set()
        self.reader_lock = threading.Lock()
        self.readers = ThreadPoolExecutor(max_workers=16, thread_name_prefix="controller-read",
                                          initializer=self.bind_reader)
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="controller-write",
                                         initializer=self.store.bind_writer)
        self.queue = asyncio.Queue()
        self.pending_submissions = {}
        self.writer_task = None
        self.transaction_finished = None
        self.keys = {}
        self.changed = asyncio.Event()
        self.witness_requested = asyncio.Event()
        self.acknowledged = asyncio.Condition()
        self.sequence = self.published = self.unscoped_witness = 0
        self.pending_witness = {}
        self.custody_unavailable = False
        self.activation_lock = asyncio.Lock()
        self.active_phase = False
        self.dirty_since = None

    def bind_reader(self):
        connection = self.store.bind_reader()
        with self.reader_lock:
            self.reader_handles.append(connection)

    def dirty(self, witnessed=False, keys=(), stream_keys=()):
        self.sequence += 1
        if witnessed:
            self.witness_requested.set()
            if keys:
                for key in keys:
                    self.pending_witness[key] = self.sequence
            else:
                self.unscoped_witness = self.sequence
        # Track stream admission changes without imposing a synchronous witness
        # or a resource-wide barrier on unrelated configuration and sensor writes.
        for key in stream_keys:
            self.pending_witness[key] = self.sequence
        if self.dirty_since is None:
            self.dirty_since = time.monotonic()
        self.changed.set()
        metrics.dirty(self.sequence)
        return self.sequence

    async def read(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.readers, fn, *args)

    async def status_read(self, envelope):
        # The next event-loop turn seals the group before SQLite opens its
        # snapshot. A later arrival always starts a new read, even if an old
        # group's database query is still running.
        auth = envelope.get("auth")
        if not isinstance(auth, dict):
            return await self.read(self.daemon.authority.call, envelope, False)
        scope = encode([envelope.get("site"), envelope.get("realm"), envelope.get("controller"),
                        auth.get("actor"), envelope.get("arguments")])
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        if scope not in self.status_groups:
            self.status_groups[scope] = []
            loop.call_soon(self.start_status_read, scope)
        self.status_groups[scope].append((envelope, future))
        return await future

    def start_status_read(self, scope):
        group = self.status_groups.pop(scope)
        task = asyncio.create_task(self.resolve_status_read(group))
        self.status_tasks.add(task)
        task.add_done_callback(self.status_tasks.discard)

    async def resolve_status_read(self, group):
        pending = [(envelope, future) for envelope, future in group if not future.done()]
        if not pending:
            return
        try:
            if len(pending) == 1:
                replies = [await self.read(self.daemon.authority.call, pending[0][0], False)]
            else:
                replies = await self.read(self.daemon.authority.call_status_group,
                                          [envelope for envelope, _ in pending])
        except Exception as error:
            replies = [error] * len(pending)
        for (_, future), reply in zip(pending, replies):
            if future.done():
                continue
            if isinstance(reply, Exception):
                future.set_exception(reply)
            else:
                future.set_result(reply)

    @asynccontextmanager
    async def serialize(self, key):
        if key is None:
            yield
            return
        slot = self.keys.setdefault(key, [asyncio.Lock(), 0])
        slot[1] += 1
        try:
            async with slot[0]:
                yield
        finally:
            slot[1] -= 1
            if not slot[1]:
                del self.keys[key]

    async def write(self, key, fn, *, message=None, check_dirty=False, deadline=None):
        queued_at = time.monotonic()
        band = metrics.current_band()
        envelope = (message or {}).get("envelope") or {}
        if (envelope.get("operation") == "cap.submit" and isinstance(envelope.get("id"),str)
                and isinstance(envelope.get("arguments"),dict) and isinstance(envelope["arguments"].get("operation"),str)):
            # cap.submit has an immutable operation/request identity and native
            # receipt reconciliation. Its authorized transaction can outlive a
            # proxy response deadline, without exposing work before witness.
            # Coalesce only byte-equivalent signed envelopes: never share a
            # result with an independently unauthenticated request.
            submission_key = digest([message.get("binding"), envelope])
            existing = self.pending_submissions.get(submission_key)
            if existing is not None:
                return await asyncio.shield(existing)
            admission = getattr(self.daemon, "_admission", None)
            configured = getattr(self.daemon, "config", {}).get("admission_band_limits", {}).get("submission", 32)
            limit = min(getattr(admission, "limit", 64), configured)
            if len(self.pending_submissions) >= limit:
                raise Fault("Native submission admission is full; retry the same identity", 429)
            future = asyncio.get_running_loop().create_future()
            self.pending_submissions[submission_key] = future
            def settled(done):
                if self.pending_submissions.get(submission_key) is done:
                    self.pending_submissions.pop(submission_key, None)
                # A disconnected caller may no longer await this result.
                # Native receipt/operation status remains authoritative.
                if not done.cancelled():
                    done.exception()
            future.add_done_callback(settled)
            # Global writer still serializes every transaction; no per-resource
            # lock is retained by a disconnected RPC. The native acquire,
            # authorization, effect guard and witness checks remain unchanged.
            self.queue.put_nowait((future, fn, message, check_dirty, None, band, queued_at))
            if self.writer_task is None or self.writer_task.done():
                self.writer_task = asyncio.create_task(self.drain())
            return await asyncio.shield(future)
        async with self.serialize(key):
            future = asyncio.get_running_loop().create_future()
            self.queue.put_nowait((future, fn, message, check_dirty, deadline, band, queued_at))
            if self.writer_task is None or self.writer_task.done():
                self.writer_task = asyncio.create_task(self.drain())
            return await future

    async def drain(self):
        loop = asyncio.get_running_loop()
        while not self.queue.empty():
            future, fn, message, check_dirty, deadline, band, queued_at = self.queue.get_nowait()
            if future.cancelled():
                continue
            try:
                if deadline is not None and time.monotonic() >= deadline:
                    raise Fault("Managed controller request expired before dispatch", 503)
                self.daemon.require_effect()
                self.transaction_finished = loop.create_future()
                def transaction():
                    metrics.writer_started(band, queued_at)
                    self.daemon.require_effect()
                    with self.store.effect_guard(self.daemon.require_effect) as changed_fences:
                        result = fn()
                    changed = changed_fences['changed'] or (check_dirty and self.daemon.authority.checkpoint_is_dirty())
                    return result, changed, changed_fences
                result, changed, changed_fences = await loop.run_in_executor(self.writer, transaction)
                witness = changed_fences['critical'] or requires_witness(message or {}, result)
                keys = changed_fences['keys'] | self.scope_keys(message or {}, result)
                # A provider may execute immediately after receiving its claim.
                # Fence the action transition itself, including retries while its
                # checkpoint is pending. A new request receipt alone isn't a new claim.
                if not witness and (message or {}).get('envelope', {}).get('operation') == 'provider.claim':
                    claim_key = ('operation', result['id'])
                    if result.get('state') == 'claimed' and claim_key in changed_fences['keys']:
                        witness, keys = True, {claim_key}
                sequence = (self.dirty(witness, keys, changed_fences['stream_keys']) if changed
                            else self.required_witness(keys))
                if not future.done():
                    future.set_result((result, sequence, witness))
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
            finally:
                if self.transaction_finished is not None:
                    self.transaction_finished.set_result(None)
                    self.transaction_finished = None

    @staticmethod
    def scope_keys(message, result):
        args = (message.get("envelope") or {}).get("arguments") or message.get("scope") or {}
        operation = (message.get("envelope") or {}).get("operation")
        if (operation == "cap.renew" and isinstance(result, dict) and result.get("read_registration")
                and result.get("state") == "bound" and result.get("generation") == args.get("generation")):
            # Witness the heartbeat receipt. Actual guard, lease and idle clock changes
            # are recorded independently by the transaction's change observer.
            return {("read_renewal", args["lease"])}
        if operation in REGISTRATION_WRITES or operation == "cap.registrations":
            if operation == "cap.offer":
                contracts = [args["contract"]]
            elif operation == "cap.publish":
                contracts = [row["contract"] for row in result["offers"]]
            elif operation == "cap.withdraw":
                contracts = args["registrations"]
            else:
                contracts = args["contracts"]
            return {("offer", digest([args["provider"], contract, args["resource"]]))
                    for contract in contracts}
        keys = set()
        for row in (message, args, result):
            if not isinstance(row, dict):
                continue
            for field in ("resource", "lease", "session", "operation"):
                value = row.get(field)
                if isinstance(value, str) and value:
                    keys.add((field, value))
        if isinstance(result, dict) and isinstance(result.get("id"), str):
            # The returned object may be a lease, an action or a stream.
            for field in ("lease", "operation", "session"):
                keys.add((field, result["id"]))
        return keys

    @staticmethod
    def action_keys(message, action):
        # A sibling lease can allocate the next resource generation while this
        # slot still holds an independently witnessed action. Check the guard
        # installed for this lease and the shared admission records directly.
        lease, resource = action["lease"], action["resource"]
        provider, contract = action["provider"], action["contract"]
        keys = {("operation", action["id"]), ("lease", lease),
                ("guard", action.get("guard") or resource), ("stream_config", resource),
                ("offer", digest([provider, contract, resource])), ("credential", provider),
                ("fresh_contract", contract), ("fresh_allocation", "current"),
                ("fresh_protection", digest([contract, resource]))}
        if not action.get("guard"):
            # Older action receipts lack a slot key. Keep the broad resource
            # fence until a newly dispatched action records its own guard.
            keys.add(("resource", resource))
        actor = ((message.get("envelope") or {}).get("auth") or {}).get("actor")
        if actor:
            keys.add(("credential", actor))
        return keys

    @staticmethod
    def stream_keys(message, grant):
        # The resource generation floor only allocates future guards. A bound
        # stream is governed by its own slot and the leases sharing that slot.
        keys = {("session", grant["id"]), ("guard", grant["guard"]),
                ("stream_config", grant["resource"])}
        if grant.get("contract"):
            keys.add(("offer", digest([grant["provider"], grant["contract"], grant["resource"]])))
        else:
            # Archived grants can predate contract identity and per-slot metadata.
            keys.add(("resource", grant["resource"]))
        for lease in (grant["lease"], *grant.get("consumers", [])):
            keys.update((("lease", lease), ("stream_lease", lease)))
        actor = ((message.get("envelope") or {}).get("auth") or {}).get("actor")
        keys.update(("credential", identity) for identity in (actor, grant["server"], grant["provider"])
                    if identity)
        return keys

    def required_witness(self, keys):
        return max([self.unscoped_witness] + [self.pending_witness.get(key, 0) for key in keys])

    async def handout(self, fn, message, deadline):
        # A SQLite commit may become visible just before the event loop marks
        # it dirty. Settle that short transaction before inspecting its fences.
        operation = (message.get("envelope") or {}).get("operation")
        while deadline is None or time.monotonic() < deadline:
            before = self.sequence
            result = await self.read(fn, message)
            current = self.transaction_finished
            if current is not None:
                await asyncio.shield(current)
            if self.published > before:
                # Publication trims acknowledged keys. Read the newer snapshot
                # if those keys could have disappeared while this read ran.
                continue
            if operation == "provider.poll":
                # The same provider may serve many robots. Leave unrelated
                # entries available while a specific grant is awaiting witness.
                result = dict(result)
                # Resources may expose multiple independent enforcement slots.
                # Only the returned lease and its actual guard govern this fence.
                result["fences"] = [lease for lease in result.get("fences", [])
                                    if self.required_witness({("lease", lease["id"]),
                                                              ("guard", lease.get("guard", lease["resource"]))}) <= self.published]
                stream_versions = [(item, self.required_witness(self.stream_keys(message, item)))
                                   for item in result.get("streams", [])]
                if any(version > self.published for _, version in stream_versions):
                    self.witness_requested.set()
                result["streams"] = [item for item, version in stream_versions if version <= self.published]
                result["actions"] = [item for item in result.get("actions", [])
                                     if self.required_witness(self.action_keys(message, item)) <= self.published]
                result["activations"] = [item for item in result.get("activations", [])
                                         if self.required_witness(self.scope_keys(message, item)) <= self.published]
                # A successful empty poll instructs the drive board to close
                # its live socket. A withheld grant is not a revocation. Let
                # the board retry without exposing any unwitnessed work.
                if (any(item.get("contract") == "device.outputs.stream:1" and version > self.published
                        for item, version in stream_versions)
                        and not any(result[k] for k in ("streams", "actions", "fences", "activations"))):
                    raise Fault("Witnessed work is pending", 503)
                return result
            is_stream = message.get("type") == "inspect" or operation in (
                "stream.inspect", "stream.attach", "stream.resume")
            keys = self.stream_keys(message, result) if is_stream else self.scope_keys(message, result)
            version = self.required_witness(keys)
            if version <= self.published and before >= version:
                return result
            if version > self.published:
                self.witness_requested.set()
            if not await self.wait_for(version):
                raise Fault("Witnessed work is pending", 503)
            # Reauthorize after waiting: a lease can be released or a credential
            # revoked while an earlier checkpoint is still being acknowledged.
        raise Fault("Managed controller request expired before dispatch", 503)

    async def wait_for(self, seq):
        async with self.acknowledged:
            try:
                await asyncio.wait_for(self.acknowledged.wait_for(lambda: self.published >= seq or self.custody_unavailable),
                                       self.daemon.config.get("witness_wait_s", 5))
                return self.published >= seq
            except asyncio.TimeoutError:
                return False

    async def confirm_completion(self, operation):
        # SQLite can expose the result to a reader just before drain() records
        # the writer's sequence. Never authorize removal of executor evidence
        # or reveal a final outcome on that local commit alone.
        current = self.transaction_finished
        if current is not None:
            await asyncio.shield(current)
        required = self.required_witness({("completion", operation)})
        if required > self.published and not await self.wait_for(required):
            raise Fault("Command completion is awaiting its durable checkpoint", 503)

    async def publisher(self):
        delay = 1
        while True:
            try:
                try:
                    await asyncio.wait_for(self.changed.wait(), 60)
                except asyncio.TimeoutError:
                    pass
                if not self.active_phase:
                    await asyncio.sleep(1)
                    continue
                if self.dirty_since is not None:
                    due = self.dirty_since + min(2, self.daemon.config.get("publish_debounce_s", 1))
                    if not self.witness_requested.is_set():
                        try:
                            await asyncio.wait_for(self.witness_requested.wait(), max(0, due - time.monotonic()))
                        except asyncio.TimeoutError:
                            pass
                    if self.witness_requested.is_set():
                        # Batch simultaneous grants for one short window without
                        # charging interactive calls the background debounce.
                        await asyncio.sleep(min(.025, max(0, due - time.monotonic())))
                async with self.daemon.lock:
                    self.changed.clear()
                    self.witness_requested.clear()
                    self.dirty_since = None
                    sequence = self.sequence
                    await asyncio.wait_for(self.daemon.publish(), 30)
                async with self.acknowledged:
                    self.custody_unavailable = False
                    self.published = sequence
                    self.pending_witness = {key: version for key, version in self.pending_witness.items()
                                            if version > sequence}
                    metrics.published(sequence)
                    self.acknowledged.notify_all()
                delay = 1
            except Exception as exc:
                if isinstance(exc, CustodyPending):
                    async with self.acknowledged:
                        self.custody_unavailable = True
                        self.acknowledged.notify_all()
                self.changed.set()
                await asyncio.sleep(delay)
                self.daemon.log_publication_failure(exc, delay)
                delay = min(30, delay * 2)

    async def close(self):
        if self.status_groups:
            await asyncio.sleep(0)  # Start already-admitted read groups before closing their pool.
        if self.status_tasks:
            await asyncio.gather(*self.status_tasks, return_exceptions=True)
        if self.writer_task:
            await self.writer_task
        await asyncio.get_running_loop().run_in_executor(self.writer, self.store.unbind_writer)
        self.readers.shutdown(wait=True, cancel_futures=True)
        for db in self.reader_handles:
            db.close()
        self.reader_handles.clear()
        self.writer.shutdown(wait=True, cancel_futures=True)
