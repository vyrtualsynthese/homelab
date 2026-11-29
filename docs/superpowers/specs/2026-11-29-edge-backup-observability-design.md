# The edge backup tells Prometheus what it did and Loki what it said

Date: 2026-11-29. Status: proposed, awaiting the operator's approval.

> **In one line.** The two edge Pis publish the state of their nightly backup as metrics, and the
> run's journal to the cluster's log store, so a stopped stream is visible on a dashboard, named
> on its alert card, and readable by a session without an SSH prompt.

## The gap this closes

`backup-verify` noticed on 2026-11-29 that neither edge Pi had written a snapshot since the manual
run on 26 November 22:55. It named the streams and the age. It could not say **why**: the Pi's
`pi-backup.timer` and `pi-backup.service` report to no one. The only way to tell "the timer was
disarmed" from "the timer fired and the run failed" is `journalctl` on the host, and reading that
needs `sudo`, which is exactly what the operator revoked on purpose (card 888).

The wg-vpn half of the same script already answers its own questions from Prometheus: three metric
families written into `/var/lib/node-exporter/textfile`, served by the host's node-exporter and
scraped by the cluster. The backup half writes nothing. This design gives it the same treatment,
plus the one thing metrics cannot carry: the log lines.

## What the host publishes

A new installed script, `/usr/local/lib/hosts-pi/pi-backup-state` (written from a `desired_*`
heredoc, so it travels with `hosts-pi.sh` and `verify` compares it like the units), writes
`/var/lib/node-exporter/textfile/pi_backup.prom` atomically (a unique temp file beside it, then a
rename — a half-written file makes node-exporter report the whole textfile collector as failed), and
holds a lock so the two writers, `record` at the end of a run and `seed` on the quarter hour, cannot
lose each other's keys:

| Series | Written when | Meaning |
|---|---|---|
| `pi_backup_last_run_timestamp_seconds` | every run, success or not | when the unit last finished |
| `pi_backup_last_exit_code` | every run | 0 on success, the exit status otherwise |
| `pi_backup_last_success_timestamp_seconds` | a successful run only | when restic last finished — a failing run leaves it where it was, so `time() - series` is how long since it worked |
| `pi_backup_timer_enabled` / `pi_backup_timer_active` | every 15 min, and on install | whether the timer is enabled and running |
| `pi_backup_timer_next_elapse_timestamp_seconds` | every 15 min, and on install | when it should next fire; 0 when it never will |

Two unit changes carry it:

- `pi-backup.service` gets `ExecStopPost=-/usr/local/lib/hosts-pi/pi-backup-state run` — the `-`
  keeps a bookkeeping failure from rewriting the run's real result.
- A new `pi-backup-state.timer` runs `pi-backup-state timer` every 15 minutes. It exists because
  the timer's own state has to be visible while the service never runs, which is the failure this
  design is about.

At install, `monitor` seeds the run fields from `systemctl show pi-backup.service` (last exit
timestamp and status), so the first scrape states the truth about the last run rather than a zero.

## The log export

The same script grows two subcommands, and the main script two verbs:

- `pi-backup-state report` runs from the same `ExecStopPost` when the run did not succeed: it takes
  the last 200 journal lines of `pi-backup.service` and pushes them to Loki. No operator action.
- `hosts-pi.sh logs <host>` gathers `systemctl status` for the four pi-backup units,
  `systemctl list-timers`, the last 400 journal lines, `/var/lib/hosts-pi/last-run.log` (written by
  `report`) and the output of `verify`, and pushes the lot to Loki in batches, labelled
  `{job="pi-diagnostics", host="<host>"}`. It prints the same bundle to stdout, so a host with no
  network degrades to a readable screen instead of silence.

The cluster's Loki is reached at `https://loki.kub.internal/loki/api/v1/push`. That name is signed
by the internal root, so the Pi must trust it: `monitor` installs the root as
`/usr/local/share/ca-certificates/ashulab-internal-ca.crt` and runs `update-ca-certificates`, from
a file handed to it (`--ca`) or from `$STACK_DIR/certs/local-ca.pem` when it is already there.

## The route

`loki.kub.internal` is gated by `lan-only` and `authentik-forwardauth`, and Loki authenticates
nobody, so the write endpoint needs a door of its own. The Loki chart gains:

- a `Middleware` `loki-push-allow`: `ipAllowList` on `192.168.1.22/32` and `192.168.1.38/32`;
- an `IngressRoute` on `websecure` for
  `Host(loki.kub.internal) && PathPrefix(/loki/api/v1/push)`, carrying `lan-only` and that
  allow-list, and **no** forward-auth. Traefik ranks the longer rule above the read router, so the
  read path keeps its gate and the push path has none.

The residual risk is stated rather than hidden: a compromised Pi could inject log lines into Loki.
Those two addresses are the log sources themselves, the endpoint is write-only, and reads stay
behind `authentik-forwardauth`.

## The alert

One Grafana rule, `EdgeBackupBroken`, in the `backup` folder, on the Prometheus datasource:

```
(time() - pi_backup_last_success_timestamp_seconds) > 93600   # 26 h, the verifier's window
  or pi_backup_last_exit_code != 0
```

Grouped by `job` (which is the host name), `for: 15m`, labelled `severity: warning` and
`board: card` so the existing notification policy routes it to the relay, which opens one card per
host and names the host, the exit code and the age in its body. It fires on the night of the
failure, before `backup-verify` runs at 08:30, and its card is the specific one.

`JobFailed` on `backup-verify` still opens its own card the next morning. That is one duplicate per
incident, not per night: the relay swallows repeats of the same rule while its card is in Backlog or
Doing. The alternative — demoting `JobFailed` to Discord-only — would hide every other failing Job,
so it is not proposed.

## What the operator runs

`setup` is not the installer here: it aborts on the missing wg-sync key (card 888) before it reaches
the backup units. `monitor` is a verb of its own that touches nothing else — no firewall, no
account, no container:

```bash
scp ansible/pi/hosts-pi.sh ~/.config/secrets/kub-local/local-ca.pem vronteix@rbp0:/tmp/
ssh vronteix@rbp0 'sudo /tmp/hosts-pi.sh monitor rbp0 --ca /tmp/local-ca.pem'
ssh vronteix@rbp0 'sudo /tmp/hosts-pi.sh logs rbp0'
```

then the same two lines with `rbp1`. `monitor` prints the timer state it found **before** it
changes anything, which is the first piece of evidence the incident needs, and it never starts the
service by hand. Arming `pi-backup.timer` is not always passive: the unit is `Persistent=true`, so a
timer that missed an elapse fires that run as soon as it starts — on a host whose stream has stopped
that is the run the incident needed, and `monitor` prints it when it happens. From that point the
vikunja session reads Prometheus and Loki and pastes nothing.

## What this does not do

- It does not fix the current stopped stream. Whatever `logs` reveals is the fix, in its own change.
- It does not watch `pi-backup-prune`; that unit is weekly and stays unwatched, as it is today.
- It does not move alert rules into git. Grafana's database is where they live, as `docs/reference/alerts.md` states.
- It does not change the relay, its column gate, or the `backup-verify` script.

## Verification

- `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests` with new
  fixture tests: `monitor` writes the two units and the script and changes nothing else; the state
  script writes the expected series and is atomic; `logs` batches through a recorder and degrades
  when the push fails.
- `hack/check-charts.sh` (the Loki chart renders with the new objects) and `hack/check-exposure.sh`
  (the new router carries `lan-only`).
- `hack/check-docs.sh --base develop`.
- On the cluster: `curl -i https://loki.kub.internal/loki/api/v1/push` from a machine outside the
  two addresses answers **403** — proof the route resolves and its allow-list is in force, not a
  404 or a login redirect.
- After the operator's run: `pi_backup_*` present in Prometheus for both jobs, the bundle readable
  in Loki through the Grafana API, and the rule's next evaluation showing the state it found.

## Decisions this page needs

1. Approve the change as scoped.
2. How the internal root reaches a Pi: **copied once per host** (as written above, matching
   `docs/runbooks/internal-ca.md`: clients install the root, it is not in git) or **committed as a
   public file in the repo**, which makes the install and a reflash zero-touch. The certificate is
   public; its key is not, and stays in `~/.config/secrets`.
