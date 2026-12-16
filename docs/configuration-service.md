# Configuration service

The configuration service runs as one container with a persistent SQLite volume. Use the exact service name or versioned capability ID for its namespace, such as `stream-router` or `git.mcp.call:1`. Use a namespace such as `generic.site` for settings shared across services or without an existing owner. A key is a name inside that namespace. Values can be any JSON type.

| Access | How to use it |
| --- | --- |
| Discover available namespaces | Invoke `config.list:1` with `{}`, or GET `/v1/config` without a key. |
| List public keys | Invoke `config.list:1` with `{"namespace":"stream-router"}`. Pass `next_after` as `after` for the next page. |
| Read an ordinary setting | Invoke `config.get:1` with `{"namespace":"stream-router","key":"settings"}`, or GET `/v1/config/stream-router/settings`. The capability worker needs no configuration reader key. |
| Read protected values through BiomeRTE | Invoke `config.protected.get:1` with a sealed request. The same namespace reader key is required to open the result locally. |
| Read protected values directly | Send a bearer key in the Authorization header directly to the advertised HTTPS origin. A namespace reader can read protected entries only within that namespace. |
| Create, update or delete | Use the writer key with PUT or DELETE on the entry URL. A read key has no write permission. |

The capability guide includes the HTTPS origin. On the deployed site, use the existing trusted BiomeRTE connection to read `configuration.site/origin` and `configuration.site/ca_certificate` with `config.get:1`. The latter is the public PEM trust anchor for LAN clients. BiomeRTE retains capability inputs and results. Send only sealed requests and responses through the capability bus. The direct TLS API accepts bearer keys. Values that have already been read or recorded while public can remain with earlier readers. Changing a record to protected applies to subsequent reads.

## Operator commands

Run these from the checkout. Set `CONFIG_ORIGIN` to the advertised origin and `CONFIG_HOME` to the host's bootstrap directory. The CA certificate is safe to distribute to clients. Keep the keys on the hosts that need them.

```sh
python3 -m biomerte.configuration_cli --url "$CONFIG_ORIGIN" \
  --ca-file "$CONFIG_HOME/runtime/ca.pem" list

printf '"Workshop"\n' | python3 -m biomerte.configuration_cli --url "$CONFIG_ORIGIN" \
  --ca-file "$CONFIG_HOME/runtime/ca.pem" --key-file "$CONFIG_HOME/runtime/write.key" \
  put generic.site display_name --visibility public --create-only

python3 -m biomerte.configuration_cli --url "$CONFIG_ORIGIN" \
  --ca-file "$CONFIG_HOME/runtime/ca.pem" --key-file "$CONFIG_HOME/runtime/write.key" \
  put generic.example api_key --visibility protected --text --file /private/api-key --create-only
```

By default the CLI reads JSON. Use `--text` to import a file's exact UTF-8 contents, including a trailing newline. For a protected GET, give the CLI `--output /private/new-file.json`. It writes the JSON value to a new owner-only file. A PUT without visibility preserves an existing entry's classification. Mark new private data as protected, including secrets with ordinary-looking names. The service also recognizes common credential field names inside objects. Releasing a protected value as public requires explicit declassification.

Each value supports up to 64 KiB of encoded JSON. HTTP requests support up to 512 KiB. Exact-key batch reads use repeated `key` query parameters. A PUT on the namespace accepts `{"entries":[{"key":"name","value":"example","visibility":"public"}]}`. The service commits the entire batch or rolls it back. Use `If-None-Match: *` when importing values that must not overwrite existing settings.

## Protected reads through a capability

A client that can reach the BiomeRTE controller can retrieve a protected entry without a route to the service LAN. Use a current configuration reader key and the `cryptography` Python package on the client. Acquire a lease for `config.protected.get:1` on `configuration.site`, then prepare the inputs locally.

```sh
python3 -m biomerte.configuration_cli --key-file reader.key \
  seal-request git.mcp.call:1 github_token --context request.context > inputs.json
```

Submit the JSON object from `inputs.json` as the `inputs` field of `cap.invoke`. Save the completed `cap.status` JSON, then open it on the client that prepared the request. Provide a fresh output path each time.

```sh
python3 -m biomerte.configuration_cli --key-file reader.key \
  open-response --context request.context --file status.json --output value.json
```

The client binds the encrypted reply to the original namespace, key and request nonce. The service accepts request proofs for five minutes, and the supplied client applies the same deadline when opening a reply. Generate fresh inputs if a command waits too long. The worker and controller handle ciphertext. The client writes plaintext only into the local owner-only output file.

## Move existing consumers

The portable stream router, native stream router and portable Rover frontend can load a profile at startup. The import splits ordinary settings from credentials and installs both in one transaction. See the [profile migration instructions](../deploy/portable-services/README.md#central-configuration).

On a Mac with the existing GitHub provider, run this once as its service account. The installer reads its current credential in memory, creates the protected record, verifies it using the scoped reader and switches the provider. Subsequent Git operations read the current token. Rerunning the command preserves rotations.

```sh
python3 integrations/workspaces/install_github.py --configuration-url "$CONFIG_ORIGIN" \
  --ca-file "$CONFIG_HOME/runtime/ca.pem" --writer-key-file "$CONFIG_HOME/runtime/write.key" \
  --reader-key-file "$CONFIG_HOME/readers/git.mcp.call:1.key"
```

The server identity, TLS keys, storage encryption key and consumer reader keys bootstrap access and must be available independently of the service. The initial deployment uses one durable host. See [deployment and recovery](../deploy/configuration/README.md).

## BPMN consumers

A process can declare configuration entries and refer to them by name in its expressions. See [reading configuration in a process](runtime.md#reading-configuration-in-a-process) and the [worker policy and timer settings](../integrations/proactive_assistant/README.md#worker-configuration).
