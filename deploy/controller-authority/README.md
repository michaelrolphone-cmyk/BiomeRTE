# Controller state migration

This utility prepares a single logical site authority from multiple native
controller stores. It does not deploy the authority, start the assistant, change
desired pause/resume state, or edit either source database.

Run source backup operations in the pinned Python 3.11 runtime container on
older hosts. Python 3.4 does not implement SQLite's backup API. A main SQLite
file copied while its WAL is active is not a complete backup.

## Preserve the source before adoption

1. Inventory both stores and arrange independent host recovery before changing
   native site admission.
2. Stop old native binaries and gateway event-delivery agents that do not
   implement the source freeze guard. Preserve the source home, complete site
   SQLite database and gateway event-delivery SQLite sidecar using the backup
   API. Each backup includes its committed WAL content. Freeze both writers
   before the final pair of backups; separate live backups are not an atomic
   cross-database snapshot.
3. Retain each original private backup. Copy its verified canonical source
   package, or the unchanged SQLite backups and manifest, to the other authorized
   host. Verify every byte and the original canonical digest. Keep enough disk
   headroom for source backups, chunked checkpoints and the restored runtime.
4. Review the collision plan. Resolve each ambiguous mutable record explicitly.
   Do not combine controller-local event sequences, receipt slots, or request
   identities by choosing the most recently timestamped row.
5. Produce an exact source freeze marker for each final backup, install the
   marker only at that source's native home, and start only the patched native
   runtime. Verify that site writes and site ticks are rejected while local
   maintenance remains available. A marker is not evidence that an earlier
   unpatched process stopped.
6. Export against those exact snapshots, reviewed plan and source markers.
   Bootstrap using the shared chunked checkpoint implementation. Do not send
   whole stores through a 32 MiB RPC body or through chat.
7. Verify both durable replicas, current ownership, original responsibility and
   run/action identities, source fences and current gateway routing before
   enabling ordinary admission. The worker's desired state must remain intact.
8. Retain the source backups and migration provenance. After new work commits,
   rollback must recover the latest authoritative checkpoint and generation
   floors; it must not reopen an older source snapshot for writing.

All files created by this utility are private, use exclusive creation, and
refuse to overwrite an earlier artifact. Source backup, inventory and snapshot
serialization use bounded row-sized memory. Perform the merge/export on the
host with adequate memory; values are shared by reference and JSON output and
hashing are streamed. Source payloads remain on authorized hosts.

## Commands

Create a WAL-safe backup and a manifest. This is read-only with respect to the
source database:

    python3 deploy/controller-authority/migrate.py backup \
      --home /private/source-home \
      --events-database /private/gateway-home/events.sqlite \
      --output /private/migration/pi.sqlite \
      --manifest /private/migration/pi-backup.json

The manifest includes the backup filename, byte hash, canonical record digest,
per-kind counts and state counts. Keep the copied manifest beside the unchanged
backup filename. The planner accepts those manifests directly, avoiding a
second full JSON snapshot on the small host. With --events-database, it also
creates pi.events.sqlite beside the site backup and binds that sidecar's byte
hash, canonical digest and table counts. Locate the actual native gateway
--key directory: its events.sqlite is a different database from site.sqlite.
Do not read or print the key file. The sidecar path must be observed, not guessed.

The plan requires an explicit observation of subscriptions, receiver_receipts
and failed_events for every source. An omitted sidecar is a blocker, not proof
of zero receivers. The snapshot command is a site-only diagnostic and cannot
produce an admissible migration plan by itself. Keep the manifest and both
unchanged SQLite filenames in one private directory.

A target file declares a separately provisioned logical identity:

    {
      "service_id": "controller-runtime",
      "authority_id": "<new logical authority fingerprint>",
      "site": "<existing site>",
      "controller_aliases": ["<pi fingerprint>", "<mac fingerprint>"]
    }

Physical controller identity cloning is rejected. Both original controller IDs
are signed routing aliases; they are not independent write authorities.

A policy can retire a proven inactive secondary event domain and explicitly
select a source for individual ambiguous records:

    {
      "retire_event_sources": ["<mac fingerprint>"],
      "resolutions": [
        {"kind": "definitions", "id": "<exact process>", "source": "<pi fingerprint>"}
      ]
    }

Event-domain retirement is rejected if that source has subscriptions,
nonterminal runs, assistant execution records or unresolved waits. The only
wait exception is an answered human wait with its answer retained and an exact,
present terminal run in the same source. Both record IDs must match their keys.
The wait and run remain unchanged as historical records; no cleanup is needed
to obtain eligibility. Open waits, nonhuman waits and missing or nonterminal
run references remain blockers. Exact original events, counters and displaced
values remain in the provenance archive, with each source alias's event history
and cursor mapping preserved. Do not retire an active domain simply to make a
plan pass.

    python3 deploy/controller-authority/migrate.py plan \
      --source /private/migration/pi-backup.json \
      --source /private/migration/mac-backup.json \
      --baseline "<pi fingerprint>" \
      --target /private/migration/target.json \
      --migration-id controller-runtime-20261120 \
      --policy /private/migration/policy.json \
      --output /private/migration/plan.json

A newly provisioned Site operator proxy must also be declared in the reviewed
policy. The target remains the four-field logical identity declaration above.
Add an explicit fresh destination enrollment:

    {
      "retire_event_sources": [],
      "resolutions": [],
      "operator_enrollments": [{
        "actor": "<public-key fingerprint>",
        "public_key": "-----BEGIN PUBLIC KEY-----\\n...\\n-----END PUBLIC KEY-----\\n",
        "label": "Site controller operator proxy",
        "actor_alias": "admin"
      }]
    }

The planner verifies the RSA public-key fingerprint, accepts exactly one public
PEM, and rejects private/trailing key material, duplicate actors, unknown
fields, or any matching peer ID in either source, including a revoked peer.
A collision cannot be hidden by choosing another source or retiring an event
domain. The deterministic destination peer has `scopes: []` and
`enabled: true`; only the separately configured managed operator role gives
it site administration authority. Source rows and backup bytes remain
unchanged. The declaration, exact admin alias and peer digest are part of the
reviewed plan and retained migration provenance.

Before creating checkpoint files, bootstrap verifies the exported state digest,
the enrollment declaration against provenance and the exact new peer row.
The helper configuration's `operator_actors` and `operator_actor_aliases`
must exactly match the reviewed declarations. Extra inherited peers cannot be
silently elevated. Keep the operator private key in its existing private
provisioning files; only the public PEM belongs in this policy. Create a new
reviewed plan after adding or changing an enrollment. Do not edit exported
records or a signed bootstrap packet to insert a peer afterwards.

The plan includes complete source inventories and hashes, deterministic
collision decisions and unresolved blockers. It contains no record payloads.
Recreate a new plan artifact after reviewing new explicit resolutions.

    python3 deploy/controller-authority/migrate.py marker \
      --source /private/migration/pi-backup.json \
      --target /private/migration/target.json \
      --migration-id controller-runtime-20261120 \
      --output /private/migration/pi-controller-authority.json

Repeat marker preparation for the other source. Install and verify source
fencing using the deployment procedure, then export:

    python3 deploy/controller-authority/migrate.py export \
      --source /private/migration/pi-backup.json \
      --source /private/migration/mac-backup.json \
      --plan /private/migration/plan.json \
      --marker /private/migration/pi-controller-authority.json \
      --marker /private/migration/mac-controller-authority.json \
      --output /private/migration/bootstrap-state.json

For the actual helper bootstrap, replace the export command with bootstrap and
add --config /private/migration/staging-helper.json. Use a fresh checkpoint_db
path in that private configuration, the final logical service scope and the
same checkpoint key that both helpers will use. This command writes each
kind/hash-prefix shard directly into the staging checkpoint chunk store, then
signs a small root manifest. The --output file is the root packet; the adjacent
checkpoint SQLite and its .chunks directory contain the durable payloads.
Transfer and verify the complete staging store on both hosts. The bootstrap
command rejects an existing checkpoint path and never modifies a live helper.

Export and bootstrap reject a changed source, modified plan, unresolved collision, missing
marker or marker bound to a different source digest. Its output contains state
and authorization for CheckpointStore.bootstrap; use the runtime's chunking
layer for distribution.

## Private source transfer through the existing helper transport

A detached source package is not a runtime checkpoint. It preserves original
canonical records and all three event-delivery tables, compresses a JSON-lines
stream directly into bounded 256 KiB content-addressed blocks, and signs the
inventory, stream digests and block descriptors with the original controller's
node key. Packing uses row-sized memory and does not write a full JSON snapshot.
The existing SQLite backups remain unchanged.

Stage only the new controller service's own authenticated helpers and exact
current preparation binding. Keep its authority child unadmitted. Never reuse
a relay service's grant. Existing helper chunk-get/put/missing allow detached
blocks within that scope; installing a head is a separate operation. Do not
publish any checkpoint while staging these source blocks: unreferenced blocks
older than 600 seconds are eligible for collection after a publication.

On the source host, place the small manifest beside the helper chunk directory:

    python3 deploy/controller-authority/source_chunks.py pack \
      --home /private/source-home \
      --source /private/migration/pi-backup.json \
      --chunks /private/new-helper/checkpoints.sqlite.chunks \
      --output /private/new-helper/pi-source.json

The command prints only the original source fingerprint/digest, compressed byte
count, block count and one manifest-chunk digest. The private packet includes
the source public key; no private identity key is copied. This packet cannot be
passed to CheckpointStore.install or bootstrap as a runtime checkpoint.

On the larger destination host, use its private coordinator transport
configuration, the observed remote helper worker/incarnation, and the exact
current preparation binding. The binding file contains a private grant token;
never print it or place it in version control.

    python3 deploy/controller-authority/source_chunks.py pull \
      --manifest-digest "<observed source manifest SHA256>" \
      --source-node "<original pi fingerprint>" \
      --config /private/new-helper/service.json \
      --worker /private/migration/pi-helper-worker.json \
      --binding /private/migration/preparation-binding.json \
      --chunks /private/migration/pi-source.chunks \
      --output /private/migration/pi-source.json \
      --receipt /private/migration/pi-source-verified.json

Pull uses the existing HTTPS service-checkpoints/chunk-get endpoint. Every
reply must match the source helper identity, incarnation, live preparation
binding and gateway epoch. It verifies the pinned manifest digest and source
signature, every block hash/length, both compressed and decoded stream hashes,
all canonical records, and all event table counts/digests. Interrupted copies
resume from verified local blocks. A successful receipt explicitly records
that no runtime head was installed and effect admission did not change.

The planner accepts pi-source.json through the ordinary --source argument.
Perform loading and merging on the larger host; the planner retains parsed
records in memory. The compressed package remains a private source backup.
Native host recovery credentials and service configuration are separate private
recovery material; they are not embedded in this application-state package.

## Freeze and verify through independent maintenance

The source-fence installer closes the hash-to-marker race by holding SQLite
BEGIN IMMEDIATE while streaming the current canonical digest and atomically
installing the complete marker. Patched native stores recheck their admission
guard after obtaining that same write lock. No canonical database row changes.

    python3 deploy/controller-authority/deploy.py freeze \
      --home /private/source-home \
      --marker /private/migration/source-controller-authority.json \
      --receipt /private/migration/source-marker-installed.json

An earlier unpatched process must already be stopped; this utility cannot make
it honor a guard it does not implement. The receipt therefore explicitly says
runtime_admission_verified=false. Verify actual guarded native calls separately. Stop the old native gateway
agents before the final event sidecar backup, and restart only code that applies
the source marker to site event subscriptions, Grok mutations and delivery.
Local subscriptions remain with the native host.

On each host, verify the independently observed root reference and every
content-addressed block/shard before admission or takeover qualification:

    python3 deploy/controller-authority/deploy.py verify-replica \
      --config /private/helper/service.json \
      --expected /private/migration/current-checkpoint-reference.json \
      --receipt /private/migration/replica-verified.json

The expected input is either an exact service_id/sequence/digest reference or
the initial signed root packet. Verification authenticates scope and signature,
checks the expected current head, reads all blocks, verifies each shard digest
and canonical kind/ID/prefix ordering, and reports only counts/hashes. It never
installs, advances, restores or starts the authority.

Visible unfinished session reservations, ownership handoffs or external
pending request receipts block migration. Also inspect and back up the source
coordination sidecar through independent maintenance; a site-only inventory
does not prove that sidecar has no undelivered packages.

## Merge rules

- Equal and disjoint records retain their exact identities and values.
- Content-addressed artifact bytes must agree with their digest. Durable upload
  lifetime wins over a transient copy of the same bytes.
- Document heads are reconstructed from retained revision DAGs. Missing head
  revisions block the plan; no new revision is fabricated.
- Writer and physical generation floors only increase.
- Equivalent ordinary receipts coalesce. Ambiguous ordinary receipts retain
  both originals and receive a durable _controller_receipt_conflicts marker;
  native command admission must reject replay independently of ordinary receipt
  retention.
- Ordered receipts preserve the greatest sequence. Different results at the
  same greatest sequence receive a _controller_receipt_stream_conflicts
  marker and have no replayable result. Admission rejects requests at or below
  that conflict floor.
- Action, lease, run, work, provider, definition and other mutable collisions
  need exact source choices. Every displaced original is preserved in
  _controller_migration_archive.
- Retiring a secondary event domain preserves its original events, delegation
  history and local cursor metadata. Indexed _controller_source_events and
  _controller_source_delegation_events retain each alias's original history;
  _controller_source_feeds binds its old high-water mark and retention floor to
  the adopted logical high-water mark. Runtime alias feeds continue old numeric
  cursors and translate future logical sequence numbers. Historical secondary
  events are not emitted into the primary's active event stream.
- Native gateway subscriptions, receiver receipts and failed deliveries retain
  every original SQL column, including callback signing keys, owner/grant,
  generation, expiry, cursor and retry state. Canonical identities include the
  original controller alias, so equal native IDs from two sources remain
  distinct. Site receivers move to the logical runtime without registration or
  challenge replay. Identifiable local receiver state remains native and is
  also retained in provenance.
- Migration does not declare uncertain effects successful, assign replacement
  operation IDs, resume a paused assistant, or reset fencing generations.

The durable conflict checks must be deployed with this migration. A tombstone
alone is insufficient because ordinary receipt retention can later remove it.

## Tests

Run the focused suite in the physical development workspace:

    python3 -m unittest discover -s tests -p test_controller_state_migration.py
    python3 -m unittest discover -s tests -p test_controller_source_transfer.py
    python3 -m unittest discover -s tests -p test_controller_state_deployment.py

Cases cover WAL-safe backup, source immutability, streaming snapshot/hash
equivalence, preservation of paused state and source records, explicit mutable
conflicts, event-domain blockers, receipt conflict quarantine, monotonic floors,
DAG reconstruction, exact marker/plan binding, event sidecar byte binding,
source-alias cursor continuity, exact receiver-column preservation and private
exclusive outputs.
Detached-transfer cases cover original signatures, corrupted/missing blocks,
stream limits, exact receiver preservation, private manifest loading, interrupted
copy resumption and stale helper/grant rejection. Runtime admission and two-host
takeover tests remain separate requirements.


## SQLite placement for concurrent managed reads

The managed site database uses SQLite WAL by default. The host-shared Mac
database uses `BIOME_SITE_ROLLBACK_JOURNAL=1` because WAL relies on SQLite
shared memory. The adapter and child can instead share native Docker storage.
For a staged service, a host's state binding accepts a Docker volume name and
a WAL selection, for example:

    {"role":"state","service_id":"site-controller","volume":"site-controller-mac","sqlite_journal":"wal"}

Use the exact service ID and binding name from the desired manifest. Mount the
same named volume at the authority state path in the host's checkpoint helper
and set its `BIOME_SITE_ROLLBACK_JOURNAL=0`. The runner selects WAL for the
child on that host. Existing host-path bindings keep their journal selection.
During a move, drain the existing owner and restore the exact witnessed
checkpoint through the helper before the supervisor admits the replacement.

## Signed reads on the LAN

A managed authority can serve site reads over HTTPS directly to an enrolled
local client. Enable the listener on each eligible host in its service config.
Use that host's private address for the advertised URL. For example, a service
using the container's bridge network could use the following configuration.

```json
{
  "controller_read_lan": {
    "url": "https://192.168.1.65:8873",
    "bind": "0.0.0.0",
    "cert_file": "/config/tls.crt",
    "key_file": "/config/tls.key"
  }
}
```

Publish container port 8873 on the intended private host interface, for example
`{"container":8873,"host":8873,"listen":"192.168.1.65"}`. When running directly
on the host, omit `bind` to bind the advertised IP. The certificate and key must
be readable by the authority container. Omitting `controller_read_lan` leaves
the optional listener disabled.

Read `system.info.controller_read_lan` from the result of a signed `system.info`
call through the existing trusted controller connection. The same object is
available under `controller.controller_read_lan` in the `system.status` result.
Use its full URL and SHA-256 certificate fingerprint together. Refresh discovery
after a placement change or certificate rotation. The LAN handler accepts the
same site envelope and requires an enabled peer enrolled for that operation.
For example, inside an async Python client with an existing aiohttp session,
site identity, actor fingerprint, and signing key:

```python
from uuid import uuid4
from aiohttp import Fingerprint
from biomerte.identity import sign

endpoint = info_result["controller_read_lan"]
body = dict(site=site_id, realm="site", operation="system.info", arguments={}, id=uuid4().hex)
message = dict(body, auth=dict(actor=actor, signature=sign(signing_key_path, body)))
async with session.post(endpoint["url"], json=message, allow_redirects=False,
                        ssl=Fingerprint(bytes.fromhex(endpoint["cert_sha256"]))) as response:
    response.raise_for_status()
    snapshot = await response.json()
```

The response contains `result`, `freshness` and the last observed placement
`fence`. An active grant produces `freshness: current`. On coordinator
connection loss, an already activated controller can still return an authorized
SQLite snapshot with `freshness: degraded_snapshot` after its grant expires.
A known superseded placement or a controller still preparing returns 503.
Saturated read admission returns 429. Use the existing controller connection
for writes, provider work polling and stream attachments.

### Prebuilding a private controller standby

The helper and authority can mount an offline SQLite seed during a planned host transition. Keep the private seed on a separately provisioned ext4 filesystem, outside the current authority home and outside any served file directory. The example paths below are container paths. The operator obtains the exact digest from the authenticated checkpoint witness. A retained historical digest works as a starting point while the replica catches up.

```sh
python -m biomerte.controller_prestage --config /config/service.json \
  --standby-home /standby/controller --checkpoint-digest "$WITNESS_DIGEST" \
  --initialize --reserve-mib 512
```

If a closed SQLite copy from an earlier standby is available, add `--source-database /offline-copy/site.sqlite` during initialization. The command copies it through SQLite's backup API, then reconciles every local row against the signed root. A successful bootstrap creates a private seed and its own shard catalogue. The reference helper and its checkpoint database remain readable throughout. The source replica must already hold the selected signed manifest and the referenced immutable blocks.

To refresh, run the command with a newly selected digest and omit `--initialize`. Each call admits up to 128 changed or removed shards and 8 MiB of combined old and new shard bytes by default. Use `--batch-shards` and `--batch-mib` to choose the budget. A single shard larger than the byte allowance requires a higher explicit budget. Repeat while `remaining_shards` is positive. A newer signed target can supersede an unfinished older target. With an unchanged target, the command reads the signed manifest and reads zero block bodies. The operation produces no worker custody, readiness, freshness, or activation receipt.

After checking free space and fencing the previous owner through normal deployment, mount the completed private seed directory as the configured authority home for **both** the updated helper and authority, with the original private-identity binding at its configured absolute path. Use a fresh controller grant at handover. Ordinary preparation claims the directory against future offline writers, restores the currently selected witness with full signed-block and actual-SQL-byte verification, rechecks the grant and exact witness acknowledgement, and records the ordinary prepare receipt. A staged catalog alone cannot authorize service. The initial bootstrap, bounded private refresh, and complete verification during ordinary preparation have separate costs.

For a planned exact-root handoff, configure `controller_seed_seal_dir` as a separate, private mode-0700 directory outside the seed. The offline command needs write access there. The helper needs read access to the same receipts and the enrolled checkpoint credential.

```sh
python -m biomerte.controller_prestage --config /config/service.json \
  --standby-home /standby/controller --checkpoint-digest "$WITNESS_DIGEST" --seal
```

Sealing reconciles the normal lifecycle and position projections, closes the WAL, and verifies every signed block, shard and actual SQLite record under an exclusive writer lock. It writes an HMAC-authenticated receipt for the whole closed SQLite byte image and exact scoped checkpoint. During ordinary prepare, a matching seed is hashed again in ordered 1 MiB groups with up to four hashing workers and six buffers. The helper holds the SQLite exclusive lock until the witness acknowledges the selected checkpoint and the prepare receipt is durable. Changed database bytes, an invalid seal, or a different witness select ordinary full reconciliation. A failed binding, grant, or witness check cannot establish readiness. Keep the private seed offline until the deployment handover and give both helper and authority a writable mount after claiming it.

### Install a shared private standby mount

Both the always-running helper and the supervisor's grant-owned child must see the same local standby directory. The shared service manifest names a logical binding. Each host supplies its own storage behind that binding. On the Mac this can be a named native Linux Docker volume. On the Pi it can be a private directory on a provisioned ext4 filesystem.

Generate the host's deployment inputs from its enrolled service config and the current shared manifest. The command writes a new private staging directory under the chosen parent and prints its path.

```sh
python deploy/controller-authority/standby_config.py \
  --service-config /private/controller/service.json \
  --manifest /private/controller/manifest.json \
  --host-settings /private/supervisor/host-settings.json \
  --volume controller-standby-private \
  --output-parent /private/staging
```

For a host bind, use `--source /mnt/controller-standby/private` in place of `--volume`. Provision the volume or directory on that host first. The generated `helper-mount.json` and `manifest.json` select the same writable `/controller-standby`. The original authority home remains the recovery fallback. `service.json` enables standby selection for that host. Existing local controller settings and unrelated supervisor bindings are preserved.

Stage the matching helper image and mount on every eligible host before declaring the new manifest. Apply the generated host settings through the existing supervisor installer and use the ordinary manifest declaration with its current expected revision. Use a helper and authority image from the same qualified release. A declaration can then move between hosts without changing a mount by hand.

## Install the standby mount on an enrolled checkpoint helper

Prepare one private bundle per host with `standby_config.py`. Provision the
named volume or bind directory on that Docker host first. Use a release of
the helper and authority that supports `controller_standby_root`. Stage the
replacement against the enrolled helper's actual name and, for an image
upgrade, the installed immutable helper image ID.

    python3 deploy/controller-authority/helper_mount.py stage \
      --name biomerte-controller-state --bundle /private/controller-standby-bundle \
      --image sha256:<installed-helper-image-id>

The stage checks the enrolled worker, service, authority, private configuration
and the grant-owned child's host binding. It creates a stopped replacement,
inspects its writable `/controller-standby` mount, and leaves the original
helper and its configuration in service. The same-image default retains its
current image. Run on the Docker host where the inspected private configuration
bind is accessible. An older host can run the command inside its pinned Python
runtime with `--socket /var/run/docker.sock`, the private configuration and
bundle directories, and the standby bind source at their original host paths.

Stage each host, then install its matching `host-settings.json` with the
ordinary supervisor installer. In the coordinated rollout window, apply the
helper change and the bundle's matching authority manifest using the normal
desired-service update and its expected prior revision. The helper command
only manages its local helper. Keep a deliberately held helper stopped until
its disk and custody checks allow it to rejoin.

    python3 deploy/controller-authority/helper_mount.py apply \
      --name biomerte-controller-state --bundle /private/controller-standby-bundle

Apply verifies that the staged configuration, image, mounts, ports, networks
and original running state still match. The private bundle retains the exact
original service configuration and container ID. The original container remains
stopped with restart disabled. Keep both the original and the private bundle
until rollback is no longer required. To discard staging or undo an interrupted
or finished helper cutover, use the same bundle.

    python3 deploy/controller-authority/helper_mount.py rollback \
      --name biomerte-controller-state --bundle /private/controller-standby-bundle

Rollback restores the original restart policy, running state and private
configuration. If the desired authority manifest was also changed, coordinate
that separate change through its supervisor and verify the current witnessed
state before returning the earlier authority to service.

Normal preparation stops the private update process before selecting a recovery target. It publishes a grant-bound home selection only after the ordinary exact checkpoint prepare has committed. On restart, a helper can complete an interrupted pointer installation from the matching durable prepare and signed intent. An authority holds its selected slot's shared directory lock throughout its lifetime. An old child still using a slot therefore prevents its reuse even after another grant is active. If a private slot is unavailable, the existing witness, archive and full restoration procedure can use the configured original authority home, subject to the filesystem reserve.

If the witness advances just before handover, the helper can authenticate the prior sealed SQLite bytes and apply a bounded delta to the new signed checkpoint. Every unchanged shard must have the same complete signed descriptor, including its ordered block digests and sizes. Every changed shard is read and validated in full, and deleted shards remove the corresponding local rows. The exclusive SQLite writer lock survives the durable delta commit and the subsequent grant, witness and receipt checks. A changed-file fingerprint, missing prior proof, or delta beyond the configured batch size selects ordinary complete reconciliation. Automatic mode keeps one independent seal receipt per physical slot.
