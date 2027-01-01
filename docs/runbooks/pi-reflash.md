# Reflashing an edge Pi

> **In one line.** The two Pis are rebuilt rather than patched: one image write to the USB disk, one
> cloud-init file on its boot partition, and then the stack goes back from the copy taken before the
> disk was touched.
>
> **Use it when** `rbp0` or `rbp1` has to move to the next Ubuntu LTS, or a Pi has to come back after a
> disk or board failure. The four cluster nodes take a different route: [moving Ubuntu to a new
> LTS](ubuntu-upgrade.md) · **Verified** 2026-12-15: `rbp1` and then `rbp0` reflashed to 26.04.1;
> `rbp1` served DNS and `verify` printed `ok` after stepping over the traps below, and the two setup
> waits added since have not yet run on a fresh image · **Kind:** how-to
>
> **Status:** proved on `rbp1`. The procedure below is the one that run followed, with what it cost
> written into it. `rbp0` is the authority, so it has no sync key to lose and its Pi-hole database is
> the one the standby pulls from.
>
> **Sources** `ansible/pi/hosts-pi.sh`, `ansible/pi/README.md`, `ansible/inventory/hosts.yml`, the `edge`
> and `all` group variables, `ansible/playbooks/templates/runners/`, the 26.04.1 image's `system-boot`
> partition read on 2026-11-24, and [`docs/audit/hosts-2026-11-24.md`](../audit/hosts-2026-11-24.md)

## What this touches

Two Raspberry Pi 4 boards outside the cluster. Each runs six containers from `/home/vronteix/dockers`:
Pi-hole, which is the LAN's DNS; Unbound, the recursor Pi-hole asks; wg-easy, which is the VPN, behind
Caddy for its TLS; and two exporters. What each machine is for is in
[the machines](../how-it-works/nodes.md); what it runs today is in the record.

| Host | Today | After | Hops |
|---|---|---|---|
| `rbp1` | 22.04.5, 5.15.0-1105-raspi | 26.04.1, 7.0.0-1017-raspi | none: the disk is overwritten |
| `rbp0` | 24.04.4, 6.8.0-1060-raspi | 26.04.1, 7.0.0-1017-raspi | none: the same |

**`rbp1` goes first.** `rbp0` answers DNS and WireGuard for the house, so while `rbp1` is down it is the
only resolver left. The other order takes the LAN's DNS offline with nothing behind it.

**A reflash is not an upgrade.** Nothing is carried across. The image writes a fresh root, and the state
that matters — Pi-hole's blocklists and query database, wg-easy's database with its peer set and panel
account, and the Pi-hole panel password in `pihole.env` — comes back from the copy taken in step 1. That
is why the Pis skip the two release hops the cluster nodes take.

## The image

Measured on 2026-11-24 by downloading the file and reading its partitions, not from release notes:

| | |
|---|---|
| File | `ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz` |
| URL | `https://cdimage.ubuntu.com/ubuntu/releases/26.04.1/release/ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz` |
| SHA256 | `d59ef9c6e85b906995501f166d00726ab80b59be7b65cdeac0fa31b996053e13` |
| Size | 1,528,288,776 bytes compressed; 4,918,114,816 bytes as an image |
| Built | 2026-08-26 |
| Partitions | 1: `system-boot`, FAT32, 512 MiB, starting at sector 2048 · 2: ext4 `LABEL=writable`, 4.1 GiB |
| Kernel in it | `linux-image-7.0.0-1017-raspi` 7.0.0-1017.17 and its modules, from the image's manifest |
| Firmware | `rpi-eeprom` 28.14-0ubuntu1 |
| Boot line | `current/cmdline.txt` holds `root=LABEL=writable rootfstype=ext4 … rootwait fixrtc`, and `config.txt` carries `arm_64bit=1` |

Verify before writing:

```bash
sha256sum ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz
# d59ef9c6e85b906995501f166d00726ab80b59be7b65cdeac0fa31b996053e13
```

**The image boots to no key.** Its own `user-data` creates an account `ubuntu` with password `ubuntu` and
sets `ssh_pwauth: false`, so a fresh boot has nothing you can log in with over the network. You write your
own `user-data` on the boot partition before the first boot — step 4. The image ships no avahi either, so
`rbp1.local` does not resolve until one is installed; the address comes from the router's DHCP lease.

## Before you start

- **One Pi at a time, `rbp1` first**, with the other answering `dig @192.168.1.22 <a LAN name>`.
- **A copy of the stack off the Pi**, taken in step 1, before the disk is overwritten.
- **`pihole.env` is yours.** It holds the Pi-hole panel password, it is gitignored, and `hosts-pi.sh`
  refuses to run without it rather than inventing one. Every other Pi-hole setting lives in
  `pihole.settings`, which the script renders from one template, so the two hosts cannot drift.
- **Three more files are yours, and the script refuses without them**: `certs/tls.pem` with
  `certs/tls-key.pem` (its TLS leaf and key, from `hack/internal-cert.sh --host`) and
  `certs/pihole.pem` (certificate and key in one file, for Pi-hole's own panel on 443, naming the
  host and `pi.hole`). wg-easy's own settings — account, Host (`vpn.ashuvidz.com`), port `51821`, DNS
  and peers — live in `config/wg-easy.db`, which `backup` copies with the rest. The file holds every
  peer's private key, so `setup` narrows it to `0600` once the panel has created it: a fresh container
  writes `0644`, and `verify` names the file when that mode is back.
- **Record what a reflash must not change**: `rpi-eeprom-update` and the USB disk's model and serial.
  The boot order lives in the EEPROM and survives an image write, so a version that moves afterwards is
  a firmware change nobody would notice for a month. Measured 2026-12-11: `rbp0` `2026-01-09`, `rbp2`
  `2023-01-11`, `rbp1` `2020-12-11` — three boards, three bootloaders.
- **The EEPROM must understand the image's boot layout, and a reflash does not change it.** The 26.04.1
  image roots in `config.txt`'s `os_prefix=current/`, with the kernel, initramfs, device trees and
  overlays under `current/`, and it selects a slot through `autoboot.txt`'s `tryboot_a_b=1`. `os_prefix`
  arrived in 2021 and `tryboot` in 2022. A loader older than that ignores both, looks for `/vmlinuz` at
  the root of the boot partition, finds nothing and stops before the kernel — a Pi that powers on, shows
  no address and never reaches SSH. Measured on `rbp1` with a 2020 loader on 2026-12-11. Either the
  EEPROM names a build from 2022 or later, or step 2b stages the files where the old loader looks; the
  first boot then brings the EEPROM up to the image's own version.
- **A copy of the stack off the Pi is the only copy of the sync key pair.** The nightly restic stream
  does not carry `/etc/wg-sync/id_ed25519` or the authority's `authorized_keys` line — `copy_state`
  leaves them out on purpose, because the stream has its own account and credentials. Only the stick
  copy from step 1 takes them. Skip the stick and the standby is rebuilt without its private key: it
  will pull nothing until a new pair is generated and its public half written into the authority's
  `authorized_keys` by hand, as a single restricted line (step 6).
- **Docker is not in the image**, and `setup` installs it (step 6): nothing on this host is installed by
  hand.

## Steps

**1. Confirm last night's snapshot.** The Pi writes its own repository at 04:30, so the reflash
restores from the bucket rather than depending on a stick. Check the newest snapshot is from the last
26 hours — [`restore.md`](restore.md) Section 5 has the whole procedure:

```bash
export RESTIC_REPOSITORY=s3:https://s3.gra.io.cloud.ovh.net/ashudev-homelab-backup/edge-<host>
restic snapshots --tag stream=edge-<host> --latest 1
```

If it is older, run `sudo /usr/local/sbin/hosts-pi.sh stream <host>` on the Pi before going further. A
USB copy is still worth taking as a second copy: the script reads the compose templates from beside
itself, so the `ansible/` tree travels with it, and `backup` refuses a directory on the stack's own
filesystem, so use a stick:

```bash
scp -r ansible vronteix@<host>:~/hosts
ssh vronteix@<host> lsblk -o NAME,SIZE,MODEL,TRAN   # the stick, not the SSD the Pi boots from
ssh vronteix@<host> sudo mount /dev/sdb1 /mnt
ssh vronteix@<host> sudo '~/hosts/pi/hosts-pi.sh backup /mnt <host>'
ssh vronteix@<host> sudo umount /mnt
```

The byte count it prints must be above 100 MB: anything smaller means `etc-pihole/gravity.db` was skipped.
Copy the stick's contents to the workstation before going further.

**2. Write the image.** With the SSD in a USB adapter on the workstation:

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL,TRAN   # the 1 TB Samsung SSD; never a name you assumed
sudo xzcat ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz |
  sudo dd of=/dev/sdX bs=4M conv=fsync status=progress
sync
```

**This destroys the disk it is pointed at.** A wrong letter destroys another one.

**2b. If the EEPROM predates the image's boot layout, stage the files where that loader looks.** Skip it
when `rpi-eeprom-update` names a bootloader from 2022 or later — `rbp0` does, `rbp1` did not. With
partition 1 of the written disk mounted at `/mnt`, on the machine that wrote it:

```bash
sudo mount /dev/sdX1 /mnt
sudo cp -a /mnt/current/vmlinuz /mnt/current/initrd.img /mnt/
sudo cp -a /mnt/current/*.dtb /mnt/
sudo cp -a /mnt/current/overlays /mnt/
sudo cp -a /mnt/current/cmdline.txt /mnt/cmdline.txt   # the image's root copy is empty
sync; sudo umount /mnt
```

This is the loader's own contract, not a hack around it: the image's `config.txt` names `kernel=vmlinuz`,
`cmdline=cmdline.txt` and `initramfs initrd.img followkernel`, and `os_prefix=current/` is what points
those names elsewhere. An old loader ignores `os_prefix` and finds the files at the root. The first boot
writes the EEPROM from the image's own `rpi-eeprom` (28.14), and from the next boot `os_prefix` is
honoured and the staged copies are ignored — the A/B layout is native again. Confirm with
`sudo rpi-eeprom-update`: `CURRENT` must read a 2026 build, not the 2020 one.

**3. Grow nothing yet.** The image is 4.6 GiB and the first boot expands the root partition to the disk.
Leave the partition table alone; step 5 checks the result, and `growpart` plus `resize2fs` is the manual
step if it did not happen.

**4. Put a key on it, or there is no way in.** Mount the boot partition and replace `user-data`:

```bash
sudo mount /dev/sdX1 /mnt
sudo tee /mnt/user-data >/dev/null <<'YAML'
#cloud-config
hostname: rbp1
ssh_pwauth: false
packages: [avahi-daemon]
users:
  - name: vronteix
    groups: [adm, sudo]
    shell: /bin/bash
    sudo: "ALL=(ALL) PASSWD:ALL"
    # no password here: this partition is plain FAT, so the value comes from the
    # vault after first boot (step 6); `verify` names the account while it is locked
    lock_passwd: true
    ssh_authorized_keys:
      - <one public key, pasted from ~/.ssh/*.pub on this machine>
YAML
sudo umount /mnt
```

A key in the repository is a name, not a credential: `trusted_ssh_keys` is committed on purpose, and a
public half cannot log in without the private half that stays on the laptop that made it. The line
pasted here is one of those keys — **paste one the list already declares**, because the layer's second
run replaces `vronteix`'s file with the declaration and removes a key outside it. It goes in at the
keyboard because a fresh image has no other way in. `PASSWD:ALL` keeps the human account's sudo asking
for a password, which is the layer's rule
([the automation account](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-24-automation-sudo-account.md)). Naming `users:` without
`- default` replaces the image's `ubuntu` account rather than adding to it.

**5. First boot, and the checks that say it is the right image.** Power the Pi with the disk attached, find
its address in the router's leases, then:

```bash
ssh vronteix@<address>
lsb_release -ds        # Ubuntu 26.04.1 LTS
uname -r               # 7.0.0-1017-raspi
df -h / /boot/firmware # root grown to the SSD; 497 M on /boot/firmware
findmnt -no SOURCE /   # the USB disk, not an SD card
ip -4 -o addr show scope global   # a 192.168.1.x address, not only fe80::
```

The last line is the one that catches a boot with no route. `rbp0`'s first boot on
2026-12-11 came up with a link-local address only: `systemd-networkd` was started in the initramfs,
stopped at switch-root and never restarted. `hosts-pi.sh verify` now names the same thing as
`DIFFERS this host has no global IPv4 address`; enabling `systemd-networkd` on that disk is the fix.

**6. Put the stack back, then let the script install the engine and own its files.**

**The first `sudo` below has no password to give.** Step 4's `user-data` sets `lock_passwd: true`, so a
fresh image answers `passwd -S vronteix` with `L` and `sudo` refuses before the first line runs.
`verify` names the same state from now on — `DIFFERS the vronteix account has no usable password` —
where every earlier run passed; that is the 2026-07-27 → 2026-12-12 state both Pis were in. Get a root
shell first by one of the three routes in step 8 (the shared copy's `ansible` grant, the offline disk,
or the console), then set the vault's `sudo <host>` entry — one per host, card #1588 — with
`sudo passwd vronteix`, and keep it: `%admins` is gone, so `sudo` asks for it from then on. It is set
by hand because the boot partition is plain FAT. `verify` reads the status only, never a value.

```bash
scp -r ansible vronteix@<host>:~/hosts          # a fresh image has no checkout
sudo mkdir -p /home/vronteix/dockers
sudo mount /dev/sdb1 /mnt
sudo ~/hosts/pi/hosts-pi.sh restore /mnt/dockers <host>
sudo ~/hosts/pi/hosts-pi.sh setup <host>
sudo ~/hosts/pi/hosts-pi.sh vpn-sync <host> --force     # rbp1 only
sudo ~/hosts/pi/hosts-pi.sh verify <host>
```

**A copy carried over `scp` arrives owned by whoever carried it.** `restore` copies with `cp -a`, so it
preserves the owner of the transfer, not the owner the snapshot describes: a tree pushed as `ansible`
leaves every file owned by that account, Pi-hole cannot read its own database, and `fluent-bit`
restart-loops on `cannot initialize root path /var/lib/fluent-bit` because the shipper's storage
directory must stay `root`-owned. Fix both before `setup` — `vronteix` is uid 1000 on the image:

```bash
sudo chown -R 1000:1000 /home/vronteix/dockers
sudo chown root:root /home/vronteix/dockers/logs/fluent-bit
```

**If the copy has no `wg/` directory, the standby's sync key is gone** — that is what a tree restored from
the bucket looks like, because the stream never carries the pair (step 1). Nothing regenerates it: make
a new pair on the standby and give the authority its public half as one restricted line.

```bash
ssh vronteix@rbp1 'sudo install -d -m 0700 -o root -g root /etc/wg-sync
  sudo ssh-keygen -t ed25519 -N "" -C wg-sync@rbp1 -f /etc/wg-sync/id_ed25519
  sudo chmod 0600 /etc/wg-sync/id_ed25519; sudo cat /etc/wg-sync/id_ed25519.pub'
```

On the authority that account's `authorized_keys` holds exactly one line, naming the standby's address in
`from=` and the one file it may read in `command=`:

```
restrict,command="/bin/cat /var/lib/wg-easy-sync/wg-easy.db",from="192.168.1.38" ssh-ed25519 AAAA… wg-sync@rbp1
```

A bare key is not enough, and worse than none: it hands that account a shell, and since the pull runs
`ssh` with no remote command, it receives a login instead of a database. `verify` reads the line back
and names the option that is gone — `restrict`, the forced `command=`, or the `from=` address — and
`setup` refuses to run without all three. A second key line is refused too, for the reason below.
Replace the file rather than
appending to it — `sshd` applies the first line that matches the key, so an earlier bare line keeps
winning:

```bash
ssh ansible@rbp0 'sudo install -o wg-sync -g wg-sync -m 0600 /tmp/wg-authline \
  /var/lib/wg-sync/.ssh/authorized_keys'
```

The order matters on `rbp1`. `restore` brings back both halves of the sync key with the rest of the
backup (`wg/` in the copy: `/etc/wg-sync/id_ed25519` and the account's `.ssh`), `setup` installs the
snapshot and sync units, and `vpn-sync --force` is what makes the standby agree with the authority
again: the stamp the backup restored describes the database as it stood then, so the first ordinary
run would otherwise refuse as a local edit. `--force` is for exactly this case — a host that was
rebuilt, not one that was edited. On `rbp0` the verb refuses: the authority carries no sync timer.

After `setup`, write `/etc/restic/edge.env` from the password manager before the first timer run:
four lines (`RESTIC_REPOSITORY`, `RESTIC_PASSWORD`, and the scoped S3 pair), root-owned and mode 0600,
with the item named in [`../secrets.md`](../secrets.md). `stream` refuses without it, and `verify` names
it when it is missing. If the stick is gone, the tree comes from the repository instead: on any machine
with restic and that file,

```bash
restic restore latest --target /tmp/pi-restore
scp -r /tmp/pi-restore/var/lib/pi-backup/tree vronteix@<host>:~
```

then point `restore` at `~/tree` — the snapshot stores `/var/lib/pi-backup/tree/…`, so the directory
handed to `restore` is the one holding `dockers/`.

`restore` copies the tree and then verifies, so on a fresh image it exits 1 for more than one reason: a
file the copy predates or the image does not have yet, and an engine that is not installed. Both are
`setup`'s job, and the `verify` that follows `setup` is the one whose exit code counts. `setup` writes the
files the stack mounts (`docker-compose.yml`, `pihole.settings`, `unbound.conf`,
`etc-dnsmasq.d/02-my-wildcard-dns.conf`),
the resolver list in `/etc/netplan/50-cloud-init.yaml`, the resolved drop-in
(`/etc/systemd/resolved.conf.d/90-pihole-resolvers.conf`), `/etc/docker/daemon.json` (restarting
Docker when it changed, which is what opens the `:9323` metrics endpoint Prometheus scrapes),
`/etc/hostname`, and the SSH and sudo policy:
the `00-homelab.conf` drop-in that closes password logins, the two directives in the main sshd config,
and the `%admins` grant and its group gone. It also turns on `ufw`: the edge rule set, default deny
incoming and allow routed, applied in that order so a run never closes the session that is adding the
rule for it. `sudo ufw status verbose` after `setup` answers `Status: active`, `Default: deny
(incoming), allow (outgoing), allow (routed)`, and the rules `ansible/pi/README.md` lists. It leaves the boot files alone: the image's copies are right
for the disk they were written to, and `restore` puts them back only when the backup's `cmdline.txt` names
this disk. It never writes `pihole.env`: after a reflash without the backup, the panel has no password
until one is set again, and the stack will not start without the file. `/etc/hosts` is cloud-init's: the
image rewrites it from its own template on every boot, so a script that owned it would be overwritten and
then report a difference no run could settle. Check the tree is readable by `vronteix` after the copy: a
`cp -a` from a stick keeps the owner it was written with.

A reflashed image is already close to that state, and the script is what settles it either way: this
`user-data` sets `ssh_pwauth: false` and `sudo: ALL=(ALL) PASSWD:ALL`, so it has no password login and no
grant. An image written before this record still carries cloud-init's `50-cloud-init.conf` with
`PasswordAuthentication yes` and the hand-added `%admins` line, and `setup` is what removes them — `verify`
names any of it that comes back. `setup` also writes `/etc/sudoers.d/00-homelab-automation` when the
grant is absent, and `verify` names that file and the missing `ansible` account. **After `setup`,
`sudo` on a Pi asks for `vronteix`'s password**: the `%admins` grant is gone and the `ansible` account
does not exist until step 8 creates it — the `verify` after step 8 is the one whose exit code counts.
That account's password is the one this step's opening note sets, so the run that follows answers the
prompt.

A fresh image also has no container runtime, and `setup` installs that too: `docker-ce`, `docker-ce-cli`,
`containerd.io` and `docker-compose-plugin` from Docker's own repository, then `vronteix` into the `docker`
group. The suite (the release name apt matches on) is read from the image's `/etc/os-release`; measured on
2026-11-25, Docker's repository carried the 26.04 suite (`resolute`) for arm64 with `docker-ce` 29.10.1 and
`docker-compose-plugin` 5.8.0, so Ubuntu's `docker.io` is never used. The packages are pinned by band, and
the pins live in the script's header. This step therefore needs the network, and it runs before the stack
starts. An engine already present outside its band is named and left alone: the script never upgrades a
runtime in place, so a Pi already running 28.3.2 moves on its next reflash, not through `setup`.

**`setup` is safe to re-run, and a run that stopped partway must be re-run.** It converges: `verify` then
prints `ok`. That was not true before 2026-12-11 — a run that died between writing
`/etc/systemd/resolved.conf.d/90-pihole-resolvers.conf` and restarting `systemd-resolved` left the stub
listening on `127.0.0.53:53`, and the retry saw the file unchanged and skipped the restart, so Pi-hole
could not bind `0.0.0.0:53` (`failed to create listening socket for port 53: Address in use`) while the
stack reported itself healthy. Two things made that dead end likely: the image carries no `bzip2`, which
the restic install needs, and the resolved restart sat after it. Both are fixed in the script — `bzip2`
is installed when missing, and the restart now asks the live socket as well as the file. A run on an
older tree that stops at `bunzip2: command not found` or leaves DNS silent is cleared by
`apt-get install -y bzip2` and `systemctl restart systemd-resolved`, then `setup` again.

Two waits keep a correct host from failing on its own first run. apt's install waits for
`/var/lib/dpkg/lock-frontend` (`DPkg::Lock::Timeout`, 300 s), because a fresh image starts
unattended-upgrades within minutes and a bare call aborted both 2026-12-11 runs. Before the first
`docker compose up`, `setup` also waits for `registry-1.docker.io` to resolve: it has just rewritten
netplan and restarted `systemd-resolved`, and a pull inside that window answered
`connect: network is unreachable` on `rbp0`. Neither wait fires on a host where the lock is free and
the name resolves; they only turn a race into a pause.

**7. Give the host the internal root, so a failed backup run can be exported.** `setup` installed the
backup units and their state timer, but the push to Loki verifies against the cluster's own CA, which a
fresh image does not trust. One copy per host:

```bash
scp ~/.config/secrets/kub-local/local-ca.pem vronteix@<host>:/tmp/
ssh vronteix@<host> 'sudo ~/hosts/pi/hosts-pi.sh monitor <host> --ca /tmp/local-ca.pem'
ssh vronteix@<host> 'sudo ~/hosts/pi/hosts-pi.sh logs <host>'
```

The last line must answer `exported N lines to Loki as {job="pi-diagnostics", host="<host>"}`; the six
`pi_backup_*` series then appear in Prometheus within a scrape. What each piece is for, and what to do
when a run fails later, is [the edge backup runbook](pi-backup.md).

**8. Bootstrap the layer.** Two runs, in this order: the first creates the `ansible` account holding the
keys `trusted_ssh_keys` declares — the same list `roles/accounts` writes into `vronteix`, so a reflashed
Pi is adopted by the line that is already there — and the second connects as it.

**Check `vronteix` can sudo before relying on `-K`.** Step 4's `user-data` sets `lock_passwd: true`, so a
fresh image has no password to type: `passwd -S vronteix` answers `L` and `sudo -n true` answers
"interactive authentication is required", which means `-K` cannot succeed and the account must exist
another way. `hosts-pi.sh verify` names the same lock from step 6 on, so a run that skipped this check
says so. Three routes, in the order to try them:

1. **The copy carried it.** If step 1 took the stick copy, `restore` writes `/etc/sudoers.d/00-homelab-automation`
   and the account it names arrives with the copy; `ssh ansible@<host> sudo -n true` answers and the two
   playbook runs below need no `-K` at all.
2. **Written on the offline disk**, exactly as `roles/automation` does — user `ansible`, shell `/bin/bash`,
   `/home/ansible/.ssh/authorized_keys` holding `trusted_ssh_keys`, and the one
   `ansible ALL=(ALL) NOPASSWD: ALL` line at `/etc/sudoers.d/00-homelab-automation` mode `0440`. The layer
   then reports no drift for the account, because the content is the role's own.
3. **The console**, for a host with no route at all: set `vronteix` the password its vault entry holds —
   `sudo <host>`, the account `verify` expects to find usable — and keep it, because `sudo` needs it
   from then on. The first playbook then runs with `-K`.

```bash
cd ansible
ansible-playbook playbooks/site.yml --limit rbp1 -e ansible_user=vronteix --tags automation -K   # only if `vronteix` has a password
ansible-playbook playbooks/site.yml --limit rbp1
ansible-playbook playbooks/site.yml --limit rbp1 --check   # expected: changed=0
```

The first run creates the account and writes the keys `trusted_ssh_keys` declares; the two real runs
write `/etc/sudoers.d/00-homelab-automation`, which `hosts-pi.sh setup` already left in place with the
same grant line. The `--check` run is the proof that the account and the grant are in place.

**9. Prove it.**

```bash
docker compose -f /home/vronteix/dockers/docker-compose.yml ps   # six services running
dig @192.168.1.38 <a LAN name> +short                            # Pi-hole answers
dig @192.168.1.38 example.com +short                             # and resolution works
resolvectl query example.com                                     # the host asks Pi-hole, not a public resolver
docker exec wg-easy wg show                                      # the peers are back
curl -s localhost:9902/metrics | head -3                         # the smartctl exporter
```

`resolvectl` is the line that catches the old netplan: an answer that does not come from `192.168.1.22`
or `192.168.1.38` means the host is resolving past its own blocklist.

Then the same steps are repeated for `rbp0`, once `rbp1` answers DNS. After both: run
`ansible/collectors/host-audit.sh` on each host and keep the report beside the 2026-11-24 record, update
the measured line in [the machines](../how-it-works/nodes.md), and prove the pair still agrees:

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
python3 hack/check_pihole_parity.py    # result: OK, or the settings that differ
```

The check reads both panels through their own API, over HTTPS, and trusts only each panel's own
certificate, kept in `hack/pihole/`. It is the one thing `hosts-pi.sh verify` cannot see: a setting
changed in a panel, a blocklist or a domain added to one host, lives in that host's `pihole.toml` and
in no file in this repository. It also compares each panel with the rendered `pihole.settings`, and
names each difference: a value the file and the panel disagree on, a rendered name the panel has no
key for, a rendered line no `setup` has applied yet (the environment is fixed when the container is
created), or a setting the file never declares. `ansible/pi/README.md` has the detail. The last one
is not drift between the hosts: it is a setting git cannot reproduce, and the operator decides
whether to add it to the file or change the panel. A reflash restores the panel certificate carried
in the backup, and that leaf can be older than the one pinned in `hack/pihole/` when the backup
predates a re-issue: the read then fails at the TLS handshake, before any setting is compared. Put
the current leaf back from the copy taken in step 1, or re-export the pair with the commands in the
script's header and commit them — the failure is by design, an unknown certificate being the one
thing this check must not accept silently.

A restore also brings back `pihole.toml` as the backup held it, so a value changed in a panel after
the snapshot returns with it. Two are expected to be FTL's defaults and carry no line in
`pihole.settings`: `webserver.headers` and `dns.bogusPriv`. The check names them as settings no
rendered line declares, and `ansible/pi/README.md` has the CLI calls that revert them.

## One apply at a time

`setup`, `restore` and a by-hand `vpn-sync` take an exclusive lock on the host —
`/run/hosts-pi/apply.lock` — before they write the first file, and hold it until the run exits. Two
sessions cannot both be inside: the second is refused at once and told who holds the host. The refusal
reads:

```text
another apply is inside rbp0: pid 4211 as root, tree abc1234, since 2026-12-10T12:10:04Z
wait for it to finish, then run this again; the lock is released when that process exits, …
```

- **What to do.** Wait for that run. It prints `changed=N` when it finishes, and the lock is released
  as its process exits — a killed run releases it too, and nothing has to be deleted or cleared.
  `ps -p <pid>` says whether the holder is still alive.
- **Never delete `/run/hosts-pi/apply.lock`.** The file is not a flag. `flock` (the kernel's lock on
  an open file) holds it, so deleting the file frees nothing and lets a second run start beside the
  first.
- **The run names the tree it applied.** `setup` hashes the script and every template it renders,
  prints `tree: applied <commit> (<fingerprint>)`, and writes the same line to
  `/var/lib/hosts-pi/applied-tree` with the account and the time. A run that replaces a different tree
  prints `tree: replaced …` first, naming the tree and the session it replaced. `restore` records the
  same line once its own `verify` agrees.
- **`verify` refuses a tree it did not apply.** When the tree doing the verification is not the one on
  the host, `verify` exits 1 with `DIFFERS the tree this host applied is …, not this one …`. That is
  the evidence that another checkout applied the host last: fetch the integration branch, copy that
  tree, and run `setup` and `verify` from it. A host that has never had an apply prints
  `tree: no apply recorded on this host yet` and does not fail on it.

The lock covers two runs that overlap. The stamp covers the other shape of the same collision: a
second session that starts after the first has finished, from a tree that predates a merged change.
It cannot be refused in advance — the host has no way to know which of two checkouts is newer — but
it is recorded, and the next `verify` from the right tree names what the host now holds. That is the
2026-12-10 incident on `rbp0` and `rbp1`: two applies ten minutes apart, the second reverting the
first, with nothing on the host saying so.

## The wg-easy panel

Since wg-easy 15 the VPN is configured in a web panel, not in files. The panel keeps everything in
`config/wg-easy.db`: the admin account, the address and port clients dial, the DNS servers and allowed
IPs handed to new clients, and the peer list itself. `backup` copies that file with the rest of the
stack, so a reflash brings the panel back as it was, peers included.

That file is also the host's biggest secret after `pihole.env`: every peer's private key and the
panel's password hash are in it, in clear. A fresh container writes it `0644`, which lets any local
account read every tunnel. `setup` narrows the copy the panel made to `0600` root-owned, and `verify`
reads the mode back; both Pis were narrowed by hand on 2026-11-26, and the script is what keeps it
there after a reflash or a `config` directory removed and rebuilt.

It answers at `https://vpn-rbp0.kub.local:8443` on `rbp0` and `https://vpn-rbp1.kub.local:8443` on
`rbp1`, on the host's own certificate. No other port publishes it. Declared 2026-11-26; the first
`setup` on a Pi is what applies it.

- **Caddy terminates the TLS.** The `Caddyfile` is rendered per host and proxies to `wg-easy:5000` over
  the compose network, where the panel listens and is not published. `INSECURE=false` is what makes the
  session cookie `Secure`; the hop from Caddy to the panel is plain HTTP on that private network alone,
  which is why `TRUSTED_PROXIES` names it.
- **The certificate is this host's own leaf.** `hack/internal-cert.sh --host vpn-rbp0.kub.local` signs
  it with the same root every client already trusts, and the pair is copied to `~/dockers/certs/tls.pem`
  and `tls-key.pem`. It is not the shared `*.kub.internal` leaf: that key on an edge host would be a key to
  every internal name. The leaf lasts two years; re-issue it before it expires, or a reflash restores an
  expired pair with the rest of the stack.
- **The panel has no gate, by decision.** It signs in with its own account and password, and nothing on
  an edge host goes through authentik: the VPN is the way back into the LAN, so it must open when the
  cluster is down ([the record](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-26-edge-pis-local-auth-only.md)).
  `wg-easy.env` and its unused OIDC secret were removed with the failover change on 2026-11-27.
- **The published UDP port is the same on both, but the router still ties a client to one host.** The
  interface listens inside the container on the port the panel names, and the stack maps the same
  number to the host on both hosts (`51821`), because keepalived moves `192.168.1.9` between them. The
  box's forwards do not name that address yet (measured 2026-12-10): `51821/udp` goes to `rbp0` and
  `51822/udp` to `rbp1`, and moving them is card #1197. Changing one without the other leaves clients
  dialling a closed port: the tunnel is up in the panel and nothing connects.
- **The DNS handed to peers is `192.168.1.22` then `192.168.1.38`**, the two Pi-holes in that order, in
  both panels (set 2026-11-27). It is the panel's default, and every existing peer carries the same
  pair: a peer's own DNS entry overrides the default, and that entry is what its downloaded profile is
  built from, so a peer whose profile predates a change keeps the old list until it imports a fresh one.
  The value lives in `config/wg-easy.db` and in no file here, which is why it is written down; `backup`
  carries it with the rest of the stack.
- **A v14 environment file in front of this container stops it.** v15 exits on startup when `PASSWORD`
  or `PASSWORD_HASH` is in its environment, naming the migration page. The stack passes no `env_file`
  at all since 2026-11-27.
- **The admin password is reset from the host**, not by editing a file:
  `docker compose exec wg-easy cli db:admin:reset` (or `--password <new>`).

**A peer's query arrives as the panel network, not as its tunnel address.** wg-easy masquerades the
tunnel's traffic to its own compose address, `172.30.0.2`, so `ufw` admits 53 from `172.30.0.0/24`
beside the LAN and `10.8.0.0/24`, and a peer resolves through this host's Pi-hole. What the query log
cannot say is which peer asked: every tunnel query is `172.30.0.2`. Until that rule was added on
2026-11-27 nothing admitted the source, and `/var/log/ufw.log` named the block for each query a peer
sent.

## Rolling back

There is no downgrade here either: the way back is the outgoing release's image on the same disk, then
`restore` from the copy taken in step 1 — the USB stick, or the Pi's own repository when there is none. Keep that image file until the new host has answered DNS and
served its stack for a day — `pihole.env` and the state come back from the backup, and nothing on the Pi
writes outside `dockers` except the boot files, which `backup` copies, and the netplan file, which `setup`
rewrites from the template.

If the new image will not boot, the EEPROM's boot order is intact, so the fix is another image write
rather than a firmware change. That is the one failure this procedure cannot walk back one step at a
time, and why the copy in step 1 leaves the Pi first.

## What the first run has to answer

- **Whether `hosts-pi.sh setup` accepts the image's boot files** as they are. The image's `config.txt` uses
  `os_prefix=current/` and a `[tryboot]` section the old disk's copy may not have; the script reproduces a
  file that exists rather than inventing one, and the first run is where that is proved.
- **The uid `vronteix` gets** from cloud-init (1000 unless the file says otherwise) against the one the old
  disk had. A container that writes into a directory owned by another id shows it as a permission error, not
  as a uid mismatch.
