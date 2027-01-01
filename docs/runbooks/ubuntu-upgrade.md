# Moving Ubuntu to a new LTS

> **In one line.** Four nodes take two release hops each, in place, one node at a time, with the cluster
> watching each one come back before the next starts.
>
> **Use it when** a cluster node has to move to the next Ubuntu LTS. The two edge Pis do not take this
> route: they are reflashed — [reflashing an edge Pi](pi-reflash.md) · **Verified** 2026-12-12: all
> four cluster nodes took both hops and run 26.04.1, and the P400's module built and loaded on the new
> kernel · **Kind:** how-to
>
> **Status:** proved — `rbp2` took both hops on 2026-12-11, `nuc0`, `streaming` and `nas` on
> 2026-12-12, each verified before the next. The traps below are what the run cost.
>
> **Sources** [`docs/superpowers/specs/2026-11-24-hosts-stabilise-and-ubuntu-upgrade-design.md`](../superpowers/specs/2026-11-24-hosts-stabilise-and-ubuntu-upgrade-design.md),
> `ansible/playbooks/site.yml` and `ansible/inventory/`, [`docs/audit/hosts-2026-11-24.md`](../audit/hosts-2026-11-24.md),
> [moving K3s to a new minor](k3s-upgrade.md), [restore from a backup](restore.md)

## What this touches

Four machines, all on Ubuntu 22.04.5 LTS on 2026-11-24, each offered **24.04.5** by the release check:
`nuc0` and `streaming` (control plane with etcd), `rbp2` (control plane with etcd, ARM64) and `nas`
(worker, the NFS exports and the disk union). What each one runs is in
[the machines](../how-it-works/nodes.md).

**Ubuntu does not skip an LTS**, so each host runs `do-release-upgrade` twice: 22.04 → 24.04.5, then
24.04.5 → 26.04.1. There is no single command and no supported shortcut.

| Order | Node | Hops | Why here |
|---|---|---|---|
| 1 | `nuc0` | two | a server whose claims can be rebuilt from `nodes-nuc0`, and neither the GPU host nor the storage host |
| 2 | `streaming` | two | the driver is the open question: if the module will not build, this is the cheapest place to stop |
| 3 | `rbp2` | two | after the two x86 servers have proved the path, on the ARM64 member |
| 4 | `nas` | two | last, always: the exports, the 51 TB union and the parity above it |

## Before you start

Each node's gate, in this order, recorded in the card:

- **Zero pending upgrades**: `apt-get -s dist-upgrade` prints `0 upgraded`. A release upgrade on top of a
  hundred held-back packages is the upgrade you cannot read.
- **The layer agrees with the machine**: `ansible-playbook playbooks/site.yml --limit <node> --check`
  exits 0. It is the drift report, and a host that drifted before a release move drifts past it.
- **A collector run on that node**, kept for the comparison after each hop.
- **That node's backup stream green within 24 h.** A release upgrade is the night you want the previous
  night's copy; `BackupStreamStale` firing mid-hop is a stop.
- **etcd healthy before a server moves**: `kubectl get --raw /healthz/etcd` answers `ok`. Quorum is two of
  three, and no two control planes move in the same evening.
- **`rbp2`'s boot partition**: 26.04 writes a kernel and firmware into `/boot/firmware` before anything
  else, and 64 MB of 253 MB was free on 2026-11-24. At least 120 MB, measured, or the hop does not start.
  It held 136 MB on 2026-11-25, once the stale `flash-kernel` `.bak` copies were archived and dropped —
  [the measurement](../audit/hosts-2026-11-24.md#the-boot-partition-on-rbp2-freed-2026-11-25). Below the
  bar again, the same two commands and a re-measure, before the hop:

  ```bash
  sudo mkdir -p /var/backups/rbp2-boot-firmware
  sudo sh -c 'cd /boot/firmware && find . -name "*.bak" -print0 | \
    tar -cf /var/backups/rbp2-boot-firmware/boot-firmware-bak.tar --null -T -'
  sudo sh -c 'cd /boot/firmware && find . -name "*.bak" -delete && sync'
  df -h /boot/firmware
  ```

- **Ubuntu Pro — settled on 2026-11-25: nothing is attached, and nothing attaches.** The cover this
  move needs is the release it lands on, 26.04 LTS to May 2031; the jammy hosts keep standard support
  to April 2027, past these hops. `pro status` reading un-attached is the intended state, not drift —
  [the record](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-25-no-ubuntu-pro.md).
- **`nas`'s parity is synced — settled on 2026-11-25**: `snapraid status` prints no `NOT fully synced`
  warning and no `sync in progress` line, and its last `scrub/sync` is 0 days old. On 2026-11-24 the
  parity and the content both dated from 2024-02-10, so the union had no protection since; the forced
  sync and the runner's own pass brought the array current, and
  [the audit](../audit/hosts-2026-11-24.md#the-parity-synced-2026-11-25) holds the numbers. Check it
  again at the hop rather than trusting this line: a parity that has fallen behind is a gate. The union
  and the status were read together once more at 19:13 on 2026-11-25 — identical digests through the
  union, through `cat` and from the branch, no `NOT fully synced` — which is the state step 4's checks
  are compared against
  ([the re-check](../audit/hosts-2026-11-24.md#the-union-and-the-parity-re-checked-2026-11-25)).
- **`nas`'s union — settled on 2026-11-25: the line mounts on both releases.** mergerfs is 2.33.3 on
  jammy, 2.33.5-1ubuntu2 in 24.04 and 2.40.2-5build1 in 26.04. The option set and the `/mnt/hdd*` glob
  that `roles/union` writes were mounted and round-tripped under both target packages in a throwaway
  container, and the 2022 `snapraid` binary the runner calls loads on both —
  [the measurement](../audit/hosts-2026-11-24.md#the-unions-tools-across-the-two-releases-2026-11-25).
  It still has to answer on the host's own kernel: the step-4 check below is the gate, not this line.
- **`streaming`'s GPU — settled on 2026-11-24: the module compiles.** Driver 580.178.04 is the last
  branch NVIDIA ships for the Quadro P400, and its module is DKMS-built. Ubuntu 26.04.1 packages the
  same branch as `nvidia-dkms-580-server` 580.178.04, and DKMS built it against both 26.04 kernels —
  updates `7.0.0-44` and GA `7.0.0-14` — with zero errors, printing
  `nvidia-srv/580.178.04, 7.0.0-44-generic, x86_64: installed`. The hop is no longer gated by the
  build. It is still gated by **loading**: after the reboot `nvidia-smi -L` must name the Quadro P400
  and a Plex transcode must work. If the module refuses to load, that is hop 1's rollback — the host
  goes back on 24.04, supported to 2029, and the reason is written in the card before anything else.

## One node at a time

Never two. Between nodes: a collector run, the next node's gates above, and `kubectl get nodes` showing
every node `Ready` on the same K3s version.

**Nothing here moves K3s.** The binary is not a package the release upgrade owns; it follows its own
procedure, and 1.37 is a decision of its own — [moving K3s to a new minor](k3s-upgrade.md).

1. **Drain it, from another node.**

   ```bash
   kubectl drain <node> --ignore-daemonsets --delete-emptydir-data --timeout=600s
   ```

   Draining `nas` stops Prometheus, Grafana, Loki and PostgreSQL for the length of the move; draining
   `streaming` stops the media stack and Traefik, which is every route into the cluster. Do it when that
   costs least.

2. **Open a tmux session on the host before the first command.** `do-release-upgrade` restarts sshd and
   can take half an hour; a dropped SSH session in the middle of it is the failure this step prevents.

   ```bash
   ssh <node>
   tmux new -s upgrade
   sudo do-release-upgrade
   ```

3. **Hop 1, to 24.04.5.** Confirm what is offered first — `do-release-upgrade -c` — and stop if it offers
   anything but an LTS. It asks, in this order: continue over SSH (yes, inside tmux), whether to start the
   upgrade, what to do with each configuration file, and whether to remove obsolete packages.

   **Keep the local file** at every configuration prompt. `/etc/ssh/sshd_config` and `/etc/default/ufw`
   carry what the `accounts` and `firewall` roles wrote, and on `nas` `/etc/exports` and `/etc/fstab` carry
   the eight narrowed exports and the mergerfs mount. The package's version re-opens password logins,
   re-defaults the firewall policy, and replaces the exports with a file the cluster does not mount.
   **Say no** to removing obsolete packages: the layer's own trim owns the kernel set, and an autoremove
   in the middle of a release move is how the running kernel leaves.

4. **Reboot when it asks, and verify the hop before starting the next one.**

   ```bash
   lsb_release -ds                 # Ubuntu 24.04.5 LTS
   uname -r                        # the 24.04 kernel
   systemctl is-active k3s || systemctl is-active k3s-agent   # the worker runs the agent
   kubectl get nodes -o wide       # this node Ready, same version as the rest
   sudo ufw status verbose         # still active, still the layer's rules
   timedatectl | grep 'Time zone'  # Europe/Paris, not UTC
   dpkg-query -W -f='${db:Status-Abbrev}\n' 'linux-image-[0-9]*' | grep -c '^ii'   # 2: the new kernel and the one before it
   grep -c '^menuentry' /boot/grub/grub.cfg   # x86 nodes, one top-level entry per kernel: 2
   ```

   On `streaming` add: `nvidia-smi -L` names the Quadro P400 and `dkms status` shows the 580 module built
   for the new kernel. On `nas` the union and the parity are checked together, and either one failing
   stops the node:

   ```bash
   findmnt -T /mnt/storage                              # fuse.mergerfs, not an empty directory
   sudo dd if=/dev/urandom of=/mnt/storage/.hop bs=1M count=4 status=none
   sha256sum /mnt/storage/.hop                          # keep this digest
   sudo find /mnt/hdd[0-5] -maxdepth 1 -name .hop -exec sha256sum {} \;   # one branch, same digest
   sudo rm /mnt/storage/.hop
   sudo snapraid status > /tmp/snapraid-status
   grep -E 'NOT fully synced|sync in progress' /tmp/snapraid-status     # must print nothing
   grep 'days ago of the last scrub/sync' /tmp/snapraid-status          # 0, or 1
   ```

   The parity is a gate here rather than a line in the closing checks because on 2026-11-24 it had no
   relation to the data at all: every block was 1,018 days old and the parity file itself dated from
   2024-02-10 ([the measurement](../audit/hosts-2026-11-24.md#the-union-and-the-parity-before-nas-moves)).
   The runner syncs at 03:17, so a `days ago` in the thousands means it has not been following the data.

5. **Hop 2, to 26.04.1.** Check that the release check now offers it — `do-release-upgrade -c` — then the
   same command, from the same tmux session, with the same answers. Then the same verification, plus the one
   check that matters most on `streaming`:

   ```bash
   kubectl get node streaming -o jsonpath='{.status.allocatable.nvidia\.com/gpu}'   # expect 1
   ```

   A GPU pod can be `Running` and `nvidia-smi` can answer while the scheduler's resource reads 0 — that
   fault has a recovery of its own in [the GPU stack](gpu-operator.md).

6. **Uncordon and watch it take work back.**

   ```bash
   kubectl uncordon <node>
   kubectl get pods -A --field-selector spec.nodeName=<node> --no-headers | grep -v -E 'Running|Completed'
   kubectl get --raw /healthz/etcd                    # ok
   kubectl get nodes -o wide                          # the node Ready
   ```

   Pods that held NFS mounts to `nas` through its reboot can come back with stale handles; a pod that stays
   `CreateContainerConfigError` or whose volume mount fails is deleted once so the kubelet mounts it
   again, and the failure is written down rather than worked around.

7. **The host, not just the cluster.** Run `ansible/collectors/host-audit.sh` on the node and diff it
   against the run taken before, then:

   ```bash
   cd ansible && ansible-playbook playbooks/site.yml --limit <node> --check   # changed=0
   ```

   Expect drift the first time: the release published its own `sshd_config`, ufw defaults and apt
   configuration, and the layer reports what it would put back. Apply it with `--limit <node>`, re-run to
   `changed=0`, and add the drift to the node's card as a finding rather than an accident.

## After every node

- The collector report beside the 2026-11-24 record, and the measured line in
  [the machines](../how-it-works/nodes.md) updated in the same pull request.
- The next node's gates from [Before you start](#before-you-start).
- That node's backup job re-run once by hand, its log read for a saved snapshot, then the job deleted. The
  release changed the host under the backup, and a re-run is the cheap proof that the mounts, the SQLite
  staging and restic still work there.

## Rolling back

**There is no downgrade.** Ubuntu has no supported path back one release, `do-release-upgrade` keeps no
copy of what it replaced, and a host that took the hop has taken it. Everything below limits the damage;
none of it undoes the hop.

- **The copy is the rollback.** The gate is that node's restic stream being green within 24 h. A claim that
  did not survive comes back with [restore from a backup](restore.md), onto the same volume.
- **A half-finished upgrade** is a host that is up with packages `half-configured`, not a broken one:
  `sudo dpkg --configure -a`, then `sudo apt-get -f install`, then re-run the upgrade.
- **A kernel that will not boot** is the one step back that exists, and only for the kernel: the layer
  keeps the running kernel and the previous one, so GRUB's older entry boots the same release.
- **A host that does not come back at all** is a rebuild: the 26.04 image, `site.yml` for the host layer,
  and that node's claims from `nodes-<host>`. This has not been rehearsed on a cluster node, and it is
  the reason `nas` is last.

## Traps

| Symptom | What it is |
|---|---|
| the upgrade stops at a configuration prompt nobody answered | the prompt is answered at the keyboard, not from scrollback: keep the local file, on every host, every time |
| `ssh` refuses connections mid-hop | the openssh-server package stops `sshd` while the upgrade keeps running in `tmux`; start it again with `systemctl start ssh`, from the host console or through a `kubectl debug node/<host>` pod (`chroot /host`), then carry on watching the pane |
| the machine never comes back after the reboot, and its NIC has link but no address | GRUB is sitting at the recordfail menu with no countdown: set `GRUB_RECORDFAIL_TIMEOUT=10` and `GRUB_TIMEOUT=5` in `/etc/default/grub` before the first hop, and press Enter at the keyboard if a host still stops — 24.04 does not do this, 22.04 does |
| the conffile menu opens for `sshd_config`, `grub`, `nfs.conf` or `nfs-kernel-server` | keep the local version. `Enter` takes it while the highlight is on *keep the local version currently installed* (Debian's default), and `k` then `Enter` takes it from anywhere; `Dpkg::Options --force-confold` does not suppress these debconf dialogs |
| `logrotate --debug` fails with `duplicate log entry` | 26.04 ships `/etc/logrotate.d/cloud-init` and `/etc/logrotate.d/cloud-init-base` with the same stanza; remove one, and the layer's parse check passes |
| PostgreSQL never becomes `Ready` after the hop | its startup probe allowed 60 s, and recovery after an unclean shutdown takes longer: the probe killed it mid-recovery and the next start replayed again. The chart allows ten minutes since 2026-12-12 |
| PostgreSQL answers "sorry, too many clients" with nobody connected | PostgreSQL 18's asynchronous I/O (`io_method=worker`, its default) can wedge a backend in the `authentication` state waiting for a catalog page; every new connection then takes a slot and nothing can connect, not even the `postgres` superuser over the local socket. `io_method=sync` is the supported fallback and is set in the chart since 2026-12-12 |
| a container crash-loops with `PermissionError: [Errno 13] Permission denied` on `os.kill(os.getppid(), SIGUSR1)`, or a linuxserver image exits 2 with no log line | Ubuntu 26.04's container AppArmor profile refuses a signal between two processes of the same pod when their UIDs differ. authentik's gunicorn, Tautulli's `start.sh` and CrowdSec's entrypoint all signal that way. Set `appArmorProfile: {type: Unconfined}` on the pod (`podSecurityContext` in the chart, or on one container); it reproduces on the 6.8 kernel too, so a kernel rollback is not the fix |
| a linuxserver app restarts every few seconds while its **container** keeps 0 restarts, so `RestartStorm` stays quiet, and its sidecars answer HTTP 500 to the scrape | the AppArmor denial seen from the pod rather than the container: `s6` runs as root, supervises the app under UID 1100, and the kernel audit on the node shows `apparmor="DENIED" class="signal"` with `peer="cri-containerd.apparmor.d//&unconfined"` for the app's `abrt`/`rtmin` and for `s6-notifyoncheck`'s `term`. The app exits with no log line; `kubectl logs` holds only the `Bootstrap: Starting` line repeated, and `kubectl get events` shows the liveness probe refused. Read the tally with `{job="fluent-bit"} \|= "apparmor" \|= "DENIED"` in Loki. Sonarr and sonarr-anime carry `Unconfined` since 2026-12-12 (card #753); the rest of the media stack is audited by card #752, and card #750 restores confinement for all of them once Ubuntu's profile allows the signal |
| a route with the CrowdSec AppSec middleware answers exactly 10 s late | the AppSec pod is down and Traefik waits its AppSec timeout before forwarding. Fix the AppSec pod (the AppArmor row above) — the delay is not the router and not the app |
| the upgrade asks about Docker, the console character set and a keyboard | answer `yes` to the Docker daemon restart, `23` (guess the optimal character set) and `35` then `1` for English (US), the layout this estate uses |
| `tmux: command not found` on a host | install it before the hop (`apt-get install -y tmux`); `nuc0` and `nas` have it, a freshly upgraded `streaming` did not |
| `ufw` reports the default policy back to `allow` after the reboot | the package's `/etc/default/ufw` won the diff; re-apply `--limit <node> --tags firewall` and check the read-back in the role |
| `kubectl` cannot reach the API mid-hop | the kubeconfig names the node being moved; use `--server` against another control plane, as in [the K3s runbook](k3s-upgrade.md) |
| a node comes back `Ready` on the old kernel | the upgrade installed 26.04 and the firmware still boots the old entry: `uname -r` before `uncordon`, not after |
| `nas` serves an empty `/mnt/storage` after the hop | mergerfs did not mount; the disks are fine and the union is missing — `mount -a`, then `snapraid status` |
| `vikunja` is `0/1` with a restarting container after the hop | it connects to PostgreSQL before it listens, so the first start after `nas` comes back has nothing to answer on `:3456`. The startup probe now holds it for up to 10 minutes instead of liveness killing it; wait for `postgres-0` to read `2/2`, then it goes `1/1` on its own. Do not delete the pod. Only if it is still `0/1` once `postgres` is Ready is it a finding — `kubectl -n vikunja logs deploy/vikunja` names the connection error |
| `filebrowser` is in `CrashLoopBackOff` with `[FATAL] Error validating OIDC auth … 503` when `nuc0` comes back | it validates the OIDC provider at startup, so it cannot start before `authentik`. The `wait-for-oidc` init container now holds the pod in `Init:` until the discovery URL answers `200`; no delete. `Init:Error` means `authentik-server` is not Ready — check it, and the pod retries by itself |
| `nvidia.com/gpu` reads 0 with the driver answering | the device plugin has not re-advertised; [the GPU stack](gpu-operator.md) has the one-pod recovery |
