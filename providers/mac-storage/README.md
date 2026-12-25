# Mac workspace and sacred Pi backup

| Storage | BiomeRTE interface | Placement |
| --- | --- | --- |
| Sacred primary | Existing Pi `storage.file.*:1` resource | Authoritative 2 GiB volume, asynchronously copied to the Mac |
| Shared workspace | `storage.namespace.create:1`, the eleven `storage.file.*:2` operations, `storage.namespace.remove:1`, `storage.workspace.capacity:1` | Configured physically reserved local Mac image (98 GiB by default). Unreplicated. Available while the Mac, its mounted image and provider are online |
| Sacred backup | `storage.sacred.status:1` and the local recovery command | Separate, physically reserved 2 GiB Mac archive with verified generations |

The allocation uses GiB, matching the Pi volume. Filesystem overhead reduces usable workspace bytes. The capacity operation reports reserved, usable and available bytes. Lease capacity in discovery counts simultaneous calls.

## Use the workspace

Create a namespace with `{"namespace":"build-cache"}`. Open `{"namespace":"build-cache","path":"/example.bin","mode":"x+"}`, then pass that namespace and the returned handle to write, read and close. The read/write payload format is the same base64 representation as the Pi service. Paths, listing, handles, renames and the namespace root are scoped to one namespace. Traversal is rejected. Only an empty namespace can be removed. Namespaces separate project file trees; enrolled operators can deliberately select the same namespace to share it.

Acquire the selected contract and resource, wait for a bound lease, invoke with a unique operation ID and read `cap.status`. Check `result.ok` and `result.result` or `result.error`. Release the lease. Each offer includes an example. The file survives provider restarts and ordinary shutdowns but has no off-Mac replica.

## Replication and recovery

Every five minutes while the Mac login service is running, a pinned SSH connection pulls from a forced, read-only Pi command. The Pi checks the mount and volume UUID and snapshots its rollback-journal SQLite database under a read transaction. It releases the database before network transfer. The Mac reuses matching blocks from the previous copy, verifies changed blocks and the full SHA-256, checks SQLite integrity and foreign keys, and verifies the published archive candidate by restoring its latest database. It atomically replaces the archive only after these checks. An interrupted or rejected update leaves the last verified generation available. A daily full comparison verifies even an apparently unchanged source.

The archive retains the newest snapshot and up to 23 older distinct generations that fit. Failed syncs are retried by the login timer. Status reports the last successful check, last verification, timestamps, digest and generation history. A new write is protected on the Mac after a successful pull. Downtime lengthens that interval. SQLite snapshotting needs temporary space on the Pi and Mac. Neither temporary space nor the backup archive is exposed through the shared workspace.

From the Mac, recovery works while the Pi and controller are offline:

```sh
tool="$HOME/.local/share/biome-mac-storage/current/providers/mac-storage/backup.py"
python3 "$tool" list
python3 "$tool" restore "$HOME/restored-files.sqlite"
python3 "$tool" restore "$HOME/older-files.sqlite" --generation GENERATION_ID
```

Restore creates a new verified file and refuses an existing destination. Each generation is also a standard gzip-compressed SQLite file in `~/.local/share/biome-mac-storage/sacred-backups.tar`. Its `index.json` gives the archive member, original volume UUID and SHA-256. To return a restored copy to service, stop the Pi file provider, preserve its existing store, check the restored UUID against its manifest, and install the verified SQLite file onto the correctly mounted Pi volume before starting the provider. The Mac backup remains read-only to capability clients.

## Installation and dependencies

The Mac uses the enrolled terminal provider's OAuth transport and shared pooled worker. The Pi keeps its existing file provider. The controller must support versioned contracts, per-offer usage, capacity, and configuration. The Mac installer runs as the enrolled login user.

1. Install `source.py` as `~pi/.local/share/biomerte-file-storage/sacred-export.py` on the Pi. On the Mac create a private `~/.local/share/biome-mac-storage` and generate a dedicated Ed25519 key named `replica-key` there. Enroll its public key in the Pi account’s authorized keys, limited to `command="/usr/bin/python3 /home/pi/.local/share/biomerte-file-storage/sacred-export.py",no-agent-forwarding,no-port-forwarding,no-X11-forwarding,no-pty`. The private key stays on the Mac.
2. Pin the Pi SSH host key independently in the Mac storage directory’s `known_hosts` with the alias `biome-sacred-pi`. Set `replica.json` to `{"volume":"PI_VOLUME_UUID","hosts":["PI_ADDRESS","ProximityRF.local"]}`. Use the source UUID from the Pi file-storage manifest. The Mac must be able to reach Pi SSH.
3. Keep this checkout under a persistent path, with `current` in the Mac storage directory pointing to it. Run `python3 providers/mac-storage/volumes.py` from an unrestricted Mac login shell or launchd job. It provisions the fixed image and reserved archive once and checks their identities on restart. Then run `python3 providers/mac-storage/provider.py install`. This installs the storage and five-minute backup LaunchAgents.
4. On the Pi copy `primary.py` and `providers/pi-storage/usage.py` into the file-storage provider directory. Set its `replica-target.json` to `{"resource":"MAC_SACRED_RESOURCE"}` using the advertised Mac status resource. Install `sacred-file-offers.conf` in `/etc/systemd/system/biomerte-file-storage.service.d/` and reload systemd. The provider reads the classified manifest on each start and publishes through its enrolled identity. Run the metadata service once and restart the file worker when applying a new replica target. Existing five-minute metadata timers can continue to run the same idempotent local update.

## S3 access

Buckets and workspace namespaces share the same SQLite files on the enrolled
98 GiB image. Existing files in S3-compatible namespaces are immediately
readable. A normal object key maps to the same native path. Keys with empty
components, directory markers, and keys that collide with a file/directory
name use a flat S3-only entry in that namespace. Namespace names outside S3's
bucket naming rules remain accessible through the file contracts. The separate
2 GiB sacred backup is outside the S3 namespace.

Run `install_s3.py` with Python 3.10+ on the Mac. Pass `--controller-config`
with the enrolled controller's node.json, and `--storage-worker` with the
current storage LaunchAgent's Python executable when installing the capability
definitions. The installer requires the enrolled mount. It generates a private
AWS credentials file once and installs launchd jobs for the HTTP server and
outbound gateway connection. The Heroku gateway requires the corresponding
workspace S3 ingress release. The server and uplink start after login and
reconnect automatically. Mount identity is checked on every object request.

For a machine-key enrolled storage worker, extend enrollment before replacing
its LaunchAgent. As the Biome operator, define the two contracts using
`workspace_s3_config.definitions()` and `storage.OUTPUTS`. Register their
offers offline on the existing workspace resource and provider, with service
`workspace-storage` and capacity 16. Prepare a candidate with the Mac terminal
provider's `prepare-machine-key`. Bind it using `peer.bind_provider_key` with
the complete registered resource/contract set for this provider, including
the two new offers. Activate the candidate on the Mac, verify
`provider.auth_status`, then retire the superseded key. Use the existing
storage provider identity and ledger throughout. An unconfigured installation
continues to serve its original file and backup-status contracts.

Discover `storage.s3.endpoint:1` for the URLs, available storage, path addressing
and region. General S3 clients sign with region `us-east-1`. On the Mac:

```sh
export AWS_SHARED_CREDENTIALS_FILE="$HOME/.local/share/biome-mac-storage/s3.credentials"
export AWS_PROFILE=biome AWS_DEFAULT_REGION=us-east-1
aws --endpoint-url "http://$(scutil --get LocalHostName | tr A-Z a-z).local:9473" s3 ls
```

For S3Drive, enter the HTTPS gateway origin or the LAN host and port in the
endpoint field. Enter the bucket name separately and use region `us-east-1`.
Both listeners also accept previously issued URLs starting with `/s3`.

Use the same private profile on a trusted LAN client or with the HTTPS gateway
endpoint. A client without the shared key can invoke `storage.s3.presign:1`
with an operation, bucket, key, route (`lan` or `gateway`) and optional
`expires_s` (1–3600) to authorize one request type at one URL. Shared keys
and signed URLs grant access and should be distributed privately.

Supported operations include bucket create/list/head/delete/location,
ListObjects v1/v2 with prefixes and delimiters, object PUT/GET/HEAD/ranges,
metadata, copy, multi-delete, and multipart create/upload/list/complete/abort.
Incomplete uploads persist and can be listed and aborted. Multipart completion
may require temporary space on the volume. IAM, ACL changes, versioning and
bucket policy administration are outside this API. Use multipart transfers
for large remote objects. A single slow public request is subject to Heroku's
router timeouts.
