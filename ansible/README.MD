# Ansible

Host preparation for the seven machines: four K3s nodes converged in place, two edge Pis reflashed,
one OVHcloud VPS outside the house.
What the layer owns, what each role changes, the two-step first run on a new host and what it
deliberately leaves alone are on one page:
[`docs/how-it-works/ansible.md`](../docs/how-it-works/ansible.md).

Five things in this directory are not roles:

| Path | What it is |
|---|---|
| `pi/hosts-pi.sh` | the two Pis, which are reflashed and so cannot be configured by Ansible; `pi/README.md` is its page |
| `collectors/host-audit.sh` | a read-only report of what a host actually is, below |
| `collectors/network-audit.sh` | the same report for the two MikroTik switches and the router, below |
| `switches/switch-change.sh` | carries one `.rsc` change onto a switch with an undo armed first, below |
| `lib/targets.sh` | the `name=host` target-list parser both network scripts source |

## Seeing a host without touching it

`collectors/host-audit.sh` reads a host and prints a Markdown report — packages, kernel and sysctl,
services and timers, network, firewall, storage and exports, containers, K3s, GPU, Pi firmware, SSH and
sudoers, upgrade readiness, recent errors — and writes nothing, starts nothing, changes nothing:

```bash
mkdir -p /tmp/opencode/host-audit
sudo ./collectors/host-audit.sh > /tmp/opencode/host-audit/$(hostname).md
sudo AUDIT_NETWORK=1 ./collectors/host-audit.sh   # also asks apt and do-release-upgrade -c
```

Every value passes through a redactor before it is printed: a secret's value becomes `<redacted>` and
its key stays, so a report line reads `token: <redacted>`. `hack/tests/test_host_audit.py` holds the
proof in both directions — the shapes it must remove (K3s token, WireGuard keys, env files, URL
credentials, presigned URLs, JWTs, PEM blocks) and the settings it must leave alone
(`PasswordAuthentication no`, `vm.swappiness = 60`, a sudoers line). A non-root run still prints, marks
what it could not read, and is not worth trusting until it is rerun under `sudo`.

## Seeing the network hardware without touching it

`collectors/network-audit.sh` reads the two MikroTik switches and prints one Markdown page. Each
switch gets the device's own `/export`, a status block with its identity, model, serial, RouterOS
version and uptime, and a table of the ports, with link state and negotiated speed. After the two
switches comes the Livebox: the status its login page answers with, the firmware build named in that
page, and the port forwards, marked as remembered rather than read because they need the admin
password. What looks like a credential inside an export comes out as `<redacted>`.

Nothing is written and nothing is changed: the switch half runs `/print`, `/export` and one port-state
query each, and the Livebox gets a single unauthenticated GET.

It signs in with a key, as a RouterOS user that can sign in, print and export, and change nothing else.
That is the `read` policy plus the `ssh` one, because RouterOS counts SSH access as a policy of its
own: a group holding `read` alone cannot open the session.

Make the pair on your machine with no passphrase, copy the public half to the switch with an account
that can still sign in, and open a session there:

```bash
ssh-keygen -t ed25519 -N '' -f ~/.ssh/network-audit
scp ~/.ssh/network-audit.pub admin@192.168.1.11:
ssh admin@192.168.1.11
```

Then in that session, once per switch:

```
/user group add name=audit policy=read,ssh
/user add name=audit group=audit
/user ssh-keys import public-key-file=network-audit.pub user=audit
```

The import comes last because it names the account, which has to exist by then. The script reads
`~/.ssh/network-audit` unless `NET_AUDIT_KEY` names another file, and a RouterOS build too old to
import an ed25519 key needs an RSA one: `ssh-keygen -t rsa -b 4096 -N '' -f ~/.ssh/network-audit`.

Then, from this directory:

```bash
./collectors/network-audit.sh > /tmp/opencode/network-audit.md
NET_AUDIT_FROM_FIXTURE=../hack/fixtures/network ./collectors/network-audit.sh   # no device touched
```

The default targets are `crs326=192.168.1.11` and `crs309=192.168.1.43`, which `NET_AUDIT_TARGETS`
overrides; `./collectors/network-audit.sh --help` lists the rest of the variables. The page goes to
stdout, and a device that does not answer is reported in it rather than on the terminal: the exit is 0
when at least one switch answered it, 1 when none did, 2 on a usage error.

Neither switch holds this `audit` account until the three commands above are run once per switch, so
the collector reports a device that does not answer rather than configuration until then. The *write*
account, and the key custody that goes with it — `deploy`, the same key-only login with
`read,write,ssh,test` and no `policy`, its private half under a UNIX user the agent's shell cannot
read — is [the switch access runbook](../docs/runbooks/switch-access.md).

<!-- Do not cite a snapshot page from here until one exists: `hack/check_docs.py` resolves every
`docs/*.md` path in the repository and fails on one that is not there yet. -->

## Changing a switch configuration with a way back

`switches/switch-change.sh` carries one `.rsc` fragment onto a MikroTik switch and arms the way back
first. It reads the switch, renders an undo file from the change and the export taken before it,
shows the undo, and — only then — uploads both files and adds a one-shot scheduler entry that runs the
undo at the device clock's now plus the window:

```bash
install -m 0640 ansible/switches/changes/<your-change>.rsc \
  /var/lib/switch-change/inbox/<your-change>.rsc
sudo -u netcfg /usr/local/sbin/switch-apply --target crs326 \
  --change /var/lib/switch-change/inbox/<your-change>.rsc --dry-run
sudo -u netcfg /usr/local/sbin/switch-apply --target crs326 \
  --change /var/lib/switch-change/inbox/<your-change>.rsc
```

The gate copies the change out of the inbox and hands the script that copy, so a refusal from the
script names the staged file rather than the one you wrote. Running `./switches/switch-change.sh`
directly is the same script with no gate: it is for `netcfg` at this machine, because the key is that
account's, and not for the agent's shell.

`--dry-run` prints the undo and writes nothing; `--arm-only` arms the undo for a change applied by
hand from Winbox; `--window` defaults to `10m` with a one-hour ceiling. The change file is refused
before anything is written when a line cannot be inverted, and any line under `/system scheduler`,
`/system reset`, `/system reboot`, `/system backup`, `/system upgrade`, `/user`, `/file` or a bare
`/import` is refused outright: those could
remove the timer, the undo file or the account that cancels it. What a change file looks like is
`switches/changes/README.md`; the procedure, the exit codes and what a fired undo means are
[`docs/runbooks/switch-change.md`](../docs/runbooks/switch-change.md).

It is run through the gate `/usr/local/sbin/switch-apply`, as the `netcfg` account, which holds the
key at `/home/netcfg/.ssh/switch-deploy`: the agent's shell runs the command and never reads the key.
The script then signs in on the switch as `deploy` — the account card #485 created, holding `read`,
`write`, `ssh` and `test`. Installing the gate, the digest it holds the script to and the sudoers rule
that allows the one command are in
[`docs/runbooks/switch-access.md`](../docs/runbooks/switch-access.md). The binary backup needs
`policy` on top of that, which #485 does not grant: a refused backup prints
`no binary fallback for this run` and the run carries on armed, because the textual undo does not
depend on it.

Unlike the collector it inherits its shape from, this script writes to a switch: two `.rsc` files, one
scheduler entry, and the backup when the account may take one. Everything it writes is named after the
run (`undo-<id>.rsc`, `change-<id>.rsc`, `revert-<id>`, `pre-<id>.backup`). Every path that reaches
the device and then fails takes back what it put there; the two that deliberately leave files are
exit 5, where the switch stopped answering and nothing is claimed about it, and an interrupt, where
the timer stays armed on purpose and the command that cancels it is printed.

