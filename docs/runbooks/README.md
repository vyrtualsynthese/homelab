# Every procedure

> **In one line.** The shelf: every runbook and recovery explanation this repository has, the tab
> that lists it, and what each one has proved — so that nobody runs a guess with a title, and a
> pending procedure says it is pending.
>
> **Use it when** a routine operation needs its procedure, or you want to know whether a restore has
> ever been rehearsed · **Verified** 2026-12-16 · **Kind:** reference
>
> **Sources** `mkdocs.yml`, the files in `docs/runbooks/`, `docs/backup/`, `docs/security/` and
> `docs/running-it/`

A runbook counts as proved only after it has been performed at least once; a procedure nobody has run
is a guess with a title. Every file below exists, and its status is the date it was proved or the fact
that it has not been. Five are completed records, kept because each is the only write-up of something
that happened once — four of them are listed in History, and the fifth, the board's shape, is a
procedure the Running it tab still sends you to. One is an explanation rather than a procedure —
`argocd.md`, whose rebuild has never been run — and its row says so.

Each procedure is read where it is used, so the tab column is the route: Backups for anything that
puts data back, Security for identity and certificates, Running it for the rest.

## The shelf

| Procedure | Tab | Status | Use it when |
|---|---|---|---|
| [`authentik-apps.md`](authentik-apps.md) | Security | proved 2026-11-15 | an application needs signing in through authentik: native OIDC where the app speaks it, the forward-auth gate where it does not. The matrix and the traps are in [`reference/sso-applications.md`](../reference/sso-applications.md). |
| [`internal-ca.md`](internal-ca.md) | Security | proved 2026-11-15; the restore drill is pending | a `*.kub.internal` certificate fails to validate, the root must be minted again, or a leaf signed. |
| [`acme-store.md`](acme-store.md) | Security | proved 2026-11-22 (34 entries → 16) | a Let's Encrypt certificate exists for a hostname no route serves, or a retired name must stop consuming the weekly issuance limit. The store is one file on an NFS claim, edited with the router stopped. |
| [`restore.md`](restore.md) | Backups | proved 2026-11-21: sections 1–3 restored and read back; the destructive put-back and section 4's etcd restore are proved separately | a file, a claim, a database or the cluster state has to come back out of the OVH bucket, or the monthly restore drill is due. |
| [`restore-etcd.md`](restore-etcd.md) | Backups | proved 2026-11-22 on a throwaway single-node K3s: a production snapshot restored and its objects read back in 16 s | the control plane is unquorate, a server will not start, or the drill that proves an etcd snapshot restores is due. |
| [`postgres-restore.md`](postgres-restore.md) | Backups | pending — the dumps were verified 2026-11-13, the restore itself has not been run | a database is lost, or the drill that proves the dumps restore is due. |
| [`last-resort.md`](last-resort.md) | Backups | proved 2026-11-22 from a laptop with no cluster, values out of Bitwarden; not yet run from a second machine | the cluster is gone, the house is not available, or the bucket has to be proved from outside before a rebuild. |
| [`backup-mirror.md`](backup-mirror.md) | Backups | proved 2026-12-10: the four mirrors created and filled (18/23/26/45 snapshots, 9.46 GiB stored), the prune run, and a versioning drill on `nodes-nas` | the mirror has to be created or recreated, the copy job is red on a stream that has no mirror, or the versioning drill is due. |
| [`argocd.md`](argocd.md) | Running it | explanation — the rebuild has never been run, so it is not a proved procedure | the controller is down, or Argo CD must be rebuilt from nothing since it became self-managed on 2026-11-19, and you need what a by-hand rebuild would involve. |
| [`release.md`](release.md) | Running it | proved 2026-11-26 — `v1.1.0` went out through the two merge-commit pull requests, #1623 and its sync #1624 | `develop` holds work that has to count as released, or a release pull request shows hundreds of files it should not: checks on the shipping tree, the merge, the tag, the written body, then `main` back into `develop`. |
| [`traefik-release.md`](traefik-release.md) | Running it | proved 2026-11-21 (chart `20.3.1` → `25.0.3` → `27.0.2` → `42.4.1`, Traefik `2.9.4` → `3.7.19`); Application committed 2026-11-23 and synced by ArgoCD on its own since at least 2026-12-02 | the Traefik release has to move to a newer chart, its values change, it has to be inspected or rolled back, or the `traefik` Application has to be synced by hand or taken back out of ArgoCD. The chart is `cluster/helm/platform/traefik`; the live Application is automated, so a merge to `develop` is an apply — the CRDs go in before the merge. |
| [`crowdsec.md`](crowdsec.md) | Running it | pending — proof 5 proved 2026-11-27 and re-checked 2026-12-08; proofs 8 and 9 proved 2026-12-10; proofs 1–4, 6 and 7 not run | Chatty addresses are being refused at the firewall, a legit visitor was banned, the sign-in page is hammered, or `SecurityStackBlind` fired. |
| [`minecraft-access.md`](minecraft-access.md) | Running it | pending — the add path ran live on 2026-12-17 (`vsynthese` whitelisted with role `admin`, read back from the whitelist and LuckPerms); the remove path and the in-game join checks have not run | a player joins or leaves the Minecraft beta, changes role, or someone checks the staff rules. |
| [`minecraft-moderation.md`](minecraft-moderation.md) | Running it | pending — the chart and rendered permissions were checked 2026-12-16; no moderator has run it on the beta (`replicaCount: 0`) | a Minecraft report needs evidence preserved in Prism/Loki, a mute, ban, warn, kick or rollback has to be applied, or a punished player appeals and the outcome has to be recorded. |
| [`minecraft-exposure.md`](minecraft-exposure.md) | Running it | pending — the router table, cluster objects and chart checks were verified 2026-12-16; the outside ping, join, flood and RCON checks wait for the beta boot (`replicaCount: 0`) | the Minecraft beta front door has to be checked or recorded, or a status ping, unlisted join refusal, whitelisted join, ping flood or RCON exposure has to be proved from outside the house network. |
| [`k3s-upgrade.md`](k3s-upgrade.md) | Running it | proved 2026-11-21/22 and 2026-11-24, four nodes to `v1.36.6+k3s1` across five minors | K3s has to move to a new minor version, or one node is stuck on an older one. Includes the per-node timings, the ingress blip on `streaming`, and why the plan is pinned to one hostname at a time. |
| [`ubuntu-upgrade.md`](ubuntu-upgrade.md) | Running it | pending — no cluster node has taken the path | a cluster node has to move to the next Ubuntu LTS: two hops in place, one node at a time, with the boot partition, the GPU module and the disk union checked at each hop. |
| [`switch-change.md`](switch-change.md) | Running it | proved 2026-11-26 on `crs326` and `crs309`: a dry run, an arm-only rehearsal, a full apply, and a full run whose own timer disabled SSH and put it back (exit 3, `run-count=1`) | a switch's configuration has to change with a way back: one `.rsc` file, an undo armed on the device before the change, and a one-shot timer that puts the old configuration back if the change takes the switch away. |
| [`switch-firmware.md`](switch-firmware.md) | Running it | proved 2026-11-26 on both switches, `6.49.x` → `7.24.7`, RouterBOOT included | a switch still runs RouterOS 6, or a long-term v7 release has to land on one: two installs per switch through the device's own updater, the configuration converted once on the first boot, the `wireless` package removed and RouterBOOT written in the same reboot. |
| [`ansible-laptop-onboarding.md`](ansible-laptop-onboarding.md) | Running it | proved 2026-11-25 for the write, the drift report and the retirement; a brand-new laptop has not been through the path yet | a laptop has to run `ansible/` against the hosts, a laptop is retired, or you want to know which keys a host actually accepts: one line in `trusted_ssh_keys` per laptop, written to both accounts as the whole file. |
| [`switch-access.md`](switch-access.md) | Running it | proved 2026-11-25 on both switches: the group, the disabled-then-enabled user, the key's own login, `/user add` refused and the source filter; the ed25519 pair and a gate dry run on 7.24.7 measured 2026-11-26 | you are creating the `deploy` account, rotating its key, or checking what a switch accepts. |
| [`pi-reflash.md`](pi-reflash.md) | Running it | pending — no Pi has been reflashed with 26.04.1 | an edge Pi moves release or is rebuilt: the image, its checksum, the cloud-init file that puts a key on it, and the copy that has to leave the Pi first. |
| [`pi-backup.md`](pi-backup.md) | Backups | pending — written from the script and its fixture tests; no host has run it | an edge Pi's nightly stream stops, `EdgeBackupBroken` or `JobFailed` on `backup-verify` names it, or the export has to be installed on a Pi: the six `pi_backup_*` series, the `monitor`/`logs` verbs, and the incident ladder from the card to the fixed run. |
| [`edge-vpn-failover.md`](edge-vpn-failover.md) | Running it | proved 2026-12-02 for the rendering, both firewall paths and both keepalived paths; the public endpoint stays untimed until the router's forward lands on it (card #1197) | a VPN client stops reconnecting, nobody seems to hold `192.168.1.9`, the standby's copy of the panel refuses to update, or the router's forward has to be pointed or read back. |
| [`renovate.md`](renovate.md) | Running it | proved 2026-11-19 | Renovate stopped opening pull requests, its token has to be rotated, or the nightly slot has to move. |
| [`gpu-operator.md`](gpu-operator.md) | Running it | pending — the chart is in git; the host driver step has not been run since | the GPU disappears from a pod, Plex stops transcoding, the DCGM GPU panels go empty, or someone asks about `nvidia.com/gpu-driver-upgrade-state`. |
| [`host-machine-check.md`](host-machine-check.md) | Running it | pending — the diagnosis is proved 2026-12-08; the firmware, stock and memtest steps have not been run | a host resets with no shutdown record, `HostMachineCheck` fires, or a boot opens with `mce: [Hardware Error]`: decode the bank, move the firmware, run stock, test the memory, then RMA the CPU. |
| [`pihole-refused.md`](pihole-refused.md) | Running it | pending — the reads and the API calls were checked against both edge Pis on 2026-12-11; no live lockout has been cleared with the page | one host loses DNS and answers `REFUSED` while the others resolve, or a Pi-hole rate-limit rule names a client: confirm the block in the FTL log, find the loop on the host, stop it, then clear the in-memory limiter. |
| [`cloud-monitoring.md`](cloud-monitoring.md) | Running it | proved 2026-11-20 for the probes, the alerts and the OVH configuration; the `ashuvidz.com` delegation flip has not been run | a `Cloud*` alert fires, a public name or DNS record changes, or a zone's delegation moves. |
| [`alert-relay.md`](alert-relay.md) | Running it | proved 2026-11-25 — the receiver test opened a card, and a temporary rule repeating every eleven minutes commented on that same card instead of opening another | Grafana alerts must reach the board, or the relay needs rebuilding. |
| [`woodpecker-ci.md`](woodpecker-ci.md) | Running it | verified — the server and agent run on `ovh-box-1` and `https://ci.ashudev.com` answers; repository activation in the Woodpecker UI is the operator's one browser step | the CI host must be rebuilt, the GitHub sign-in or a webhook needs its credentials re-entered, or the Woodpecker server is being deployed for the first time. |
| [`postgres-add-database.md`](postgres-add-database.md) | Running it | proved 2026-11-13 (acceptance database) | an application is rebuilt and needs its own role, database and Secrets. |
| [`qbittorrent-to-nas.md`](qbittorrent-to-nas.md) | Running it | proved 2026-11-25 — 86 s, 317 torrents | qBittorrent has to move to `nas` so its download path is local, and the two `local-path` claims bound to `streaming` have to follow it. |
| [`vikunja-board-seed.md`](vikunja-board-seed.md) | Running it | completed record 2026-11-16, still the only write-up of the boards' shape | the boards' columns must be recreated from the tracked seed, after a loss. |
| [`vikunja-database.md`](vikunja-database.md) | History | completed record 2026-11-16 | the board's database is rebuilt. |
| [`vikunja-first-start.md`](vikunja-first-start.md) | History | completed record 2026-11-16 | the board is built again from nothing, or you need what its first start checked. |
| [`books-cutover.md`](books-cutover.md) | History | completed record 2026-11-13 | the books stack is rebuilt from nothing; it is the only write-up of the move to Calibre-Web Automated. |
| [`docs-site-first-run.md`](docs-site-first-run.md) | History | completed record 2026-11-17 | the docs site is rebuilt from nothing; it holds the measured first run. |

## Not written yet

No file exists for these, so there is no procedure to follow — do not run one from memory.

- `add-a-node.md` — W8 (Ansible and docs).
- `rotate-a-secret.md` — W8 (Ansible and docs). No longer a gap: the procedure lives at
  `docs/running-it/rotate-a-secret.md`, which the Running it tab lists.

## Conventions

Each runbook states its preconditions, the exact commands, the output that means success, and the
rollback. Anything destructive says so in the first line. When a procedure's first run has happened,
its status above becomes `proved <date>`; when it will not be run again, it keeps its history as a
completed record with the date, its body untouched, and a line saying when it is still the
reference.
