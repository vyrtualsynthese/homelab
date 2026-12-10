# Edge Pi automation grant Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `ansible/pi/hosts-pi.sh` write, verify and back up the edge Pis' `ansible` passwordless sudo grant, so the script's ownership claim and the hosts' state agree.

**Architecture:** The grant file stays owned by `ansible/roles/automation`; the Pi script repairs it only when the grant line is absent, so the two writers never flip it. `verify` reads it back, `render` prints it, and `backup`/`restore` carry it.

**Tech Stack:** Bash (`ansible/pi/hosts-pi.sh`), pytest (`hack/tests/test_pi_script.py`), Markdown pages.

**Spec:** `docs/superpowers/specs/2026-12-10-edge-pi-automation-sudoers-design.md`

## Global Constraints

- `PI_ROOT` must keep working: no `visudo`, no `chown` under a fixture.
- `setup` stays idempotent: a converged host prints `changed=0`.
- The grant line is exactly `ansible ALL=(ALL) NOPASSWD: ALL`; the role's `{{ automation_user }}` is `ansible`.
- The file is `0440 root:root` on a real host.

## Review Focus

- A reflashed Pi before step 8: `verify` must name the missing account, and the reflash runbook must say that verify is expected to fail until step 8.
- A host where the role already wrote a different header: `setup` must not rewrite it.
- A grant file that exists but is world-readable: `verify` must name the mode.

---

### Task 1: The grant file in `hosts-pi.sh`

**Files:**
- Modify: `ansible/pi/hosts-pi.sh` (constants near line 69; `desired_*` near `desired_sshd_dropin`; `ensure_sudo_policy`; `cmd_render`; `cmd_verify`)
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Produces: `AUTOMATION_SUDOERS="/etc/sudoers.d/00-homelab-automation"`, `AUTOMATION_USER="ansible"`, `AUTOMATION_GRANT="$AUTOMATION_USER ALL=(ALL) NOPASSWD: ALL"`, `desired_automation_sudoers()` (prints the file content), `ensure_automation_sudoers()` (called by `ensure_sudo_policy`).
- Produces: the `render` section header `--- /etc/sudoers.d/00-homelab-automation`.

- [ ] **Step 1: Write the failing tests**

Append to `hack/tests/test_pi_script.py`:

```python
AUTOMATION_SUDOERS = "etc/sudoers.d/00-homelab-automation"
AUTOMATION_GRANT = "ansible ALL=(ALL) NOPASSWD: ALL"
AUTOMATION_HEADER = "--- /etc/sudoers.d/00-homelab-automation\n"


def test_setup_writes_the_automation_grant_when_it_is_absent(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    path = root / AUTOMATION_SUDOERS
    assert not path.exists()
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stdout + out.stderr
    assert AUTOMATION_GRANT in path.read_text().splitlines()
    assert path.stat().st_mode & 0o777 == 0o440
    assert f"sudo: wrote /{AUTOMATION_SUDOERS}" in out.stdout


def test_setup_leaves_the_roles_own_automation_grant_alone(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    path = root / AUTOMATION_SUDOERS
    path.write_text(
        "# Written by ansible/roles/automation; an edit here is reverted on the next run.\n"
        "# One account, not a group.\n"
        f"{AUTOMATION_GRANT}\n"
    )
    path.chmod(0o440)
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stdout + out.stderr
    assert f"sudo: wrote /{AUTOMATION_SUDOERS}" not in out.stdout
    assert path.read_text().startswith("# Written by ansible/roles/automation")


def test_verify_names_the_missing_automation_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    (root / AUTOMATION_SUDOERS).unlink()
    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert f"MISSING {root}/{AUTOMATION_SUDOERS}" in out.stdout


def test_verify_names_a_changed_automation_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    path = root / AUTOMATION_SUDOERS
    path.write_text(path.read_text().replace("NOPASSWD: ALL", "NOPASSWD: /bin/true"))
    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert f"DIFFERS {root}/{AUTOMATION_SUDOERS}" in out.stdout


def test_verify_names_a_world_readable_automation_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    (root / AUTOMATION_SUDOERS).chmod(0o644)
    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert f"DIFFERS {root}/{AUTOMATION_SUDOERS}: mode 644, not 440" in out.stdout


def test_the_automation_grant_write_is_validated_with_visudo():
    text = SCRIPT.read_text()
    assert "visudo -cf" in text
    edit = text.index("visudo -cf", text.index("ensure_automation_sudoers"))
    assert text.rindex('-z "$ROOT"', 0, edit) > text.index("ensure_automation_sudoers")


def test_the_pi_and_the_ansible_layer_write_the_same_automation_grant():
    role = (REPO / "ansible/roles/automation/tasks/main.yml").read_text()
    variables = yaml.safe_load(
        (REPO / "ansible/inventory/group_vars/all.yml").read_text()
    )
    assert variables["automation_user"] == "ansible"
    assert "{{ automation_user }} ALL=(ALL) NOPASSWD: ALL" in role
    rendered = rendered_section("rbp0", AUTOMATION_HEADER)
    assert AUTOMATION_GRANT in rendered.splitlines()
```

- [ ] **Step 2: Run the tests, expect failures**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "automation_grant"`
Expected: FAIL — the tests call a file and a section that do not exist.

- [ ] **Step 3: Implement the constants, the content and the write**

In `ansible/pi/hosts-pi.sh`, beside `CLOUD_INIT_SUDOERS`:

```bash
AUTOMATION_USER="ansible"
AUTOMATION_SUDOERS="/etc/sudoers.d/00-homelab-automation"
AUTOMATION_GRANT="$AUTOMATION_USER ALL=(ALL) NOPASSWD: ALL"
```

Add the content beside `desired_sshd_dropin`:

```bash
# The same one line ansible/roles/automation writes, with this script's header.
# `ensure_automation_sudoers` leaves the role's copy alone: two writers that
# rewrite each other's header make every run print `changed`.
desired_automation_sudoers() {
    printf '%s\n' \
        '# Written by ansible/pi/hosts-pi.sh; an edit here is reverted on the next run.' \
        "# The ansible account's one grant; ansible/roles/automation writes the same line." \
        "$AUTOMATION_GRANT"
}
```

Add the repair inside `ensure_sudo_policy`, after the `%admins` block:

```bash
ensure_automation_sudoers() {
    local file="$ROOT$AUTOMATION_SUDOERS" tmp

    if [ -f "$file" ] && grep -qxF "$AUTOMATION_GRANT" "$file"; then
        if [ "$(stat -c %a "$file")" != "440" ]; then
            chmod 0440 "$file"
            CHANGED=$((CHANGED + 1))
            echo "sudo: set $AUTOMATION_SUDOERS to 0440"
        fi
        if [ -z "$ROOT" ] && [ "$(stat -c %U:%G "$file")" != "root:root" ]; then
            chown root:root "$file"
            CHANGED=$((CHANGED + 1))
            echo "sudo: set $AUTOMATION_SUDOERS to root:root"
        fi
        return 0
    fi

    tmp="$(mktemp)"
    desired_automation_sudoers > "$tmp"
    if [ -z "$ROOT" ]; then
        if ! visudo -cf "$tmp" >/dev/null; then
            rm -f "$tmp"
            echo "refusing: the automation grant does not pass visudo; $AUTOMATION_SUDOERS is untouched" >&2
            exit 1
        fi
        install -m 0440 -o root -g root "$tmp" "$file"
    else
        mkdir -p "$(dirname "$file")"
        cat "$tmp" > "$file"
        chmod 0440 "$file"
    fi
    rm -f "$tmp"
    CHANGED=$((CHANGED + 1))
    echo "sudo: wrote $AUTOMATION_SUDOERS"
}
```

Call `ensure_automation_sudoers` at the end of `ensure_sudo_policy`.

- [ ] **Step 4: Add the render section and the verify checks**

In `cmd_render`, after the `$CLOUD_INIT_SUDOERS` block:

```bash
echo "--- $AUTOMATION_SUDOERS"
echo "written when the grant is absent; ansible/roles/automation writes the same line"
desired_automation_sudoers
```

In `cmd_verify`, after the `$CLOUD_INIT_SUDOERS` check:

```bash
if [ ! -f "$ROOT$AUTOMATION_SUDOERS" ]; then
    echo "MISSING $ROOT$AUTOMATION_SUDOERS"
    problems=1
else
    if ! grep -qxF "$AUTOMATION_GRANT" "$ROOT$AUTOMATION_SUDOERS"; then
        echo "DIFFERS $ROOT$AUTOMATION_SUDOERS: no '$AUTOMATION_GRANT' line"
        problems=1
    fi
    if [ "$(stat -c %a "$ROOT$AUTOMATION_SUDOERS")" != "440" ]; then
        echo "DIFFERS $ROOT$AUTOMATION_SUDOERS: mode $(stat -c %a "$ROOT$AUTOMATION_SUDOERS"), not 440"
        problems=1
    fi
    if [ -z "$ROOT" ] && [ "$(stat -c %U:%G "$ROOT$AUTOMATION_SUDOERS")" != "root:root" ]; then
        echo "DIFFERS $ROOT$AUTOMATION_SUDOERS: owner $(stat -c %U:%G "$ROOT$AUTOMATION_SUDOERS"), not root:root"
        problems=1
    fi
fi
if [ -z "$ROOT" ] && ! getent passwd "$AUTOMATION_USER" >/dev/null 2>&1; then
    echo "MISSING the $AUTOMATION_USER account (pi-reflash.md step 8 creates it)"
    problems=1
fi
```

- [ ] **Step 5: Run the tests**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add ansible/pi/hosts-pi.sh hack/tests/test_pi_script.py
git commit -m "🔒 fix(pi): own the edge Pis' automation sudo grant"
```

### Task 2: Backup and restore carry the grant

**Files:**
- Modify: `ansible/pi/hosts-pi.sh` (`copy_state`, `cmd_restore`)
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Consumes: `AUTOMATION_SUDOERS` from Task 1.
- Produces: `<backup>/etc/sudoers.d/00-homelab-automation` in the backup tree, restored at `0440 root:root`.

- [ ] **Step 1: Write the failing test**

Add to `hack/tests/test_pi_script.py`:

```python
def test_backup_and_restore_carry_the_automation_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    backup = tmp_path / "backup"
    out = run("backup", str(backup), "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    copied = backup / AUTOMATION_SUDOERS
    assert copied.exists(), "a reflash copy that loses the grant is not a reflash copy"
    (root / AUTOMATION_SUDOERS).unlink()
    out = run("restore", str(backup), "rbp1", root=root)
    assert out.returncode == 0, out.stdout + out.stderr
    restored = root / AUTOMATION_SUDOERS
    assert AUTOMATION_GRANT in restored.read_text().splitlines()
    assert restored.stat().st_mode & 0o777 == 0o440
```

- [ ] **Step 2: Run it, expect failure**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py::test_backup_and_restore_carry_the_automation_grant`
Expected: FAIL on `assert copied.exists()`.

- [ ] **Step 3: Implement the copy both ways**

In `copy_state`, after the `hostname` loop:

```bash
if [ -f "$ROOT$AUTOMATION_SUDOERS" ]; then
    mkdir -p "$dest$AUTOMATION_SUDOERS"
    cp -a "$ROOT$AUTOMATION_SUDOERS" "$dest$AUTOMATION_SUDOERS"
fi
```

In `cmd_restore`, after the `hostname` loop:

```bash
if [ -f "$dir$AUTOMATION_SUDOERS" ]; then
    mkdir -p "$(dirname "$ROOT$AUTOMATION_SUDOERS")"
    cp -a "$dir$AUTOMATION_SUDOERS" "$ROOT$AUTOMATION_SUDOERS"
    chmod 0440 "$ROOT$AUTOMATION_SUDOERS"
    [ -n "$ROOT" ] || chown root:root "$ROOT$AUTOMATION_SUDOERS"
fi
```

- [ ] **Step 4: Run the whole Pi suite**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py`
Expected: PASS, including `test_backup_then_restore_puts_the_stack_back`.

- [ ] **Step 5: Commit**

```bash
git add ansible/pi/hosts-pi.sh hack/tests/test_pi_script.py
git commit -m "🔒 fix(pi): keep the automation grant in the reflash copy"
```

### Task 3: The prose that still says a Pi has no account

**Files:**
- Modify: `ansible/pi/README.md` (the owned-path table, the SSH/sudo bullet)
- Modify: `docs/how-it-works/ansible.md` (`## The two Pis are the exception`)
- Modify: `docs/runbooks/pi-reflash.md` (step 6 paragraph and step 8)

- [ ] **Step 1: Correct the Pi README**

Add one row after the `/etc/sudoers.d/90-cloud-init-users` row:

```markdown
| `/etc/sudoers.d/00-homelab-automation` | yes, when the grant is absent | the one passwordless grant, `ansible ALL=(ALL) NOPASSWD: ALL`. `roles/automation` writes it on the Ansible runs; `setup` writes it on a reflashed Pi that has not had them, and `verify` names it when it is gone |
```

In the SSH/sudo bullet, after the sentence naming `roles/automation`'s grant, add:

```markdown
  `setup` writes the same file when it is absent and `verify` names it, and `backup` carries it with
  the rest of the reflash copy.
```

- [ ] **Step 2: Correct the layer page**

Replace the `## The two Pis are the exception` section in `docs/how-it-works/ansible.md` with a
section that says both Pis were reflashed and now carry the account (measured 2026-12-10), that
`--limit cluster` is only for a Pi whose reflash has not had step 8 yet, and that `hosts-pi.sh setup`
writes the grant while step 8 creates the account and its keys. Keep the paragraph on what
`hosts-pi.sh` owns; cite card #731 and the design page.

- [ ] **Step 3: Correct the reflash runbook**

In step 6, replace the sentence saying there is no automation account on a Pi until the Pis are
reflashed with the current state: `setup` writes the grant file when absent and the account itself
comes in step 8, so `verify` names the missing account until step 8 has run. In step 8, add that the
two runs create the account and its keys and that `hosts-pi.sh` already carries the grant line.

- [ ] **Step 4: Run the documentation checks**

Run: `git add -A && hack/check-docs.sh --base origin/develop`
Expected: `0 documentation problem(s)`, or only the known staleness report.

- [ ] **Step 5: Commit**

```bash
git add ansible/pi/README.md docs/how-it-works/ansible.md docs/runbooks/pi-reflash.md
git commit -m "📝 docs(pi): the edge Pis carry the automation account"
```

## Verification

- `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests` — all green.
- `hack/check-charts.sh` — unchanged charts still render (the change touches no chart).
- `hack/check-docs.sh --base origin/develop` — clean.
- On the two hosts, read-only: `ssh -i ~/.ssh/homelab_live ansible@192.168.1.22 'id; sudo -n -l'` and
  the same for `.38` — `uid=1001(ansible)` and `(ALL) NOPASSWD: ALL`.
