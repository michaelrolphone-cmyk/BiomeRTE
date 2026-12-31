# Gateway source provenance

The gateway directory is synchronized with the authoritative hosted gateway
source from commit 00da76b404147902af5c8b23b2f6c490921b4686. That source
descends from the deployed version 83 baseline
e268e9b8dc170f6ac3a8beec2d16cf2d35ae6f32.

The older gateway directory omitted live maintenance, local controller routing,
provider placement, dispatch ownership, journal recovery, and dashboard code.
This synchronization preserves those deployed behaviors while adding controller
network observations to the existing registration.

The hosted source's tracked files are mirrored under gateway/. The local
gateway/.openai/hosting.json remains ignored and deployment-specific.
gateway/hosting.example.json preserves the required DB and JOURNAL_ARCHIVE
bindings with a placeholder project identifier. Production publication must
retain the selected Site's existing identity, audience, and environment.

Build the gateway before running its tests: bundle tests exercise the produced
Worker. CI follows the same order and supplies Python for the existing signed
native-call fixtures.

The root deploy/ and biomerte/ directories remain authoritative for installed
controller and gateway-link releases. gateway/deploy/ contains the hosted
source's historical client fixtures; synchronizing it does not replace the
current root controller deployment.

For network reporting and route-reference semantics, read
controller-address-registration.md and
../gateway/docs/controller-network-registration.md.

## Runtime release observations

For a managed site, `biome_status` reads `system.status` once. Its `components`
object contains `controller_app`, `service_daemon`, `checkpoint_helper`,
`heroku_gateway` and `cf_gateway`. Each entry has a full Git `commit` and
`image_digest` when its running component can attest to that value. Unknown
values are JSON null. An older daemon can still supply its available status
parts through read-only compatibility calls.

The controller application runs inside the authority daemon. Both use the
release marker embedded by the service-authority Docker build. The supervisor
sets `BIOME_SERVICE_IMAGE_DIGEST` from the immutable image it passes to Docker.
The independently started helper reports its own marker during its authenticated
phase exchange. Set its `BIOME_SERVICE_IMAGE_DIGEST` to the same immutable
digest used by its launcher. A helper deployed before this exchange reports
unknown values.

The Heroku process supplies its own build revision and its container digest
when available. The Worker bundle embeds the clean gateway checkout's Git
commit. A packaging system using a source export can supply `CF_GATEWAY_COMMIT`
from its checked-out immutable revision. Cloudflare Workers normally have no
OCI image digest. Only supply `CF_GATEWAY_IMAGE_DIGEST` when the deployment
has an actual OCI image receipt.

`biome_discover section=controllers` reports physical link heartbeats and a
separate `site_runtime` signed read, including the last successful full read
in Unix milliseconds. `default_reason` distinguishes the configured preference
from a live fallback. For the Mac/Pi installation, the Sites production variable
`LOCAL_CONTROLLER_ID` is `mac`. A preference-only change takes effect when
the current saved gateway version is deployed with the new environment revision.
