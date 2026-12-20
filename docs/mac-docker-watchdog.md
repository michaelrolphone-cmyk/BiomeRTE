# Recover a Docker Desktop engine on the enrolled Mac

The Mac can keep its native controller and bridge connected while Docker Desktop
returns HTTP 500 on both `/_ping` and `/version`. In that state the Docker
supervisor cannot advertise `site-controller-runtime` to a new coordinator.
This independent user LaunchAgent probes the local Unix socket. It needs no
gateway credentials, hosted API calls or Pi connection.

## Install and inspect

Run from the reviewed BiomeRTE checkout as the logged-in Mac user.

```sh
"$HOME/miniconda3/bin/python3" -S deploy/mac_docker_watchdog.py --install
"$HOME/miniconda3/bin/python3" -S deploy/mac_docker_watchdog.py --check
launchctl print "gui/$(id -u)/org.biomerte.docker-watchdog"
cat ~/.local/share/biomerte-docker-watchdog/status.json
```

The installer pins the worker ID from
`~/.local/share/biomerte-docker-services/config/runner.json`. It saves a
content-addressed script under `~/.local/share/biomerte-docker-watchdog/releases`
and retains earlier plists and configurations under `backups`. Re-running the
installer with the same release preserves the loaded job. The agent runs at
login and every 30 seconds. It needs the user's GUI session. `--check` reads
current health and the last scheduled observation. `--once` performs a normal
scheduled pass and can initiate recovery.

## Opt in to recovery after a Mac reboot

With Docker Desktop already running and local enrollment verified, explicitly
set `"start_after_boot": true` in the watchdog's existing config.json without
changing its worker identity or enabled settings. Preserve a copy of the old
configuration. Wait for a scheduled observation to establish the current
macOS boot identity as the baseline before relying on this policy.

On a subsequent new macOS boot, within the first 15 minutes, two consecutive
observations at least 30 seconds apart must confirm that the enrolled Desktop
is absent and **both** local socket probes are refused. A Desktop status CLI
timeout is insufficient by itself: an independent process lookup must also
confirm that the enrolled application is absent. A pause, disabled policy,
different context, running/starting application, ambiguous observation, or
failed final recheck closes boot-start authority for that boot. A successful
observation of the current boot or a persisted launch attempt likewise prevents
a later deliberate stop from being overridden. The guard records its attempt
before requesting a one-time launch of the enrolled application via macOS
Launch Services. It never repeats an uncertain launch or claims readiness
from the launch request. Removing the opt-in restores the prior policy.

The guard requires the enrolled user's graphical login. A Mac power or login
failure still requires independent host recovery. Verify this with the
isolated regression tests and the next naturally occurring reboot rather
than restarting a healthy production host for qualification.

## When recovery runs

- An engine restart needs Docker Desktop's running session, `desktop-linux`,
  the expected local socket and the Mac provider's Desktop configuration.
  Both probes must fail with transport or server errors for at least two
  minutes. A new session, long sampling gap, pause, custom engine, inconclusive
  response or recovery on the immediate recheck cancels the attempt.
- A graceful Desktop restart can temporarily interrupt **all** containers on
  this Mac. The watchdog records its intent and retry time before calling
  Docker. It never forces a quit. If its own restart stalls during shutdown
  and leaves the engine stopped, it may make one start request after 150
  seconds and within eight minutes. It requires a matching stop transition
  or an expired restart command, plus two stopped observations with both
  socket requests refused. A different session cancels that handoff.
- With healthy engine probes, it may start only a crashed
  `biomerte-service-runner` by exact container ID after repeated observations.
  It verifies the exact name, worker label, restart policy and Docker crash
  events. Missing events, a deliberate stop or a disabled restart policy
  prevent that action. It never starts children, issues grants or edits
  checkpoints.
- Retry delays start at ten minutes and double to one hour. A running supervisor
  records `last_runner_ok`. Only a single managed local site controller with a
  fresh successful Docker health probe can advance `last_healthy`. The probe
  checks the active phase and the authority connection. When the local controller
  is missing, starting, unhealthy or stale, the watchdog reports `runner_running`
  and the separate `local_controller` observation. A peer can own the site.
  This observation alone never authorizes a restart. Separately check
  `controller.runtime_status` for an active owner, checkpoint status for the
  current head, and a successful site `system.health` read to confirm API recovery.

## Maintenance and rollback

Create `~/.local/share/biomerte-docker-watchdog/paused` before planned Docker
maintenance. Remove the marker to resume. The native controller's recovery pause
and disabled settings are also honored. To unload this guard, use
`launchctl bootout "gui/$(id -u)/org.biomerte.docker-watchdog"`. To restore
a prior release, copy the earlier plist from its backup directory into
`~/Library/LaunchAgents/` and run
`launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/org.biomerte.docker-watchdog.plist"`.

Run the isolated tests with
`python3 -S -m unittest discover -s tests -p 'test_mac_docker_watchdog.py' -v`.
They use simulated Docker and launchd responses, including a running Desktop
with HTTP 500 on both endpoints. They do not restart a production engine.

## Recover a Mac terminal worker stuck in Python startup

The terminal has a separate launchd job and an exclusive worker lock. On the
enrolled Mac, a package search path into Documents blocked Python during
`init_import_site`. The process stayed alive without taking its lock. This
can leave a terminal reservation waiting even while the hosted API is ready.

Use the terminal recovery agent only with the enrolled, standard-library
adapter. The existing `~/.local/share/biome-mac-terminal/terminal-manifest.json`
must contain the single `host.terminal.run:1` offer. Back up that file before
changing it. For the adapter's `argv` and `acknowledge_argv`, insert `-S`
between the absolute Miniconda Python executable and the absolute
`terminal_adapter.py` path. Preserve the trailing `--acknowledge` on the
latter. Keep the identity, command ledger, executable profile and in-flight
command records intact. A running worker loads the new settings at its next
start. No system-wide package changes are required.

```sh
"$HOME/miniconda3/bin/python3" -BS deploy/mac_terminal_recovery.py --check
"$HOME/miniconda3/bin/python3" -BS deploy/mac_terminal_recovery.py --install
cat ~/.local/share/biomerte-terminal-recovery/status.json
```

Every 30 seconds, the agent checks the existing system job, enrollment,
last successful poll and worker lock. Only a running daemon, a poll older
than two minutes, and an idle lock permit a fallback. The original worker
takes the same lock before using its ledger. A healthy worker yields
`worker_active`. Verify a fresh terminal command and its original result ID.
Do not replay commands whose outcome is uncertain.

Create `~/.local/share/biomerte-terminal-recovery/paused` before servicing
the primary job. This prevents new launches. Before unloading an active
fallback, check command custody and allow active work to finish. To remove
the agent, boot out `gui/$(id -u)/org.biomerte.mac-terminal-recovery` with
`launchctl` and move its LaunchAgent plist out of ~/Library/LaunchAgents.
