# Connect an MCP client

The deployed gateway is https://biomerte-controller.cantikash.chatgpt.site/api/mcp.
Use OAuth, complete the owner sign-in and consent, and follow **Continue to your app**.
Grok supports dynamic registration. Muse uses client ID `meta-muse`, no secret,
and its exact registered callback. For ChatGPT, use the BiomeRTE Controller
plugin or the same external OAuth URL as a custom MCP. Revoke an external
grant at https://biomerte-controller.cantikash.chatgpt.site/oauth/connections.

Start with `biome_status` and `biome_work_list`. `biome_discover` returns live
operation contracts. `biome_invoke` calls an operation on your controller.
Give it a request ID; reuse that ID with exactly the same inputs after a lost
reply. Results are fetched from the physical controller.

Discovery pages default to 25 entries. For example, pass
`{"section":"offers","limit":50}` to `biome_discover` to request 50 offers.
Follow the returned `next_call` to continue with the same page size, or supply
a new positive integer `limit` with the cursor to change the next page size.

## Host the controller

On a Linux systemd host, run the following as the user that owns the checkout.
The installer uses sudo for the units. Each deployment connects a single
controller to the hosted gateway. Configure its hash explicitly when switching
hosts.

    sh deploy/install-gateway-linux.sh https://biomerte-controller.cantikash.chatgpt.site

The connector initiates HTTPS requests from the host; no inbound router rule is
needed. Systemd starts the controller and connector on boot. The controller
listens on loopback. The link key is separate from the local operator token.
Configure only the public verifier in the gateway's BIOME_BRIDGE_PIN setting.

    python3 deploy/gateway-agent.py --pin --origin https://biomerte-controller.cantikash.chatgpt.site
    systemctl status biomerte.service biomerte-gateway.service

The same Python connector runs on macOS in an account with the controller,
a private 64-hex-character link key and the configured HTTPS origin.

For an owner-private Site, the agent can read a mode-0600 `site-access.json`
beside its dedicated key. It contains the exact `origin` and that Site's
platform service-access `token`. The agent sends the extra header only to that
origin over HTTPS. Application-level device authentication is still required.

## Delegate a workflow step to ChatGPT

Add a `delegate` step with `to: "chatgpt"` where the workflow needs judgment.
The step binds its `request` and `context` using the normal workflow expressions,
declares a typed `outputs` object, and saves the returned object with `save`.
A BPMN `serviceTask` can use `biome:delegate="chatgpt"` with the same bindings.
See [the complete routine](../examples/chatgpt-delegation.json).

Subscribe in ChatGPT to **workflow.delegation.requested**. An optional
`workflow` filter selects an exact workflow name. The `realm` defaults to
`site`; use `local` for isolated work. A new subscription enumerates requests
from the beginning unless a cursor is provided. State on the controller is
authoritative, so skip requests that are already resolved or cancelled.

For each event use `biome_invoke` in its realm:

1. Read `delegation.get` with the event's `delegation_id` as `id`. Read the
   request, context, and expected result, and check that the run is still active.
2. Call `delegation.claim` with `id` and a unique `claimant` for the worker
   execution. Reuse that identity across retries. If another worker has claimed
   the step, leave it there.
   For a capability-backed delegation with a `contact_deadline`, renew the same
   claim before the deadline using a fresh request ID. Each renewal gives the
   worker another 15 minutes. After contact expires the command fails, and a
   new worker must reconcile any external effects before submitting new work.
3. Perform the requested work with the user's existing permissions. Return
   `delegation.complete` with `id`, the same `claimant`, and the typed `result`,
   or a nonempty `error` to take the workflow's error branch. The engine resumes
   from the correlated wait. `delegation.release` allows deliberate reassignment
   after an interrupted worker's effects have been reconciled.


For a protected claim, generate a random 32-byte secret locally, hex-encode it
as `claim_proof`, and include it in the initial claim, renewals and completion.
Keep that secret with the original request ID. The controller stores only its
digest and omits it from responses.
If contact expires after work occurred, submit the original result or error to
`delegation.complete` with that proof and the original claimant. The failed run
retains its resolution and links the separate, timestamped late report.
A pre-upgrade worker can supply its original signed `claim_request_id` instead.
Such a report is attributed to the authenticated account. An operator can pin
a separate immutable observation using `delegation.link_evidence`. Its
`knowledge.put` revision must have type `delegation_evidence` and name the exact
`delegation_id`, `run`, and `claimant`.

For a verified two-robot window the caller sets the delegation context's
`correlation` and ordered `lease_window` list of two exact `task`, `resource`,
and `contract` objects. The receiver acquires those leases, refreshes its
reservations using `cap.lease`, and sends `bus.send` to
`automation.grok-lease.window` with that correlation and body
`{event:"both_bound", delegation_id, claimant, claim_proof, leases:[rover_id,spider_id]}`.
Use a fresh request ID for each new observation. A message with
`verified_lease_window:true` carries both current bound generations and the
controller's observation timestamp. To find a reported event, page `bus.inbox` with this address, exact correlation and a limit. Follow the returned `next` arguments until the matching event or the end of the mailbox.
Signed subsequent `cap.release` operations
are retained with the original wait, including releases received after timeout.

For the 32-minute qualification, the coordinator adds `completion_token_sha256`
to the delegation context and keeps the random token private. The Grok claimant
opens both stream sessions, then uses its own Mac terminal lease to run the
installed `delegated_stream_runner.py` with the wait ID and terminal operation
ID. Once that supervised command is running, the same claimant calls
`delegation.stream_window.start` with its private `claim_proof`, `claimant`,
`id`, ordered `leases` and `sessions`, and `runner_operation`.

The enrolled terminal sends signed pulses for that one pair. A gap over ten
seconds, a changed fence or lost runner custody ends the hold. After the full
interval and independent checks, the coordinator sends `qualification_complete`
to the same address and correlation with `delegation_id` and `completion_token`.
The controller records the marker ID and both release outcomes. Read
`delegation.get` to confirm the stored result and parent `run_state`.

The gateway advertises events on both MCP transports. The host persists
subscriptions and cursors alongside its outbound link key. It verifies callback
ownership and signs webhook deliveries. Transient failures retry with the same
event ID; the receiver's successful HTTP response acknowledges delivery only.
The workflow continues to wait for the result.

### Select an independent controller

In local coordination mode, discover controller identities with
`biome_discover` and `section: "controllers"`. A selected controller is its
64-character application identity, not its transport node label. Selection
does not change OAuth authorization or enroll another controller.

Clients whose cached `biome_invoke` schema has only `operation`, `arguments`,
`realm` and `request_id` can discover the catalog with:

```json
{"operation":"system.discovery","arguments":{"section":"controllers"},"request_id":"catalog-1"}
```

Every catalog `next_call` fits that existing schema. To select an owner for
any controller operation, use the bounded `controller.invoke` wrapper:

```json
{
  "operation": "controller.invoke",
  "arguments": {
    "controller": "<64-character application identity>",
    "operation": "cap.acquire",
    "arguments": {"contract": "<discovered contract>"},
    "realm": "site"
  },
  "request_id": "original-request-id"
}
```

The outer `request_id` reaches the controller unchanged; do not put another
request ID inside the wrapper. Identical retries recover the same mutation
receipt, and status reads remain live. Native `next_call` continuations are
wrapped with the same controller, preserving their operation, arguments,
realm and request ID. This also applies to discovery pagination. Never choose
an owner from a resource name. Modern clients may still send the explicit
top-level `controller` selector directly.

There is exactly one routing layer. Nested routing, extra wrapper fields,
conflicting inner/outer realms, another top-level controller, and redirected
gateway maintenance, recovery or Grok receiver-management operations are
rejected. Omit the outer realm or make it match the inner realm. An invalid,
unregistered or unavailable selected controller does not fall back to another
controller. The same OAuth, queue admission and controller authorization
checks apply to wrapped and direct calls.

Set `params.controller` beside `name`, `arguments` and `delivery` on MCP
`events/subscribe`. Send the same selector when renewing or unsubscribing,
and on the subsequent `biome_invoke` calls that read, claim and complete the
delegation. The controller's signed event envelope includes that identity as
top-level `controller`. Keep the configured subscription owner as authority;
reject a mismatching event rather than switching owners from its contents.

Private callback consumers also send `{ "controller": "<identity>" }` in
the JSON body of every `/agent-events/<agent>/connect`, `next` and `ack`
request. This gives each controller a separate callback secret and mailbox,
so identical event IDs cannot collide or acknowledge another owner's event.
An explicitly selected mailbox accepts only signed events naming its owner.
The verification challenge remains unchanged. Omitting the selector retains
the existing default routing, subscription and mailbox behavior.

For `/api/exchange`, put the same selector in top-level `body.controller`.
Submission and every status poll use that owner. Resume interrupted exchanges
with the same controller, envelope ID and payload. Provider WebSocket calls
put the selector in their invocation arguments, as with `biome_invoke`;
held poll retries preserve it. An unavailable or unknown selected owner never
falls back to the default controller.

## Let Grok attach a webhook receiver

Connect Grok to `https://biomerte-controller.cantikash.chatgpt.site/api/mcp`
using OAuth. In the Grok routine, add a webhook trigger and save it. Ask Grok
to register its own **POST to** URL and **key** with
`biome_register_grok_webhook`. Supply the key as a private tool argument.
The URL path and key are omitted from management receipts.

| MCP tool | What Grok supplies |
| --- | --- |
| `biome_register_grok_webhook` | Stable `receiver` name, full `url`, raw `key`, and a new `request_id`. Optional `realm`, `topic`, `workflow`, `auth_mode`, and `from_cursor`. |
| `biome_list_grok_webhooks` | No arguments. Returns filters, origin, cursor, last accepted delivery time, and last error for this connection. |
| `biome_unregister_grok_webhook` | The same `receiver` and `realm`, and a new `request_id`. |

Clients that already cached the original tool list can also call `biome_invoke`
with `grok.receiver.register`, `grok.receiver.list`, or
`grok.receiver.unregister`. For these aliases, pass the normal outer `realm`
and `request_id`. They use the same authorization and protected receiver store.

The default mode, `bearer`, sends Grok Bot's `Authorization: Bearer` header.
The separate Grok Automations product issues a `whsec_` signing secret;
specify `auth_mode: "standard_webhooks"` for that trigger. Always use the
URL generated by the routine. Registration does not post to the destination.
Use a new request ID when rotating credentials or editing filters; reuse the
original request ID only to retry the same operation. Re-registering against
the same feed retains its cursor. Unregistering removes the destination key.
OAuth revocation stops delivery.

The default event is `workflow.delegation.requested` in the `site` realm.
A Grok receiver gets delegations addressed to `"to":"grok"`. Existing
ChatGPT subscriptions continue to receive `"to":"chatgpt"`. In the routine,
start an independent execution for each event as it arrives. Follow its
`next_call` to read the full `data.delegation_id`. Check the returned
`run` against `data.run_id`, the open wait, running parent, and Grok target.
Generate a claimant per execution and a private claim proof as above, then call
`delegation.claim` with the full ID. Keep that ID, claimant and proof for every
retry. A display prefix in notice text cannot identify a wait. For a long-running job, call
`delegation.claim` again with the same claimant and a fresh request ID before
its contact deadline. The `delegation.worker.*` operations require a separately
enrolled, target-scoped signer. On completion, call `delegation.complete`, then
read `delegation.get` and check both `state` and `run_state`.

The site workflow `agent.grok.delegate` uses `claim_route: "operator"` for the
Grok MCP receiver. Its webhook authenticates delivery to the routine. Calls the
routine makes over operator MCP use the gateway's operator identity, including
lease ownership and the sender on bus messages. Use the controller's
`claim_operations` on the invitation or the original wait. Keep the same route
and claimant when renewing. A task that needs proof of an independent native
identity cannot supply that proof through operator MCP.

Use `delegation.target` with `{"target":"grok"}` to read the eligible native
fingerprints. An empty `worker_actors` list leaves the MCP operator route available.
For a native assignment, publish a delegate step with `claim_route: "worker"`
and `worker_actor` set to the independently enrolled peer fingerprint. BPMN
delegate service tasks use `biome:claimRoute` with `biome:workerActor` for a
literal fingerprint or `biome:workerActorRef` for an input binding. The
controller checks the enabled key, its single `delegation.target:<recipient>`
scope and all four worker operations before emitting the request. The event
names the assigned actor. Only that actor can claim it or return its result.
A revoked or mismatched enrollment fails the native request. The caller gets an
explicit failure and can decide whether the task permits a new operator request.
Tasks published before these controls continue to use their existing routes.

The completion reply reports both states as of the write transaction. The
workflow can continue after the delegation has answered. For a sampled lease
hold, retain the time, lease ID, state and generation of each observation through
release. Derive first bound time, observed bound generations and gaps from the
whole sample series, and identify unobserved intervals in the result.

For a persistent stream, read the held member with `cap.lease` and renew its
stream grant with `stream.open` using the same lease, `renew: true`, and the
required `ttl_seconds`. Check the returned session ID, generation, and expiry.
`cap.renew` installs a new fence on exclusive reservations.
See the [Grok workflow example](../examples/grok-delegation.json).

A receiver can instead name an exact controller topic such as
`process.completed` or `user.sensor`. Give each independent subscription its
own receiver name. A new receiver begins with future events. An explicit
`from_cursor` replays after that sequence, and an optional exact `workflow`
filter is available for delegation events. Generic notifications include
the realm, event ID, topic, sequence cursor and a compact payload. Large payloads
can be read with `bus.event_get` using their sequence and realm.
Bearer deliveries include a stable `Idempotency-Key`; use `eventId` to
deduplicate retries. A retired endpoint or rejected credential pauses Grok
delivery at the unacknowledged cursor until it is updated.

For a separately hosted gateway, configure `BIOME_RECEIVER_WRAP_KEY` as a Site
secret containing a base64-encoded random 32-byte AES key. It protects
registration arguments in the gateway's transient queue. The destination
credential is stored in the controller user's private receiver database.

## Receiving a lease grant

For ChatGPT, subscribe to the `lease.available` MCP event with an exact `reply_to` address and optional realm. For Grok, register a receiver for topic `lease.available` with the same optional inbox filter. Set that address on `cap.acquire` before waiting; the data contains the lease ID (`id`), task, contract, resource and generation. Re-read `cap.lease` on wake before invoking. Read `cap.status` with the subsequent command ID for its result. See the [capability caller guide](runtime.md#calling-a-capability).
