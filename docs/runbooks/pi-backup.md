# The edge backup stream: what it reports, and how to read a stopped one

> **In one line.** Each edge Pi records the outcome of its own nightly restic run as six `pi_backup_*`
> series, pushes the failed run's journal to Loki by itself, and the `EdgeBackupBroken` rule opens a
> board card naming the host on the night it happens — so a stopped stream is diagnosed from the
> cluster, not by asking someone to log in and look.
>
> **Use it when** `EdgeBackupBroken` or `JobFailed` on `backup-verify` names `edge-rbp0` or
> `edge-rbp1`, the export has to be installed on a Pi, or the host's journal is needed without an SSH
> prompt · **Verified** 2026-11-29 against `ansible/pi/hosts-pi.sh` and its fixture tests; no host has
> run it yet · **Kind:** how-to
>
> **Status:** pending — written from the script and its tests, not from a run. The first run makes it
> `proved`.
>
> **Sources** `ansible/pi/hosts-pi.sh`, `hack/tests/test_pi_script.py`,
> [`../reference/alerts.md`](../reference/alerts.md), [`../reference/metrics.md`](../reference/metrics.md),
> [`../how-it-works/backups.md`](../how-it-works/backups.md), [`internal-ca.md`](internal-ca.md),
> [`pi-reflash.md`](pi-reflash.md)

The stream itself — what it writes, what it leaves out, and why each Pi has its own repository — is in
[how the backups work](../how-it-works/backups.md#the-two-edge-pis). This page is the reporting half.

## What runs

Two units and one timer were added on 2026-11-29; the nightly stream is unchanged.

| Unit | When | What it does |
|---|---|---|
| `pi-backup.timer` → `pi-backup.service` | 04:30 `Europe/Paris`, up to 15 minutes of jitter | `hosts-pi.sh stream <host>`: the restic run |
| `pi-backup-state.timer` → `pi-backup-state.service` | every 15 minutes | `pi-backup-state seed`: reads systemd and rewrites the metrics file |

`pi-backup.service` carries two `ExecStopPost` hooks, in this order, on every run:

1. `pi-backup-state record "$EXIT_STATUS"` — the run's exit status and end time go into the state file,
   and the metrics file is rewritten.
2. `pi-backup-state report` — only when the run did **not** succeed: the last 200 journal lines are
   saved to `/var/lib/hosts-pi/last-run.log`, and the host runs its own `logs` verb, which pushes the
   bundle to Loki.

Both hooks are prefixed with `-`, so a hook that fails cannot change the run's real result. The 15-minute
timer exists for the half a failed run cannot report: a timer that is disarmed or stopped never runs,
so nothing else would ever write that fact down.

## The six series

Written to `/var/lib/node-exporter/textfile/pi_backup.prom` by `/usr/local/lib/hosts-pi/pi-backup-state`,
served by the Pi's own node-exporter, and scraped with `job` set to the host name (`rbp0`, `rbp1`):

| Series | Answers |
|---|---|
| `pi_backup_last_run_timestamp_seconds` | when the unit last finished, success or not |
| `pi_backup_last_exit_code` | that run's status: 0 on success, its real exit code otherwise, and 1 when systemd has none to give (a signal or a start failure) |
| `pi_backup_last_success_timestamp_seconds` | when restic last finished cleanly — a failing run leaves it where it was, so its age is how long the stream has been broken. The first `seed` of a host with no history writes the install time, not 0, so a fresh image is not read as broken since 1970 |
| `pi_backup_timer_enabled` | whether `pi-backup.timer` is enabled |
| `pi_backup_timer_active` | whether it is running |
| `pi_backup_timer_next_elapse_timestamp_seconds` | when it should next fire; 0 when it never will |

The file is written under a unique temporary name in the same directory and renamed, so a scrape never
reads half of it; a lock in `/var/lib/hosts-pi/pi-backup.state.lock` serialises the two writers
(`record` at the end of a run, `seed` on the quarter hour), because each rewrites the whole state file
from what it read. The directory is `0755` and the file `0644`, because the reader is the
`node_exporter` container, which runs as `nobody`: a `0700` directory or a `0600` file is invisible to
it, and shows up as `node_textfile_scrape_error 1` with none of the six series. The rule that reads
these —

```
(time() - pi_backup_last_success_timestamp_seconds) > 93600
  or (pi_backup_last_exit_code != 0)
```

— is `EdgeBackupBroken` in `homelab-core`: 26 hours, the same window `backup-verify` uses, plus the
case that fires on the night a run exits non-zero. `severity: warning` and `board: card`, so the
relay opens one Vikunja card per host and the body names the host, the exit code and the age.

## Installing it on a host

`setup` is **not** the installer here. It aborts on the missing wg-sync key (card 888) before it reaches
the backup units, and it touches the firewall, the stack and the accounts on the way. `monitor` is a
verb of its own: it writes the script, the two units and the stop hooks, installs the internal root,
and touches nothing else — no firewall, no account, no container.

From the workstation, per host:

```bash
scp ansible/pi/hosts-pi.sh ~/.config/secrets/kub-local/local-ca.pem vronteix@rbp0:/tmp/
ssh vronteix@rbp0 'sudo /tmp/hosts-pi.sh monitor rbp0 --ca /tmp/local-ca.pem'
ssh vronteix@rbp0 'sudo /tmp/hosts-pi.sh logs rbp0'
```

then the same three lines with `rbp1`. What each part is for:

- **`monitor`** writes the files, refreshes the CA store, enables `pi-backup-state.timer`, arms
  `pi-backup.timer`, and calls `seed` so the first scrape states the truth about the last run instead
  of a zero. It prints the timer's state **before** it changes anything and appends that to
  `/var/lib/hosts-pi/monitor.log`, which is the first piece of evidence an incident needs.
  Arming the timer is not always quiet: it is `Persistent=true`, so if the host missed an elapse
  while the timer was disarmed, systemd runs that backup as soon as the timer starts. On a host whose
  stream has stopped that is the needed run; `monitor` says so (`backup: the timer's missed run
  started pi-backup.service now`) rather than leaving a restic run at an odd hour unexplained.
- **`--ca`** is the internal root, [`local-ca.pem`](internal-ca.md), copied once per host. A later
  `monitor` without it keeps the installed copy and says so. Loki's push
  route is `https://loki.kub.internal` with the cluster's own CA, and the Pi's system trust store does
  not have it until this step. The file is public; its key is not, and stays in `~/.config/secrets`.
- **`logs`** is the smoke test: it gathers the bundle and pushes it. A host that prints
  `exported N lines to Loki as {job="pi-diagnostics", host="rbp0"}` is wired end to end.

On a host that was just reflashed, `~/hosts/pi/hosts-pi.sh` is already there from
[the reflash procedure](pi-reflash.md); copy only the root, and run
`sudo ~/hosts/pi/hosts-pi.sh monitor <host> --ca /tmp/local-ca.pem`.

`monitor` is idempotent — a second run on a configured host writes nothing and prints `changed=0`. To
see what it would write without touching the host, `hosts-pi.sh render <host>` prints every file;
`hosts-pi.sh verify <host>` names every difference, including a missing internal root.

## Reading an incident

**1. Read the series.** The card's body carries the exit code and the age; the raw numbers answer what
the message compresses:

```bash
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -u "ops:$PROMETHEUS_AUTH_PASSWORD" https://prometheus.kub.internal/api/v1/query \
  --data-urlencode 'query={__name__=~"pi_backup_.*", job="rbp0"}'
```

An exit code of 1 that never clears means every run since has failed. A success timestamp that stopped
moving with exit code 0 means the run finishes but the repository is not advancing — check `backup-verify`'s
snapshot age for `edge-rbp0` next.

**2. Read the bundle in Loki.** The failed run pushed it already; nothing has to be asked of the host:

```bash
curl -sG -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/P8E80F9AEF21F6940/loki/api/v1/query_range" \
  --data-urlencode 'query={job="pi-diagnostics", host="rbp0"}' \
  --data-urlencode 'limit=400' \
  --data-urlencode 'direction=backward'
```

The same stream is `{job="pi-diagnostics"}` in Grafana's Explore with Loki selected. The bundle holds
the unit status of all six units, the timer list, 400 journal lines, and the output of `verify` as it
was when the bundle was gathered (lines starting with `==` name each section).

**3. If the bundle is missing or old, run `logs` on the host.** A host whose pushes fail because the
root is missing, or whose last run succeeded and then stopped, has nothing new in Loki:

```bash
ssh vronteix@rbp0 'sudo /usr/local/sbin/hosts-pi.sh logs rbp0'
```

It prints the bundle as well as pushing it, so the SSH session alone is enough when Loki itself is the
broken thing. `ca: missing` means the internal root was never installed — re-run `monitor --ca`.

**4. Fix what the bundle names, then prove the stream.** The fix is whatever the journal says — a lock
left by a read test, a full disk, a revoked S3 key, or the first one seen here: `unable to open cache:
unable to locate cache directory`, which means the unit has no `HOME` and no `CacheDirectory=` (fixed in
the units on 2026-11-29). Prove it with the run rather than the next night:

```bash
ssh vronteix@rbp0 'sudo /usr/local/sbin/hosts-pi.sh stream rbp0'
```

A manual `stream` plus the timer is two snapshots in a day, not a conflict: restic's lock serialises
them and the extra snapshot costs a few cents. `verify` should exit 0 afterwards, and within 15 minutes
`pi_backup_last_success_timestamp_seconds` moves to the run's end.

**5. Close the loop.** The rule resolves on the next evaluation after the success timestamp moves and
the exit code reads 0. The `backup-verify` job's card, if one was opened the next morning, is a second
card for the same incident: say so in its handover instead of treating it as a new fault.

## Why not `setup`, and what this does not cover

- `setup` cannot be the installer while its wg-sync gate refuses on these two hosts (card 888). Fixing
  that gate is its own change; `monitor` exists so the export does not wait for it. When `setup` does
  run, it writes the same files through the same functions, so the two routes do not drift apart and
  `verify` compares one set of bytes.
- **`pi-backup-prune` is not watched.** It runs weekly on Sunday at 05:30; a failed prune is caught by
  the next stream's failure or by hand, as it was before this change.
- **A run that never starts leaves the timer's series as the only evidence.** The rule reads the last
  success age, so a disarmed timer alerts on the 26-hour window; the `pi_backup_timer_*` series say
  which half is wrong without an SSH session.
- **A host that stops reporting is not this rule's to catch.** The series exist only while the Pi
  writes them. A Pi that is off is `NodeDown` (it reads `up` for all six exporters); the hole left is a
  live host whose textfile has gone missing — a deleted file, or a host that never ran `monitor` — and
  `noDataState: OK` keeps `EdgeBackupBroken` quiet for it on purpose, because "no data" is otherwise
  indistinguishable from "not installed yet".
- **The push route trusts the source address.** `loki-push-allow` names the two Pi addresses;
  `authentik-forwardauth` cannot be passed by a host, so the address is the credential. A machine on
  the LAN that claims one of those addresses, or spoofs it, can write to the two diagnostics streams —
  it cannot read them, because the read route keeps its own gate.
- **The alert rule lives in Grafana's database, not in git.** `docs/reference/alerts.md` is the record;
  recreating the stack means recreating the rule through the API, the way every other rule here is.
