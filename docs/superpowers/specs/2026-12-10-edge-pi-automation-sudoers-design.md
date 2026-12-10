# The edge Pis keep their automation account — design

> **In one line.** Both edge Pis carry the `ansible` account and its passwordless sudo grant; the Pi
> script will write that grant when it is missing, verify it, and carry it through backup, so the
> script's claim and the host's state agree.
>
> **Use it when** you work card #731, or you are about to change what `ansible/pi/hosts-pi.sh` owns.
> **Kind:** record · **Board:** homelab, card #731

## The decision

**Own it.** The account stays, and it stays owned by `ansible/roles/automation`: the role creates the
account, writes the declared keys and writes
`/etc/sudoers.d/00-homelab-automation` (`ansible ALL=(ALL) NOPASSWD: ALL`, `0440 root:root`,
`visudo`-validated). `ansible/inventory/hosts.yml` already lists `rbp0` and `rbp1` in the `edge` group
as `ansible`, and step 8 of `docs/runbooks/pi-reflash.md` is the two runs that put both back on a
reflashed image.

What was false is the Pi script's side of the story: `hosts-pi.sh` is described as owning the Pis' SSH
and sudo policy, but neither `setup` nor `verify` named that file, and `backup` did not carry it.

## What changes

- `hosts-pi.sh` gains `AUTOMATION_SUDOERS`, `AUTOMATION_USER` and `AUTOMATION_GRANT` beside the
  existing sudo constants, and `ensure_automation_sudoers` inside `ensure_sudo_policy`:
  - when the file is absent, or present without the grant line, it writes the file (validated by
    `visudo` on a real host, `0440 root:root`);
  - when the file already carries the grant — which is what `roles/automation` writes — it leaves the
    content alone, so the two writers do not flip the file on every run; after a repair, the first
    Ansible run rewrites its header once and the two agree from then on;
  - it fixes the mode and owner whenever they are wrong.
- `render` prints the file's intended content; `verify` names a missing file, a missing grant line, a
  wrong mode or owner, a file `visudo` refuses, and (on a real host) a missing `ansible` account.
- `copy_state` puts the file into the backup, and `restore` puts it back `0440 root:root`, refusing a
  symlink or a copy `visudo` rejects. The copy is inert until the account exists, and `setup` writes
  it anyway; carrying it keeps a pre-reflash copy faithful and closes the gap the card names.
- A test compares the grant line with the role's `{{ automation_user }}` line, so the two records
  cannot drift — the guard the sshd policy already has.
- The prose that still says a Pi has no automation account is corrected:
  `docs/how-it-works/ansible.md`, `docs/runbooks/pi-reflash.md` and the Pi README's table.

## What does not change

The account, its group, its home and its key list stay `roles/automation`'s. The Pi script cannot
duplicate the declared key list without becoming a second source for the fleet's trust, and that is
the thing the 2026-11-25 design chose to keep in one variable.

## Alternatives, and why not

- **Remove the account.** Would drop `edge` from the automation role, contradict the 2026-11-24
  decision and reflash step 8, and make `make check` on the Pis need the operator's password.
- **Verify only, never write.** Then a reflashed Pi that has not had step 8 fails `verify` with
  nothing that repairs it, and the repair is a two-run Ansible bootstrap the script does not own.
- **Move the account and keys into the Pi script.** A second copy of `trusted_ssh_keys` and of the
  account's shape; the drift test would have to cover the whole trust model, not one line.

## Constraints

- `PI_ROOT` must keep working: the write skips `visudo` and `chown` there, exactly as the `%admins`
  edit does, and the tests run against a fixture.
- `setup` must stay idempotent: a converged host prints `changed=0`.
- No secret is touched; the file is one grant line and two comments.
