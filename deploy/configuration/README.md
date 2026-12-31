# Deploy the configuration service

Run a single writer on a durable Docker host. The configuration API and its signed BiomeRTE capability worker share one container. The named volume `biomerte-configuration-data` holds the database, encryption key and worker ledger. Retain the complete volume across upgrades. Take a consistent backup of the entire volume and store it under the same access controls as the bootstrap. A second writer on another host requires explicit transfer of the state and provider identity after the first writer stops.

Prepare private bootstrap material **outside the repository**. Use the TLS name or address clients will reach. The site ID is the existing authority's site identifier. For example:

```sh
export BIOME_CONFIG_HOME="$HOME/.local/share/biomerte-configuration"
python3 deploy/configuration/prepare.py \
  --directory "$BIOME_CONFIG_HOME" --site "$SITE_ID" \
  --controller-url "$CONTROLLER_ORIGIN" --public-url "$CONFIG_ORIGIN" \
  --reader-namespace stream-router --reader-namespace rover \
  --reader-namespace 'git.mcp.call:1'
```

The generated `runtime/ca.pem` is the public trust anchor for this service. Distribute it to clients through a trusted channel. Enrollment uses the dedicated public RSA identity in `runtime/provider.pub`. Distribute each consumer's file from `readers/` privately. Keep the global credentials at `runtime/read.key` and `runtime/write.key` with the operator. The host bootstrap directory is private. Grant the container read-only access to the `runtime/` subdirectory. Optional `--controller-ca` sets trust for a private controller. Optional repeatable `--tls-name` adds certificate names. Renew the server's one-year TLS certificate before expiry using the CA key under `private/`.

Build from the desired commit with the repository image catalog (or run this in a clean checkout):

```sh
revision=$(git rev-parse HEAD)
docker build -f deploy/configuration/Dockerfile \
  --label "org.opencontainers.image.revision=$revision" \
  -t "biomerte-configuration:$revision" .
export BIOME_CONFIG_IMAGE=$(docker image inspect --format '{{.Id}}' "biomerte-configuration:$revision")
docker run --rm --network none "$BIOME_CONFIG_IMAGE" check
docker run --rm --network none --entrypoint python \
  -v "$BIOME_CONFIG_HOME/runtime:/config:ro" "$BIOME_CONFIG_IMAGE" \
  -m biomerte.configuration_provider enrollment --config /config/provider.json \
  --public-key-file /config/provider.pub
```

Submit each emitted `operation`, `arguments` and `request_id` to the site realm as an operator, in order, then start the service. The worker signs its own registration and lease traffic. The enrollment command prints only public definitions, offers and the public key.

```sh
# Set to the LAN address for LAN clients, or 0.0.0.0 for loopback and LAN.
export BIOME_CONFIG_BIND=127.0.0.1
docker compose -f deploy/configuration/compose.yaml up -d
curl --cacert "$BIOME_CONFIG_HOME/runtime/ca.pem" https://localhost:8788/healthz
```

For a LAN-only bind, use the advertised origin for the health check. The service always uses TLS and defaults to publishing on loopback. Reuse the bootstrap and volume when replacing the container with a qualified image. Run Compose with the previous immutable image ID to roll back the binary. Follow the migration instructions for each consumer before retiring its former private settings.

### Host-backed storage

A host with a full Docker VM disk can place the service's database on a dedicated host directory. Use this option on the initial deployment or transfer a complete, quiesced state directory including its storage key before switching an existing service. The container is the sole SQLite user. Create the directory on a local filesystem that supports durable writes and SQLite file locking.

```sh
mkdir -p "$BIOME_CONFIG_HOME/state"
chmod 700 "$BIOME_CONFIG_HOME/state"
export BIOME_CONFIG_UID=$(id -u) BIOME_CONFIG_GID=$(id -g)
docker compose -f deploy/configuration/compose.yaml -f deploy/configuration/host-state.yaml up -d
```

Run under the unprivileged owner of that directory. Keep both Compose files and the same uid/gid for subsequent upgrades, backups and restarts.

### Upgrade an existing two-contract provider

The initial public-only release bound its signing key to two contracts. To add the encrypted read contract, retain the provider ID and state and enroll a separate signer. The following commands stage and verify the candidate while the existing worker is still running:

```sh
python3 deploy/configuration/upgrade_signer.py stage --directory "$BIOME_CONFIG_HOME"
provider() {
  docker run --rm -v "$BIOME_CONFIG_HOME/runtime:/config:ro" \
    --entrypoint python "$BIOME_CONFIG_IMAGE" -m biomerte.configuration_provider "$@"
}
provider registrations --config /config/provider.next.json
```

Invoke the emitted `cap.registrations` request as an operator. Save its result object as `registrations.json`. Generate enrollment requests with the new image and submit each site operation in order:

```sh
docker run --rm --network none -v "$BIOME_CONFIG_HOME/runtime:/config:ro" \
  -v "$PWD/registrations.json:/registrations.json:ro" --entrypoint python "$BIOME_CONFIG_IMAGE" \
  -m biomerte.configuration_provider enrollment --config /config/provider.next.json \
  --public-key-file /config/signer.pub --registrations /registrations.json
provider auth-status --config /config/provider.next.json | \
  python3 deploy/configuration/upgrade_signer.py activate --directory "$BIOME_CONFIG_HOME"
```

Recreate the configuration service using the new image and the same state mount. Verify all three contracts, including a client-decrypted protected read. Revoke the previous actor with `peer.revoke_provider_key` after verifying the new worker. Staging is idempotent and activation saves the previous public settings in `private/provider.before-signer.json`. The new signer uses the existing provider identity, TLS credentials, access keys and durable settings.
