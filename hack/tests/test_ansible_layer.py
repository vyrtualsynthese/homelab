import os
import pathlib
import re
import subprocess
from types import SimpleNamespace

import jinja2
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
ANSIBLE = REPO / "ansible"


def load(path):
    return yaml.safe_load((ANSIBLE / path).read_text())


def test_inventory_has_seven_hosts_in_five_groups():
    inv = load("inventory/hosts.yml")["all"]["children"]
    assert sorted(inv["cluster"]["hosts"]) == ["nas", "nuc0", "rbp2", "streaming"]
    assert sorted(inv["servers"]["hosts"]) == ["nuc0", "rbp2", "streaming"]
    assert sorted(inv["edge"]["hosts"]) == ["rbp0", "rbp1"]
    assert sorted(inv["storage"]["hosts"]) == ["nas"]
    assert sorted(inv["external"]["hosts"]) == ["ovh-box-1"]


def test_every_host_has_an_address_from_the_record():
    inv = load("inventory/hosts.yml")["all"]["children"]
    seen = {
        host: spec["ansible_host"]
        for group in inv.values()
        for host, spec in group["hosts"].items()
    }
    assert seen == {
        "nas": "192.168.1.41",
        "nuc0": "192.168.1.27",
        "streaming": "192.168.1.46",
        "rbp2": "192.168.1.48",
        "rbp0": "192.168.1.22",
        "rbp1": "192.168.1.38",
        "ovh-box-1": "178.32.235.143",
    }


def yaml_files():
    return sorted(list(ANSIBLE.rglob("*.yml")) + list(ANSIBLE.rglob("*.yaml")))


def test_an_address_is_written_once():
    for path in yaml_files():
        if path.name == "hosts.yml":
            continue
        assert "192.168.1." not in path.read_text(), (
            f"{path} repeats an address; read it from hostvars instead"
        )


def test_site_lists_every_role_that_exists():
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    roles = sorted(p.name for p in (ANSIBLE / "roles").iterdir() if p.is_dir())
    assert roles, "no roles yet"
    for role in roles:
        assert f"- {role}" in site or f"- role: {role}" in site, (
            f"{role} is not reached from site.yml"
        )


def test_every_role_declares_its_metadata():
    for role in (ANSIBLE / "roles").iterdir():
        if role.is_dir():
            meta = yaml.safe_load((role / "meta/main.yml").read_text())
            assert meta["galaxy_info"]["role_name"] == role.name


def test_lock_timeout_is_set_and_short():
    cfg = (ANSIBLE / "ansible.cfg").read_text()
    assert "lock_timeout" in cfg
    assert "inventory = inventory/hosts.yml" in cfg


def test_the_one_passwordless_grant_left_names_the_automation_account():
    """`%admins ALL=(ALL) NOPASSWD: ALL` is removed because it follows every
    account that joins the group. What stays is one account's, in a file this
    layer owns, `0440` and checked by visudo: unattended runs cannot type the
    password the removal would otherwise put in `become`'s way."""
    offenders = []
    for path in yaml_files():
        text = path.read_text()
        if "NOPASSWD: ALL" not in text:
            continue
        removing = "state: absent" in text
        granting = "roles/automation/" in path.as_posix()
        if not (removing or granting):
            offenders.append(path.relative_to(ANSIBLE).as_posix())
    assert offenders == [], f"{offenders} write passwordless root"

    tasks = yaml.safe_load((ANSIBLE / "roles/automation/tasks/main.yml").read_text())
    grants = [
        task["ansible.builtin.copy"]
        for task in tasks
        if isinstance(task, dict) and "ansible.builtin.copy" in task
        and "NOPASSWD: ALL" in str(task["ansible.builtin.copy"].get("content", ""))
    ]
    assert len(grants) == 1, "exactly one file may carry the grant"
    grant = grants[0]
    assert grant["dest"] == "/etc/sudoers.d/00-homelab-automation"
    assert grant["mode"] == "0440"
    assert grant["validate"] == "visudo -cf %s"
    assert "{{ automation_user }} ALL=(ALL) NOPASSWD: ALL" in grant["content"]
    assert "ALL=(" in grant["content"] and "%" not in grant["content"]


def test_the_inventory_connects_as_the_automation_account():
    defaults = load("inventory/group_vars/all.yml")
    inv = load("inventory/hosts.yml")["all"]["children"]
    users = {
        spec["ansible_user"] for group in inv.values() for spec in group["hosts"].values()
    }
    assert users == {defaults["automation_user"]}


def test_the_human_grant_is_removed_only_by_a_run_that_no_longer_uses_it():
    """A run logged in as the human removes the grant it is still using, and the
    next task dies on `Missing sudo password`. Gating the removal on the account
    proves the automation path works before the human one goes away."""
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    removal = [
        task
        for task in tasks
        if isinstance(task, dict)
        and task.get("ansible.builtin.lineinfile", {}).get("path") == "/etc/sudoers"
    ]
    assert len(removal) == 1
    condition = removal[0].get("when")
    assert condition == "ansible_user == automation_user", condition


def test_the_automation_role_can_be_applied_alone_and_runs_before_the_removal():
    """The bootstrap is two runs: the first logs in as the human and may touch
    nothing but the account, `--tags automation`; the second logs in as the
    account and does the rest."""
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert site.index("- automation") < site.index("- accounts")
    tasks = yaml.safe_load((ANSIBLE / "roles/automation/tasks/main.yml").read_text())
    untagged = [task.get("name") for task in tasks if "automation" not in (task.get("tags") or [])]
    assert untagged == [], f"{untagged} would not run under --tags automation"


def test_the_page_documents_the_two_step_bootstrap():
    """The bootstrap moved to the docs site with the layer's own page; a file
    outside `docs/` is invisible to the documentation checks."""
    text = (REPO / "docs/how-it-works/ansible.md").read_text()
    assert "--tags automation" in text
    assert "ansible_user" in text


def test_accounts_removes_the_admins_grant_and_keeps_sudo():
    text = (ANSIBLE / "roles/accounts/tasks/main.yml").read_text()
    assert "path: /etc/sudoers" in text
    assert "line: '%admins ALL=(ALL) NOPASSWD: ALL'" in text
    assert "state: absent" in text
    assert "line: '%sudo" not in text, "the stock %sudo line must not be rewritten"


def test_accounts_removes_the_cloud_init_grant_for_an_account_that_does_not_exist():
    """rbp2's image wrote `/etc/sudoers.d/90-cloud-init-users`, a NOPASSWD grant for
    an `ubuntu` account that no host has had since the rename. It is inert today and
    passwordless root the moment anything creates that name, and it names another
    identity than `%admins`, so the role's own grant removal leaves it alone."""
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    removals = [
        task
        for task in tasks
        if isinstance(task, dict)
        and task.get("ansible.builtin.file", {}).get("path")
        == "/etc/sudoers.d/90-cloud-init-users"
    ]
    assert len(removals) == 1, removals
    assert removals[0]["ansible.builtin.file"]["state"] == "absent"
    assert removals[0].get("when") is None, "nothing about the grant depends on the caller"


def test_accounts_removes_the_orphan_home_only_when_no_account_owns_it():
    """`/home/ubuntu` on rbp2 is uid 1000's, and no account holds that id any more.
    The directory is removed, but only on the answer "no such account": a home that
    belongs to a live account is not this role's to delete."""
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    read = next(t for t in tasks if t.get("register") == "accounts_ubuntu_account")
    assert read["ansible.builtin.command"]["cmd"] == "getent passwd ubuntu"
    assert read["changed_when"] is False
    assert read["failed_when"] is False, "an absent account is the answer, not a failure"
    assert read["check_mode"] is False, "the removal's `when` reads it; --check must still run it"
    home = next(
        t
        for t in tasks
        if isinstance(t, dict)
        and t.get("ansible.builtin.file", {}).get("path") == "/home/ubuntu"
    )
    assert home["ansible.builtin.file"]["state"] == "absent"
    assert "accounts_ubuntu_account.rc == 2" in home["when"], home["when"]
    names = [t.get("name") for t in tasks if isinstance(t, dict)]
    assert names.index(read["name"]) < names.index(home["name"]), "read before remove"


def test_accounts_closes_password_auth_for_every_host():
    defaults = yaml.safe_load((ANSIBLE / "inventory/group_vars/all.yml").read_text())
    assert defaults["sshd_password_auth"] is False
    text = (ANSIBLE / "roles/accounts/tasks/main.yml").read_text()
    assert "PasswordAuthentication" in text
    assert "X11Forwarding" in text


def test_the_sshd_edits_match_active_directives_only():
    """`lineinfile` rewrites the last match, so `^#?\\s*X11Forwarding` edits the
    commented example at the bottom of Ubuntu's file and leaves the active
    `X11Forwarding yes` above it — which still wins, sshd taking the first value."""
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    patterns = {
        task["ansible.builtin.lineinfile"]["regexp"]
        for task in tasks
        if isinstance(task, dict) and "ansible.builtin.lineinfile" in task
        and task["ansible.builtin.lineinfile"]["path"] == "/etc/ssh/sshd_config"
    }
    assert patterns == {"^PasswordAuthentication\\s", "^X11Forwarding\\s"}, patterns


def test_accounts_sets_its_own_sshd_config_and_the_first_word_wins():
    """A drop-in numbered 50 can set PasswordAuthentication yes and win over the
    main file, because sshd takes the first value it reads. Ours has to sort
    ahead of it, and the role has to say so."""
    text = (ANSIBLE / "roles/accounts/tasks/main.yml").read_text()
    assert "sshd_config.d/00-homelab.conf" in text
    assert "first value" in text


def test_a_read_whose_output_another_task_decides_on_runs_in_check_mode():
    """`ansible.builtin.command` is skipped under `--check`, so its register comes back
    with an empty `stdout` and no error. Every task here that another task's `when`,
    `name` or `failed_when` consumes is therefore read-only by nature and must carry
    `check_mode: false`: without it `make check` — the drift report the README sells —
    silently describes a different host than `make apply` would act on.

    The failure this caught, on 2026-11-24 after the kernel fix had been accepted:
    `uname -r` was skipped, `running` rendered empty, and `make check --diff` offered to
    purge the *running* kernel on all four nodes."""
    wanted = {
        ("system", "system_running_kernel"),
        ("packages", "packages_hits"),
        ("nfs", "nfs_exported"),
        ("snapraid", "snapraid_status"),
    }
    seen = set()
    for role, path in [(p.parent.parent.name, p) for p in sorted(ANSIBLE.glob("roles/*/tasks/*.yml"))]:
        for task in yaml.safe_load(path.read_text()) or []:
            if not isinstance(task, dict):
                continue
            register = task.get("register")
            if (role, register) in wanted:
                seen.add((role, register))
                assert task.get("check_mode") is False, (
                    f"{role}: {task.get('name')!r} feeds a decision but is skipped under --check"
                )
    assert seen == wanted, f"task or register renamed: {wanted - seen}"


def test_the_kernel_list_refuses_to_run_without_a_running_kernel():
    """The guard behind the test above: a list computed with an empty `running` names
    the running kernel for removal, so the lister stops instead of guessing."""
    tasks = yaml.safe_load((ANSIBLE / "roles/system/tasks/main.yml").read_text())
    lister = next(t for t in tasks if t.get("register") == "system_kernel_remove")
    script = lister["ansible.builtin.shell"]
    assert '[ -z "$running" ]' in script, "an unread version must stop the task, not shorten it"
    assert "exit 1" in script


def test_system_removes_the_kernels_autoremove_cannot_be_trusted_with():
    """The static `01autoremove` pattern `^linux-image-[a-z0-9]*-[a-z0-9]*$` stops at
    the first dot of `linux-image-5.15.0-204-generic`, and the dynamic
    `01autoremove-kernels` is absent on these hosts, so only `linux-image-generic`'s
    dependency holds the newest image. Marking the rest auto and running `autoremove`
    left kernels behind anyway: on 2026-11-24 `nas` still held four and `rbp2`
    eighteen. The removal therefore names the versions, computed on the host, with
    the running one and the newest kept excluded."""
    text = (ANSIBLE / "roles/system/tasks/main.yml").read_text()
    tasks = yaml.safe_load(text)
    lister = next(t for t in tasks if t.get("register") == "system_kernel_remove")
    remover = next(
        t
        for t in tasks
        if "ansible.builtin.apt" in t
        and t["ansible.builtin.apt"].get("state") == "absent"
        and "system_kernel_remove" in str(t["ansible.builtin.apt"].get("name"))
    )
    script = lister["ansible.builtin.shell"]
    assert "{{ kernel_keep | int }}" in script
    assert "{{ system_running_kernel.stdout }}" in script, "the running kernel must never be listed"
    assert "tail -n" in script, "the newest kept kernel is chosen, not written down"
    assert "system_kernel_package_families" in script, "one list, shared with the mark below"
    assert "kept_bases" in script, (
        "a headers package carries the version without the flavour; it must follow its image"
    )
    assert "s/^({{ system_kernel_package_families_regex }})-//" in script, (
        "the alternation holds full family names, so the sed must not add a second `linux-`"
    )
    assert remover["ansible.builtin.apt"]["purge"] is True
    assert lister["changed_when"] is False and lister["check_mode"] is False
    assert "01autoremove" in text, "the next reader has to know why autoremove is not enough"
    assert "linux-image-{{" not in text, "a version is never written into the role"


def test_the_kernel_families_are_declared_once():
    """The trim and the manual mark have to agree on what makes up a kernel. A family
    in one list and not the other leaves that package autoremovable again — the bug
    card #1523 fixed — so there is one list, in the role's defaults. The sed that
    strips the prefix is rendered from that same list, and is applied here so a
    doubled `linux-` prefix cannot pass as a string match."""
    defaults = yaml.safe_load((ANSIBLE / "roles/system/defaults/main.yml").read_text())
    families = defaults["system_kernel_package_families"]
    assert families == [
        "linux-image",
        "linux-modules-extra",
        "linux-modules",
        "linux-headers",
        "linux-buildinfo",
    ]
    text = (ANSIBLE / "roles/system/tasks/main.yml").read_text()
    tasks = yaml.safe_load(text)
    for register in ("system_kernel_remove", "system_kernel_mark"):
        task = next(t for t in tasks if t.get("register") == register)
        assert "{% for family in system_kernel_package_families %}" in task["ansible.builtin.shell"]
    regex = "|".join(families)
    for package, version in (
        ("linux-image-6.8.0-149-generic", "6.8.0-149-generic"),
        ("linux-modules-extra-6.8.0-149-generic", "6.8.0-149-generic"),
        ("linux-headers-6.8.0-149", "6.8.0-149"),
    ):
        assert re.sub(rf"^({regex})-", "", package) == version
    for family in families[1:]:
        assert f"'{family}-[0-9]*'" not in text, "the glob comes from the shared list"


def test_system_marks_the_kernels_it_keeps_manual_before_the_autoremove():
    """The newest image is held by `linux-image-generic`'s dependency; once the host
    has booted into it, that is the running kernel and nothing holds the rollback.
    So the rollback kernel is auto and referenced by nothing: `nas` and `nuc0` each
    lost it to the role's own `autoremove` on 2026-12-10, down to a single image and
    one GRUB entry. Everything that survived the trim is what the role keeps, so it
    is marked manual before the autoremove, and a later trim still purges it by name."""
    text = (ANSIBLE / "roles/system/tasks/main.yml").read_text()
    tasks = yaml.safe_load(text)
    names = [t.get("name") for t in tasks if isinstance(t, dict)]
    trim = names.index("Drop the kernels that are neither running nor the newest kept")
    mark = names.index(
        "Mark the kernels that survived the trim manual, so the autoremove cannot collect them"
    )
    autoremove = names.index("Remove what nothing references any more, configuration files included")
    assert trim < mark < autoremove, "the mark has to come after the trim and before autoremove"
    task = tasks[mark]
    script = task["ansible.builtin.shell"]
    assert "apt-mark manual" in script, "a manual mark is what autoremove leaves alone"
    assert "apt-mark showmanual" in script, "an already-manual package is not rewritten every run"
    assert "dpkg-query" in script, "the versions are read from the host, never written down"
    assert "db:Status-Abbrev" in script, "a package known but not installed (`un`) has no mark to set"
    assert "/^ii/" in script
    assert "system_kernel_package_families" in script, "the mark covers what the trim covers"
    assert task["register"] in task["changed_when"], "a run that changes nothing reports nothing"


def test_system_pins_the_running_kernel_before_any_removal():
    text = (ANSIBLE / "roles/system/tasks/main.yml").read_text()
    tasks = [
        "- name: Read the kernel this host booted",
        "- name: List the kernel packages that are neither running nor the newest kept",
        "- name: Drop the kernels that are neither running nor the newest kept",
    ]
    order = [text.index(task) for task in tasks]
    assert order == sorted(order), "nothing may be removed before the running kernel is known"


def test_system_keeps_two_kernels_and_sets_the_zone_from_one_variable():
    defaults = yaml.safe_load((ANSIBLE / "inventory/group_vars/all.yml").read_text())
    assert defaults["kernel_keep"] == 2
    assert defaults["timezone"] == "Europe/Paris"
    tasks = (ANSIBLE / "roles/system/tasks/main.yml").read_text()
    assert "{{ timezone }}" in tasks, "the zone comes from group_vars, not a literal in the role"
    assert "hwclock" not in tasks, "a Raspberry Pi has no RTC; the module would fail on the edge hosts"


def test_the_cache_measure_counts_bytes_and_not_directory_blocks():
    """`du -sm` rounds up: an emptied `/var/cache/apt/archives` still measures
    1 MB because of the directory's own blocks, so `apt clean` reported `changed`
    on every run of a host that was already correct (seen on `streaming`,
    2026-11-24). Byte sizes of the files are zero when the cache is empty."""
    tasks = yaml.safe_load((ANSIBLE / "roles/packages/tasks/main.yml").read_text())
    measure, clean = tasks[0], tasks[1]
    argv = measure["ansible.builtin.command"]["argv"]
    assert "du" not in argv, "block sizes make an empty cache look like 1 MB"
    assert "-type" in argv and "-printf" in argv and "%s" in argv[-1]
    assert measure["changed_when"] is False
    assert measure["check_mode"] is False
    assert "packages_cache_before" in clean["changed_when"]


def test_packages_absent_is_per_host_and_never_touches_the_driver():
    nas = yaml.safe_load((ANSIBLE / "inventory/host_vars/nas.yml").read_text())
    streaming = yaml.safe_load((ANSIBLE / "inventory/host_vars/streaming.yml").read_text())
    rbp2 = yaml.safe_load((ANSIBLE / "inventory/host_vars/rbp2.yml").read_text())
    assert "intel-i915-dkms" in nas["packages_absent"]
    assert any(p.startswith("cuda-") and "12-4" in p for p in streaming["packages_absent"])
    assert all("nvidia" not in p for p in streaming["packages_absent"])
    assert all("linux-image" not in p for p in rbp2["packages_absent"])


def test_packages_resolves_patterns_before_removing():
    text = (ANSIBLE / "roles/packages/tasks/main.yml").read_text()
    assert "dpkg-query" in text, "apt would take a glob literally"
    assert "autoremove: false" in text, "the system role owns autoremove"


def test_packages_runs_before_the_role_that_autoremoves():
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert site.index("- packages") < site.index("- system"), (
        "the orphans the removals create are collected in the same run, after the "
        "running kernel is pinned"
    )


def test_firewall_covers_every_port_k3s_needs():
    rules = yaml.safe_load((ANSIBLE / "roles/firewall/vars/main.yml").read_text())
    cluster = {(r["port"], r["proto"]) for r in rules["firewall_rules_cluster"]}
    for needed in [(6443, "tcp"), (10250, "tcp"), (2379, "tcp"), (2380, "tcp"), (8472, "udp")]:
        assert needed in cluster, f"k3s needs {needed}"


def test_firewall_leaves_the_container_ports_alone():
    rules = yaml.safe_load((ANSIBLE / "roles/firewall/vars/main.yml").read_text())
    edge = {(r.get("port"), r["proto"]) for r in rules["firewall_rules_edge"]}
    assert (22, "tcp") in edge and (53, "udp") in edge
    assert (5000, "tcp") not in edge, "5000 is DNAT, not INPUT: a rule for it filters nothing"
    assert (51821, "udp") not in edge, "the tunnel is a published container port, so ufw never sees it"


def test_firewall_says_what_it_does_not_cover():
    text = (ANSIBLE / "roles/firewall/tasks/main.yml").read_text()
    assert "DOCKER-USER" in text, "the reader has to know where the published ports are filtered"


def test_firewall_takes_its_addresses_from_the_inventory():
    text = "".join(
        (ANSIBLE / f"roles/firewall/tasks/{name}.yml").read_text()
        for name in ("main", "resolve")
    )
    assert "hostvars" in text and "ansible_host" in text


def export_lines():
    """The lines the template emits, without its comments or its Jinja setup."""
    tpl = (ANSIBLE / "roles/nfs/templates/exports.j2").read_text()
    return [
        line
        for line in tpl.splitlines()
        if line.strip() and not line.strip().startswith(("#", "{%"))
    ]


def test_exports_drop_mnt_and_squash_root():
    tpl = (ANSIBLE / "roles/nfs/templates/exports.j2").read_text()
    assert "/mnt/storage/nfs/plexmedia" in tpl
    assert "no_root_squash" not in tpl
    assert "insecure" not in tpl
    assert "root_squash" in tpl
    lines = export_lines()
    assert len(lines) == 8, f"expected the eight the cluster mounts, got {len(lines)}"
    assert not any(line.split()[0] == "/mnt" for line in lines), "/mnt must not be exported"


def test_the_certificate_store_belongs_to_the_identity_that_serves_tls():
    """Traefik runs as 65532 and keeps acme.json at 0600. The restic job arrives
    as root over the export, so the chown and the export must both name 65532;
    1100 would lock the backup out, and widening the mode would stop the router."""
    text = (ANSIBLE / "roles/nfs/tasks/main.yml").read_text()
    assert "/mnt/storage/traefik" in text
    assert "65532" in text
    tpl = (ANSIBLE / "roles/nfs/templates/exports.j2").read_text()
    assert "anonuid=65532" in tpl, "fsid 8 must map the squashed root to acme.json's owner"


def test_the_nfs_role_runs_only_where_the_export_is():
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert "group_names" in site and "storage" in site


def test_every_notify_names_a_handler_that_exists():
    for role in (ANSIBLE / "roles").iterdir():
        if not role.is_dir():
            continue
        handler_file = role / "handlers/main.yml"
        handlers = yaml.safe_load(handler_file.read_text()) or [] if handler_file.exists() else []
        names = {h["name"] for h in handlers if isinstance(h, dict) and h.get("name")}
        for path in (role / "tasks").glob("*.yml"):
            for task in yaml.safe_load(path.read_text()) or []:
                if not isinstance(task, dict) or "notify" not in task:
                    continue
                notified = task["notify"]
                notified = [notified] if isinstance(notified, str) else notified
                missing = sorted(set(notified) - names)
                assert not missing, f"{path}: notify names {missing}, which {role.name} does not define"


def test_every_export_line_attaches_the_options_to_each_address():
    for line in export_lines():
        assert "regex_replace" in line, (
            "exports(5) gives an option list to the host it follows: a bare "
            "address takes the defaults instead of this file's options"
        )


def test_snapraid_runner_does_not_need_python2():
    text = (ANSIBLE / "roles/snapraid/tasks/main.yml").read_text()
    assert "python2" not in text
    assert "/etc/cron.d/snapraid" in text
    script = (ANSIBLE / "roles/snapraid/files/snapraid-sync.sh").read_text()
    assert "snapraid sync" in script
    assert "snapraid status" in script


def test_snapraid_replaces_the_hand_written_cron_line():
    """The line in root's crontab was written by hand, so `cron: name=...` cannot
    match it: the module only removes entries it marked with its own comment."""
    text = (ANSIBLE / "roles/snapraid/tasks/main.yml").read_text()
    assert "crontab -u root" in text
    assert "snapraid-runner" in text


def test_snapraid_runs_outside_the_backup_window():
    text = (ANSIBLE / "roles/snapraid/tasks/main.yml").read_text()
    assert "17 3 * * *" in text, "03:17 is after the 02:00 window and before the 05:00 backup"


def test_snapraid_skips_a_night_that_overlaps_a_running_sync():
    """A 51 TB array's sync outlives its night, and SnapRAID refuses a second
    instance on its own lock: without a guard the next 03:17 is a failed run."""
    script = (ANSIBLE / "roles/snapraid/files/snapraid-sync.sh").read_text()
    lock = script.index("flock -n 9")
    assert lock < script.index("/usr/bin/snapraid sync"), "the lock is taken before the sync starts"
    assert "exit 0" in script[lock:script.index("rc=0")], (
        "a skipped run is the expected outcome, not a cron failure"
    )


def test_snapraid_writes_the_parity_marker_after_a_successful_sync():
    """The alert reads a timestamp the runner writes. An age written once a night
    would be frozen by the dead runner it exists to expose."""
    script = (ANSIBLE / "roles/snapraid/files/snapraid-sync.sh").read_text()
    assert "write_marker ||" in script, "the call must tolerate a failed write and log it"
    assert script.index("write_marker ||") > script.index("/usr/bin/snapraid sync"), (
        "the marker must be written after the sync it reports"
    )
    assert "homelab_snapraid_last_sync_timestamp_seconds" in script
    assert 'chmod 0644 "$tmp"' in script, (
        "the exporter reads the file as uid 65534; root's umask must not decide whether it can"
    )
    assert 'mv "$tmp" "$marker"' in script, "the swap is a rename, never a copy"
    assert '>"$marker"' not in script, "an in-place write lets a scrape read half a file"
    assert '$marker.$$' in script, "the temporary name must not end in .prom"
    tasks = (ANSIBLE / "roles/snapraid/tasks/main.yml").read_text()
    assert "/var/lib/node-exporter/textfile" in tasks, "the role owns the directory"


def test_snapraid_role_does_not_claim_the_journal_reaches_loki():
    """Fluent Bit tails /var/log/containers/*.log only: no host line reaches Loki.
    Asserted as the sentence that says so, not only as the absence of the false
    one: a comment that dropped the claim altogether would pass an absence check."""
    tasks = (ANSIBLE / "roles/snapraid/tasks/main.yml").read_text()
    script = (ANSIBLE / "roles/snapraid/files/snapraid-sync.sh").read_text()
    assert "nothing from this host reaches Loki" in tasks
    assert "not shipped to Loki" in script
    for text in (tasks, script):
        assert "already reaches Loki" not in text


def test_the_page_no_longer_claims_the_layer_does_not_work():
    text = (REPO / "docs/how-it-works/ansible.md").read_text()
    assert "does not currently work" not in text
    assert "make check" in text


def test_the_readme_signposts_the_layer_page():
    text = (ANSIBLE / "README.MD").read_text()
    assert "docs/how-it-works/ansible.md" in text


def test_the_page_names_every_role():
    """The page's table is the hand-written catalogue of `roles/`: a role added
    without a row is the drift that made this card's own count stale."""
    text = (REPO / "docs/how-it-works/ansible.md").read_text()
    roles = sorted(p.name for p in (ANSIBLE / "roles").iterdir() if p.is_dir())
    missing = [role for role in roles if f"| `{role}` |" not in text]
    assert missing == [], f"no row for {missing}"


def test_the_edge_firewall_keeps_the_host_exporters_reachable():
    """9100, 9323 and 9902 are `network_mode: host`, so unlike a published
    container port they reach INPUT. Prometheus scrapes all three on both Pis;
    default deny without a rule takes them off the monitoring silently."""
    rules = yaml.safe_load((ANSIBLE / "roles/firewall/vars/main.yml").read_text())
    edge = {(r.get("port"), r["proto"]): r["source"] for r in rules["firewall_rules_edge"]}
    assert edge[(9100, "tcp")] == "nodes"
    assert edge[(9323, "tcp")] == "nodes"
    assert edge[(9902, "tcp")] == "nodes"


def test_no_firewall_comment_carries_a_quote_ufw_would_read():
    """ufw parses the whole rule as one command line, so a quote inside the
    comment closes the one around it and the rule is refused as "Invalid
    syntax". `hosts-pi.sh` then exits on that failure before applying anything:
    a comment containing "the tunnel's source" cost a run on `rbp1` on
    2026-11-27, with both DNS rules still missing afterwards."""
    rules = yaml.safe_load((ANSIBLE / "roles/firewall/vars/main.yml").read_text())
    for key, entries in rules.items():
        if not key.startswith("firewall_rules"):
            continue
        for rule in entries:
            assert "'" not in rule["comment"], f"{key}: a quote in {rule['comment']!r}"
            assert '"' not in rule["comment"], f"{key}: a quote in {rule['comment']!r}"


def test_every_firewall_rule_names_a_source_set_that_resolves():
    rules = yaml.safe_load((ANSIBLE / "roles/firewall/vars/main.yml").read_text())
    defined = set()
    resolve = (ANSIBLE / "roles/firewall/tasks/resolve.yml").read_text()
    for name in ("lan", "nodes", "servers", "vpn", "panel", "peer", "world"):
        assert f"'{name}':" in resolve, f"resolve.yml defines no source set {name!r}"
        defined.add(name)
    for key in ("firewall_rules_cluster", "firewall_rules_edge", "firewall_rules_nas", "firewall_rules_external"):
        for rule in rules[key]:
            assert rule["source"] in defined, f"{key}: unknown source {rule['source']!r}"


def test_the_external_firewall_opens_ssh_and_ci_web_only_and_never_forwards():
    """The OVHcloud VPS is outside the LAN and is not a gateway: SSH and the two
    CI web ports reach it from anywhere, nothing else does. The tunnel port
    arrives with card #2273, and the ROUTED policy is deny there instead of the
    cluster's allow."""
    rules = yaml.safe_load((ANSIBLE / "roles/firewall/vars/main.yml").read_text())
    assert [(r["port"], r["proto"], r["source"], r.get("rule", "allow"))
            for r in rules["firewall_rules_external"]] == [
        (22, "tcp", "world", "limit"),
        (80, "tcp", "world", "allow"),
        (443, "tcp", "world", "allow"),
    ]
    assert not any(r["proto"] == "udp" for r in rules["firewall_rules_external"]), (
        "51820/udp belongs to the tunnel card #2273, not here"
    )
    resolve = (ANSIBLE / "roles/firewall/tasks/resolve.yml").read_text()
    assert "firewall_rules_external if 'external' in group_names else []" in resolve
    assert "'rule': rule.rule | default('allow')" in resolve, (
        "resolve.yml drops the rule action, so limit becomes allow"
    )
    main = (ANSIBLE / "roles/firewall/tasks/main.yml").read_text()
    assert "default: deny\n    direction: routed" in main
    assert "'external' not in group_names" in main


def test_docker_publishes_on_loopback_and_guards_the_forward_chain():
    """Published container ports are DNATed in FORWARD, where ufw's INPUT never
    looks. The daemon config makes loopback the default publish address, and the
    DOCKER-USER guard drops any traffic that arrives from outside while letting
    containers reach the internet. A container must not reach the LAN or the
    future tunnel range."""
    defaults = load("roles/docker/defaults/main.yml")
    assert defaults["docker_publish_ip"] == "127.0.0.1"
    daemon = (ANSIBLE / "roles/docker/templates/daemon.json.j2").read_text()
    assert '"ip": "{{ docker_publish_ip }}"' in daemon
    assert '"iptables": true' in daemon
    assert '"ip6tables": false' in daemon and '"ipv6": false' in daemon, (
        "the house has no IPv6 prefix; any v6 container would bypass the v4 "
        "LAN and tunnel drops, so the bridge stays IPv4-only"
    )

    all_vars = load("inventory/group_vars/all.yml")
    tunnel = all_vars["wireguard_tunnel_cidr"]
    assert tunnel == "10.200.0.0/24", (
        "the guard blocks this reserved range now; card #2273 must change the "
        "guard's variable if it picks another"
    )

    guard = (ANSIBLE / "roles/docker/templates/docker-firewall-guard.sh.j2").read_text()
    assert "DOCKER-USER" in guard
    assert 'LAN_CIDR="{{ lan_cidr }}"' in guard
    assert 'TUNNEL_CIDR="{{ wireguard_tunnel_cidr }}"' in guard
    assert '"-d" "$LAN_CIDR" -j DROP' in guard or '-d "$LAN_CIDR" -j DROP' in guard
    assert '-d "$TUNNEL_CIDR" -j DROP' in guard
    assert "-i docker0 -j RETURN" in guard
    assert "-i br-+ -j RETURN" in guard
    assert "-p udp --dport 53 -j RETURN" in guard and "-p tcp --dport 53 -j RETURN" in guard
    assert "apply_family" not in guard
    v4, v6 = guard.split("ip6tables -w -N DOCKER-USER", 1)
    ordered = ["-d \"$LAN_CIDR\" -j DROP", "-i docker0 -j RETURN", "-j DROP"]
    positions = [v4.rindex(needle) for needle in ordered]
    assert positions == sorted(positions), (
        "the LAN and tunnel drops must run before the bridge returns and the final drop"
    )
    assert "-i docker0 -j RETURN" not in v6, "IPv6 is off; v6 must not follow the v4 bridge return"
    assert v6.rstrip().endswith('-j DROP'), "the v6 half must drop every new forwarded packet"
    unit = (ANSIBLE / "roles/docker/templates/docker-firewall-guard.service.j2").read_text()
    assert "After=docker.service" in unit and "Requires=docker.service" in unit
    assert "PartOf=docker.service" in unit, "a Docker restart must restart the guard unit"
    docker_pre = (
        ANSIBLE / "roles/docker/templates/docker-service-guard.conf.j2"
    ).read_text()
    assert "ExecStartPre=-{{ docker_guard_script }}" in docker_pre, (
        "the guard must be seeded before dockerd starts containers"
    )
    ufw_dropin = (
        ANSIBLE / "roles/docker/templates/ufw-service-guard.conf.j2"
    ).read_text()
    assert "ExecStartPost=-{{ docker_guard_script }}" in ufw_dropin
    assert "ExecStopPost=-{{ docker_guard_script }}" in ufw_dropin
    tasks = (ANSIBLE / "roles/docker/tasks/main.yml").read_text()
    assert "docker-service-guard.conf.j2" in tasks and "ufw-service-guard.conf.j2" in tasks
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    docker_role = site.index("- role: docker")
    assert "when: \"'external' in group_names or inventory_hostname == 'nas'\"" in site[
        docker_role:docker_role + 100
    ]


def test_caddy_terminates_tls_for_the_ci_host_only():
    defaults = load("roles/caddy/defaults/main.yml")
    assert defaults["caddy_site"] == "ci.ashudev.com"
    assert defaults["caddy_upstream"] == "127.0.0.1:8000"
    assert defaults["caddy_grpc_upstream"] == "127.0.0.1:9000"
    tpl = (ANSIBLE / "roles/caddy/templates/Caddyfile.j2").read_text()
    assert "{{ caddy_site }} {" in tpl
    assert "reverse_proxy {{ caddy_upstream }}" in tpl
    assert "header Content-Type application/grpc*" in tpl
    assert "reverse_proxy h2c://{{ caddy_grpc_upstream }}" in tpl
    assert "admin off" in tpl
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    caddy_role = site.index("- role: caddy")
    assert "when: \"'external' in group_names\"" in site[caddy_role:caddy_role + 80]
    guard = (ANSIBLE / "roles/docker/templates/daemon.json.j2").read_text()
    assert "127.0.0.1" not in guard, "the publish address comes from docker_publish_ip"


def test_the_woodpecker_pipeline_runs_the_local_gate_without_github_actions():
    pipeline_path = REPO / ".woodpecker.yml"
    assert pipeline_path.is_file()
    pipeline = yaml.safe_load(pipeline_path.read_text())
    assert isinstance(pipeline, dict) and pipeline.get("steps")
    steps = pipeline["steps"]
    assert list(steps) == ["prepare", "tests", "lint", "charts", "validate", "security"]

    def commands_of(name: str) -> list[str]:
        raw = steps[name].get("commands", steps[name].get("command", ""))
        return raw if isinstance(raw, list) else [raw]

    commands = [command for name in steps for command in commands_of(name)]
    for name in ("tests", "lint", "charts"):
        assert steps[name].get("depends_on") == ["prepare"], name
    for name in ("validate", "security"):
        assert steps[name].get("depends_on") == ["prepare"], name
    assert "depends_on" not in steps["prepare"], "prepare is the DAG root"
    for name, step in steps.items():
        assert re.fullmatch(
            r"ghcr\.io/astral-sh/uv:python3\.12-bookworm@sha256:[a-f0-9]{64}",
            step["image"],
        ), f"{name} must pin the toolchain image by digest"
    prepare = commands_of("prepare")
    assert any("helm-v4.3.1-linux-amd64.tar.gz" in command for command in prepare)
    assert any("sha256sum -c -" in command for command in prepare), (
        "the helm tarball is verified against its published checksum"
    )
    for path in (".ci/bin", ".ci/venv", ".ci/collections", ".ci/cache"):
        assert any(path in command for command in prepare), path
    assert any("chmod -R a+rX,go-w . .ci" in command for command in prepare)
    assert any("chown -R 65534:65534 .ci/cache" in command for command in prepare), (
        "the chart render cache must be writable by the unprivileged gate user"
    )
    for name in ("tests", "lint", "charts", "validate", "security"):
        step_commands = commands_of(name)
        assert any("hack/check-all.sh" in command for command in step_commands), name
        assert any(
            "setpriv" in command and "check-all.sh" in command
            for command in step_commands
        ), (
            f"{name} must run unprivileged: the switch installer tests refuse --destdir as root"
        )
        assert any("CHECK_ALL_JOBS=2" in command for command in step_commands), name
    assert any("--only pytest" in command for command in commands_of("tests"))
    lint = " ".join(commands_of("lint"))
    for lens in ("shellcheck", "yamllint", "ansible-lint", "ruff"):
        assert f"--only {lens}" in lint, lens
    assert any("--only charts" in command for command in commands_of("charts"))
    validate = " ".join(commands_of("validate"))
    for step in (
        "pod-labels",
        "chart-contract",
        "traefik-refs",
        "docs",
        "app-version",
        "config-keys",
    ):
        assert f"--only {step}" in validate, step
    security = " ".join(commands_of("security"))
    for step in (
        "exposure",
        "private-keys",
        "api-removals",
        "host-addresses",
        "trivy-config",
        "trivy-fs",
        "semgrep",
    ):
        assert f"--only {step}" in security, step
    assert "CHECK_API_REMOVALS_MANIFESTS_ONLY=1" in security, (
        "CI has no kubeconfig, so api-removals must scan the manifests alone"
    )
    assert any(
        'PYTEST_ADDOPTS="-p no:cacheprovider -n 4"' in command
        for command in commands_of("tests")
    ), "pytest uses one worker per CPU the nas step is capped at"
    assert "variables" not in pipeline, (
        "Woodpecker top-level variables are YAML anchors, not environment variables"
    )
    assert not any("${" in command for command in commands), (
        "commands must not rely on compile-time environment substitution"
    )
    gate = (REPO / "hack/check-all.sh").read_text()
    declared = gate.split("STEPS=(", 1)[1].split(")", 1)[0].split()
    for step in ("trivy-config", "trivy-fs", "semgrep"):
        assert step in declared, f"{step} must also run in the local gate"
    workflows = sorted((REPO / ".github/workflows").glob("*.yml"))
    assert not workflows, (
        "CI runs in Woodpecker only: no GitHub Actions workflow belongs in this repository"
    )


def test_the_ci_host_is_documented_and_its_secrets_are_inventoried():
    page = (REPO / "docs/how-it-works/ansible.md").read_text()
    assert "ci.ashudev.com" in page
    secrets = (REPO / "docs/secrets.md").read_text()
    for name in (
        "WOODPECKER_GITHUB_CLIENT",
        "WOODPECKER_GITHUB_SECRET",
        "WOODPECKER_AGENT_SECRET",
        "WOODPECKER_GRPC_SECRET",
        "webhook",
    ):
        assert name in secrets, f"docs/secrets.md does not inventory {name}"
    assert "WOODPECKER_WEBHOOK_SECRET` |" not in secrets
    runbook = REPO / "docs/runbooks/woodpecker-ci.md"
    assert runbook.is_file()
    body = runbook.read_text()
    assert "https://ci.ashudev.com/authorize" in body
    assert "WOODPECKER_GITHUB_CLIENT" in body and "WOODPECKER_GITHUB_SECRET" in body
    assert "WOODPECKER_WEBHOOK_SECRET" not in body.replace(
        "no `WOODPECKER_WEBHOOK_SECRET`", ""
    )
    assert "Disable agent" in body and "no_schedule" in body


def test_the_woodpecker_role_pins_the_server_and_agent_and_keeps_the_server_on_loopback():
    defaults = load("roles/woodpecker/defaults/main.yml")
    for key in ("woodpecker_server_image", "woodpecker_agent_image"):
        assert re.search(r":v\d+\.\d+\.\d+@sha256:[a-f0-9]{64}$", defaults[key]), key
    assert defaults["woodpecker_host"] == "https://ci.ashudev.com"
    assert defaults["woodpecker_default_approval_mode"] == "forks"
    compose = (ANSIBLE / "roles/woodpecker/templates/compose.yaml.j2").read_text()
    assert '"127.0.0.1:8000:8000"' in compose
    assert '"127.0.0.1:9000:9000"' in compose
    assert '"0.0.0.0:' not in compose
    assert "ports:" in compose and compose.count("ports:") == 1
    assert "restart: unless-stopped" in compose
    assert 'WOODPECKER_OPEN: "false"' in compose
    assert 'WOODPECKER_AGENT_LABELS: "ci=*"' in compose
    agent_compose = (
        ANSIBLE / "roles/woodpecker/templates/compose-agent.yaml.j2"
    ).read_text()
    assert "ports:" not in agent_compose
    assert '"0.0.0.0:' not in agent_compose
    assert "WOODPECKER_SERVER: {{ woodpecker_agent_grpc_server }}" in agent_compose
    assert 'WOODPECKER_GRPC_SECURE: "true"' in agent_compose
    assert 'WOODPECKER_GRPC_SKIP_VERIFY: "false"' in agent_compose
    assert 'WOODPECKER_AGENT_LABELS: "ci=homelab"' in agent_compose
    assert 'WOODPECKER_MAX_WORKFLOWS: "4"' in agent_compose
    assert "restart: unless-stopped" in agent_compose
    assert defaults["woodpecker_agent_grpc_server"] == "ci.ashudev.com:443"
    assert int(defaults["woodpecker_homelab_step_memory"]) > int(
        defaults["woodpecker_step_memory"]
    )
    assert int(defaults["woodpecker_homelab_step_cpu_quota"]) > int(
        defaults["woodpecker_step_cpu_quota"]
    )
    pipeline = (REPO / ".woodpecker.yml").read_text()
    assert "labels:" in pipeline and "ci: homelab" in pipeline
    assert "- push" not in pipeline
    events = yaml.safe_load(pipeline)["when"]
    pull_request = [w for w in events if w.get("event") == "pull_request"]
    assert pull_request and pull_request[0]["branch"] == ["develop", "main"]
    server_env = (ANSIBLE / "roles/woodpecker/templates/server.env.j2").read_text()
    for key in (
        "WOODPECKER_GITHUB_CLIENT",
        "WOODPECKER_GITHUB_SECRET",
        "WOODPECKER_AGENT_SECRET",
        "WOODPECKER_GRPC_SECRET",
    ):
        assert f"{key}={{{{ woodpecker_" in server_env
    tasks = (ANSIBLE / "roles/woodpecker/tasks/main.yml").read_text()
    assert "'external' in group_names" in tasks
    assert "inventory_hostname == 'nas'" in tasks
    assert 'mode: "0600"' in tasks and "no_log: true" in tasks
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    role = site.index("- role: woodpecker")
    assert (
        "when: \"'external' in group_names or inventory_hostname == 'nas'\""
        in site[role : role + 120]
    )
    renovate = (REPO / ".github/renovate.json").read_text()
    assert (
        "woodpecker_server_image" in renovate
        and "ansible/roles/woodpecker" in renovate.replace("\\/", "/")
    )
    assert (
        "ghcr\\\\.io/astral-sh/uv" in renovate and ".woodpecker\\\\.ya?ml" in renovate
    ), "Renovate must keep the uv CI image digest fresh"


def ansible_extract(key, container, *morekeys):
    """`ansible.builtin.extract`, which `map('extract', hostvars, 'ansible_host')`
    calls. Jinja does not ship it, so an expression read out of a task file needs
    it registered before it will evaluate outside Ansible."""
    value = container[key]
    for morekey in morekeys:
        value = value[morekey]
    return value


def test_the_peer_source_set_is_the_other_pi():
    """`peer` is what makes the VRRP rule one host's advertisement reaching the
    other and not itself. Compiling the expression instead of restating it is
    the point: a Python re-implementation of the resolution agrees with a broken
    `resolve.yml`, and the rule then either admits nothing or admits both hosts
    as masters of one address."""
    tasks = load("roles/firewall/tasks/resolve.yml")
    resolve = next(t for t in tasks if t.get("name", "").startswith("Resolve every named source set"))
    template = resolve["ansible.builtin.set_fact"]["firewall_entries"]
    peer = re.search(r"\{%-\s*set peer = (?P<expression>.*?)-\%\}", template, re.S)
    assert peer, "resolve.yml no longer spells `peer` as a `set` of its own"
    assert re.search(r"'peer':\s*peer\b", template), (
        "the source set table no longer reads the `peer` set it resolves"
    )

    inventory = load("inventory/hosts.yml")["all"]["children"]
    hostvars = {
        name: {"ansible_host": spec["ansible_host"]}
        for group in inventory.values()
        for name, spec in group["hosts"].items()
    }
    groups = {name: list(group["hosts"]) for name, group in inventory.items()}
    groups["all"] = sorted(hostvars)

    environment = jinja2.Environment()
    environment.filters["extract"] = ansible_extract
    other_pi = environment.compile_expression(peer["expression"])
    for host, expected in (("rbp0", "rbp1"), ("rbp1", "rbp0")):
        assert other_pi(
            groups=groups, hostvars=hostvars, ansible_host=hostvars[host]["ansible_host"]
        ) == [hostvars[expected]["ansible_host"]], (
            f"the peer set of {host} is not the other Pi alone"
        )


def test_the_portless_rule_hands_ufw_a_protocol_and_no_port():
    """`resolve.yml` writes `port: None` for a rule declared without one, and
    Jinja's `default` only replaces *undefined*: `default(omit)` passes None on,
    ufw reads it as a port, and the VRRP rule filters nothing while its label
    prints `None/vrrp`."""
    tasks = yaml.safe_load((ANSIBLE / "roles/firewall/tasks/main.yml").read_text())
    apply = next(
        task for task in tasks
        if isinstance(task, dict) and "loop" in task and "community.general.ufw" in task
    )

    def expression(value):
        """The task files write `"{{ expression }}"`; the expression is what is
        evaluated, the braces are not."""
        text = value.strip()
        assert text.startswith("{{") and text.endswith("}}"), text
        return jinja2.Environment().compile_expression(text[2:-2].strip())

    omit = object()
    port = expression(apply["community.general.ufw"]["port"])
    label = jinja2.Template(apply["loop_control"]["label"])

    vrrp = {
        "port": None,
        "proto": "vrrp",
        "from": "192.168.1.38",
        "comment": "VRRP advertisements from the other edge host",
    }
    assert port(item=vrrp, omit=omit) is omit, "None reached ufw as a port"
    assert label.render(item=vrrp) == "proto/vrrp from 192.168.1.38"

    https = {"port": 443, "proto": "tcp", "from": "10.8.0.0/24", "comment": "x"}
    assert port(item=https, omit=omit) == 443, "a real port must survive"
    assert label.render(item=https) == "443/tcp from 10.8.0.0/24"


def test_every_export_maps_the_squashed_root_to_the_writer():
    """Mapping root to `nobody` turns a container's start-up chown into EACCES on
    files the app itself owns. 1100 is what every writer here runs as, except the
    certificate store, whose writer is Traefik at 65532."""
    for line in export_lines():
        expected = "65532" if line.startswith("/mnt/storage/traefik") else "1100"
        assert f"anonuid={expected}" in line and f"anongid={expected}" in line, line


def test_the_read_back_checks_the_table_not_its_line_count():
    """`exportfs -v` prints one line per export and client, so a count of 7 is
    true only while seven things mount."""
    text = (ANSIBLE / "roles/nfs/tasks/main.yml").read_text()
    assert "stdout_lines | length" not in text
    assert "no_root_squash" in text and "'^/mnt\\s'" in text


def test_snapraid_scrub_is_reachable_when_status_reports_unsynced_blocks():
    """`snapraid status` exits 2 while blocks are unsynced, which on a live array
    is the normal outcome. Under `set -e` that ended the script before the scrub."""
    script = (ANSIBLE / "roles/snapraid/files/snapraid-sync.sh").read_text()
    status = script.index("/usr/bin/snapraid status")
    scrub = script.index("/usr/bin/snapraid scrub")
    assert status < scrub
    assert "|| rc=$?" in script
    assert "2)" in script, "exit 2 must be classified, not treated as a failure"


def test_the_kernel_kept_beside_the_running_one_is_a_different_kernel():
    """If the host booted the newest image, `tail -n keep-1` over all of them
    returns that same image twice and autoremove takes the rollback kernel."""
    text = (ANSIBLE / "roles/system/tasks/main.yml").read_text()
    tail = text.index("tail -n $(( keep - 1 ))")
    assert 'grep -vx "$running"' in text[:tail], (
        "the running kernel has to leave the set before the newest others are chosen"
    )


def test_accounts_checks_the_declared_list_before_it_takes_the_password_away():
    """The guard used to read `authorized_keys` on disk. This role now writes that
    file from `trusted_ssh_keys`, so the file is no longer independent evidence:
    the guard has to read the declared list, and it has to run before the first
    write it is meant to protect."""
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    names = [task.get("name") for task in tasks if isinstance(task, dict)]
    guard = names.index("Refuse to close password logins without a declared key")
    write = names.index("Give the human account the keys declared in group_vars")
    sshd = names.index("State the password-login policy in the main sshd config")
    assert guard < write < sshd, "a guard that runs after the change protects nothing"
    checks = tasks[guard]["ansible.builtin.assert"]["that"]
    assert "trusted_ssh_keys | length > 0" in checks
    assert (
        "trusted_ssh_keys | reject('match', trusted_ssh_key_pattern) | list | length == 0"
        in checks
    ), "a list of the right length and the wrong shape is written all the same"
    assert not any("accounts_authorized_keys" in str(task) for task in tasks)


def test_the_collections_are_pinned_below_what_the_controller_supports():
    """community.general 14 needs ansible-core 2.19; the controller here is 2.18,
    and `make init` installed 14 anyway and then warned on every run."""
    text = (ANSIBLE / "Makefile").read_text()
    assert "community.general:>=13.0.0,<14.0.0" in text
    assert "ansible.posix:>=" in text and "community.docker:>=" in text


def test_the_union_is_owned_by_the_host_layer_with_three_options_changed():
    """The union's line was hand-written in /etc/fstab on `nas`, so a host
    rebuilt from this repository came back without it. The three changes are the
    point of the role: a failed write moves instead of dying, a move has a disk
    to go to, and a mount that cannot be made refuses instead of hiding writes
    in the empty mountpoint."""
    defaults = yaml.safe_load((ANSIBLE / "roles/union/defaults/main.yml").read_text())
    options = defaults["union_options"]
    assert defaults["union_mountpoint"] == "/mnt/storage"
    assert defaults["union_branches"] == "/mnt/hdd*"
    assert "moveonenospc=true" in options
    assert "minfreespace=100G" in options
    assert "nonempty" not in options
    for kept in (
        "use_ino",
        "inodecalc=path-hash",
        "noforget",
        "cache.files=off",
        "dropcacheonclose=true",
    ):
        assert kept in options, "the NFS recipe is not this role's to change"


def test_the_union_is_written_where_mergerfs_keeps_its_two_places():
    """`mount -o remount` is rejected by fuse on this host — rehearsed on `nas`
    with mergerfs 2.33.3, `fuse: unknown option 'remount'` — so a line in
    /etc/fstab only takes effect at the next boot. The running mount is the
    xattrs on `<mount>/.mergerfs`, which is the only runtime path mergerfs
    documents. `state: present` is the safe state here: `mounted` remounts."""
    tasks = yaml.safe_load((ANSIBLE / "roles/union/tasks/main.yml").read_text())
    written = [t for t in tasks if isinstance(t, dict) and "ansible.posix.mount" in t]
    assert len(written) == 1, "one task writes the line"
    mount = written[0]["ansible.posix.mount"]
    assert mount["state"] == "present", "`mounted` remounts, and fuse rejects that"
    assert mount["path"] == "{{ union_mountpoint }}"
    assert mount["backup"] is True, "the previous file is what a rollback restores"
    assert any(isinstance(t, dict) and t.get("ansible.builtin.script") for t in tasks), (
        "nothing converges the running mount"
    )
    text = (ANSIBLE / "roles/union/tasks/main.yml").read_text()
    assert "union-options.py --apply" in text
    assert "fuse: unknown option" in text, "the next reader has to know why not a remount"
    assert "is match('changed')" in text, (
        "the `script` module merges stderr into stdout, so the change marker is matched "
        "from the start of the output and never compared whole"
    )


def test_the_runtime_pair_is_the_form_mergerfs_reports():
    """`moveonenospc=true` is mergerfs's alias for the `mfs` policy, so the xattr
    the card checks — `xattr -p user.mergerfs.moveonenospc .mergerfs` — answers
    `mfs`, not `true`; and a size is printed in bytes, not as `100G`."""
    defaults = yaml.safe_load((ANSIBLE / "roles/union/defaults/main.yml").read_text())
    assert defaults["union_runtime"] == {
        "moveonenospc": "mfs",
        "minfreespace": str(100 * 1024**3),
    }


def test_the_union_role_runs_only_where_the_disks_are():
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert "- role: union" in site
    tasks = yaml.safe_load((ANSIBLE / "roles/union/tasks/main.yml").read_text())
    assert any("group_names" in str(t) and "storage" in str(t) for t in tasks)
    assert site.index("- role: union") < site.index("- role: nfs"), (
        "the export table names paths inside the union, so the union mounts first"
    )


def test_the_union_script_writes_only_what_differs(tmp_path):
    """The drift report is the point: a converged union has to print no change.
    The script is therefore run against a directory whose xattrs stand in for
    the mount's control file."""
    import os
    import subprocess
    import sys

    control = tmp_path / ".mergerfs"
    control.write_text("")
    wanted = {"moveonenospc": "mfs", "minfreespace": "107374182400"}
    script = str(ANSIBLE / "roles/union/files/union-options.py")

    def run(*args):
        env = dict(os.environ, UNION_RUNTIME='{"moveonenospc": "mfs", "minfreespace": "107374182400"}')
        return subprocess.run(
            [sys.executable, script, "--control", str(control), *args],
            capture_output=True, text=True, env=env,
        )

    try:
        os.setxattr(control, "user.mergerfs.moveonenospc", b"false")
        os.setxattr(control, "user.mergerfs.minfreespace", b"53687091200")
    except OSError:
        import pytest

        pytest.skip("this filesystem does not carry user xattrs")

    read = run()
    assert read.returncode == 1, "a mount that differs from the file is a failure, not silence"
    assert "moveonenospc=false" in read.stdout
    assert "differs: minfreespace, moveonenospc" in read.stderr

    first = run("--apply")
    assert first.returncode == 0, first.stderr
    assert first.stdout.startswith("changed"), first.stdout
    assert "moveonenospc" in first.stdout
    assert all(
        os.getxattr(control, "user.mergerfs." + name).decode() == value
        for name, value in wanted.items()
    )

    second = run("--apply")
    assert second.returncode == 0
    assert second.stdout.strip() == "unchanged", "a converged mount reported a change"


def make_adopt(key=None, env=None):
    command = ["make", "-C", str(ANSIBLE), "adopt"]
    if key is not None:
        command.append("KEY=" + str(key))
    return subprocess.run(
        command, capture_output=True, text=True, env=env,
    )


def a_key(tmp_path, name="homelab_live", comment="operator@laptop", password=""):
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", password, "-C", comment,
         "-f", str(tmp_path / name)],
        check=True, capture_output=True,
    )
    return tmp_path / (name + ".pub")


def test_make_adopt_prints_a_line_that_loads_as_yaml(tmp_path):
    run = make_adopt(a_key(tmp_path))
    assert run.returncode == 0, run.stderr
    entry = next(line for line in run.stdout.splitlines() if line.startswith("  - "))
    assert yaml.safe_load("keys:\n" + entry)["keys"][0].startswith("ssh-ed25519 ")
    assert "fingerprint SHA256:" in run.stdout


def test_make_adopt_never_edits_the_inventory(tmp_path):
    before = (ANSIBLE / "inventory/group_vars/all.yml").read_bytes()
    assert make_adopt(a_key(tmp_path)).returncode == 0
    assert (ANSIBLE / "inventory/group_vars/all.yml").read_bytes() == before


def test_make_adopt_refuses_a_file_that_is_not_a_key(tmp_path):
    junk = tmp_path / "junk.pub"
    junk.write_text("hello\n")
    run = make_adopt(junk)
    assert run.returncode != 0
    assert "not an OpenSSH public key" in run.stderr


def test_make_adopt_refuses_a_public_key_without_its_private_half(tmp_path):
    pub = a_key(tmp_path)
    orphan = tmp_path / "orphan.pub"
    orphan.write_bytes(pub.read_bytes())
    run = make_adopt(orphan)
    assert run.returncode != 0
    assert "proves nothing on its own" in run.stderr


def test_make_adopt_refuses_a_mismatched_pair(tmp_path):
    a_key(tmp_path, "first")
    pub = a_key(tmp_path, "second")
    pub.write_bytes((tmp_path / "first.pub").read_bytes())
    run = make_adopt(pub)
    assert run.returncode != 0
    assert "does not match" in run.stderr


def test_make_adopt_survives_a_comment_that_would_break_yaml(tmp_path):
    run = make_adopt(a_key(tmp_path, comment='a"b@laptop'))
    assert run.returncode == 0, run.stderr
    entry = next(line for line in run.stdout.splitlines() if line.startswith("  - "))
    assert yaml.safe_load("keys:\n" + entry)["keys"][0].endswith('a"b@laptop')


def test_make_adopt_survives_a_backslash_in_the_comment(tmp_path):
    run = make_adopt(a_key(tmp_path, comment='a\\b@laptop'))
    assert run.returncode == 0, run.stderr
    entry = next(line for line in run.stdout.splitlines() if line.startswith("  - "))
    assert yaml.safe_load("keys:\n" + entry)["keys"][0].endswith('a\\b@laptop')


def test_make_adopt_reports_a_passphrase_protected_key(tmp_path):
    pub = a_key(tmp_path, password="secret")
    run = make_adopt(pub)
    assert run.returncode != 0
    assert "cannot be read without a passphrase" in run.stderr


def test_make_adopt_finds_the_default_key_without_a_key_argument(tmp_path):
    a_key(tmp_path)
    (tmp_path / ".ssh").mkdir()
    for half in ("homelab_live", "homelab_live.pub"):
        (tmp_path / half).rename(tmp_path / ".ssh" / half)
    run = make_adopt(env={**os.environ, "HOME": str(tmp_path)})
    assert run.returncode == 0, run.stderr
    entry = next(line for line in run.stdout.splitlines() if line.startswith("  - "))
    assert yaml.safe_load("keys:\n" + entry)["keys"][0].startswith("ssh-ed25519 ")


def test_make_adopt_prints_a_creation_command_that_works(tmp_path):
    """The hint names the file the target then reads, so `$(KEY)` ending in
    `.pub` sent `ssh-keygen` to write the private half under that name and the
    target refused its own output. The command is run here, not matched."""
    env = {**os.environ, "HOME": str(tmp_path)}
    missing = make_adopt(env=env)
    assert missing.returncode != 0, "a laptop with no key was adopted anyway"
    created = re.search(r"-f (\S+) creates it", missing.stderr)
    assert created, missing.stderr
    (tmp_path / ".ssh").mkdir()
    # The empty answer is the empty passphrase the runbook tells the operator to
    # accept; a real terminal prompts for it, a test has to supply it.
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-f", created.group(1)],
        check=True, input="", capture_output=True, text=True,
    )
    run = make_adopt(env=env)
    assert run.returncode == 0, run.stderr
    entry = next(line for line in run.stdout.splitlines() if line.startswith("  - "))
    assert yaml.safe_load("keys:\n" + entry)["keys"][0].startswith("ssh-ed25519 ")


def test_the_key_list_is_declared_and_well_formed():
    defaults = load("inventory/group_vars/all.yml")
    keys = defaults["trusted_ssh_keys"]
    assert isinstance(keys, list) and keys, "an empty list locks every host out"
    pattern = defaults["trusted_ssh_key_pattern"]
    malformed = [key for key in keys if not re.match(pattern, key)]
    assert malformed == [], malformed
    assert defaults["human_user"] == "vronteix"


def test_the_key_pattern_refuses_a_body_that_is_not_whole_base64_groups():
    """The shape check is the only one an offline run makes, so it has to refuse
    the ragged paste: a body whose length cannot be a base64 body at all."""
    pattern = load("inventory/group_vars/all.yml")["trusted_ssh_key_pattern"]
    assert re.match(pattern, "ssh-ed25519 QUJDRA operator@laptop") is None
    assert re.match(pattern, "ssh-ed25519 QUJDR operator@laptop") is None
    assert re.match(pattern, "ssh-ed25519 QUJD= operator@laptop") is None
    assert re.match(pattern, "ssh-ed25519 A operator@laptop") is None
    assert re.match(pattern, "ssh-ed25519 QUJDRA== operator@laptop") is not None
    assert re.match(pattern, "ssh-ed25519 QUJD operator@laptop") is not None


def test_the_list_is_refused_before_an_account_is_written():
    tasks = yaml.safe_load((ANSIBLE / "roles/automation/tasks/main.yml").read_text())
    asserts = [
        task["ansible.builtin.assert"]
        for task in tasks
        if isinstance(task, dict) and "ansible.builtin.assert" in task
    ]
    joined = "\n".join(str(check) for check in asserts)
    assert "trusted_ssh_keys is defined" in joined
    assert "trusted_ssh_keys | length > 0" in joined
    assert "reject('match', trusted_ssh_key_pattern)" in joined
    names = [task["name"] for task in tasks if isinstance(task, dict)]
    assert names.index("Refuse a key list that cannot be declared") < names.index(
        "Create the automation account, key-only"
    )


def test_the_automation_account_is_written_from_the_declared_list():
    tasks = yaml.safe_load((ANSIBLE / "roles/automation/tasks/main.yml").read_text())
    writes = [
        task["ansible.builtin.copy"]
        for task in tasks
        if isinstance(task, dict) and "ansible.builtin.copy" in task
        and str(task["ansible.builtin.copy"].get("dest", "")).endswith("/.ssh/authorized_keys")
    ]
    assert len(writes) == 1, writes
    write = writes[0]
    assert "trusted_ssh_keys | join" in write["content"]
    # The YAML scalar is double-quoted, so its `\n` are real newlines by the time
    # Jinja sees them: the join separator is a newline and the file ends with one.
    # A tidy-up into a single-quoted scalar would turn both into two characters
    # and write one long line holding two dead keys, so the two assertions below
    # exist to go red on it.
    assert "join('\n')" in write["content"], write["content"]
    assert write["content"].endswith("\n"), write["content"][-8:]
    assert "automation_user" in write["dest"]
    assert write["backup"] is True
    assert write["mode"] == "0600"


def test_no_task_reads_the_human_key_file_any_more():
    for path in yaml_files():
        assert "automation_key_source" not in path.read_text(), path
    role = (ANSIBLE / "roles/automation/tasks/main.yml").read_text()
    assert "remote_src" not in role
    assert "getent_passwd" not in role


def test_the_human_account_is_written_from_the_declared_list():
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    writes = [
        task["ansible.builtin.copy"]
        for task in tasks
        if isinstance(task, dict) and "ansible.builtin.copy" in task
        and str(task["ansible.builtin.copy"].get("dest", "")).endswith("/.ssh/authorized_keys")
    ]
    assert len(writes) == 1, writes
    write = writes[0]
    assert "trusted_ssh_keys | join" in write["content"]
    # Same double-quoted shape as the automation role: a single-quoted tidy-up
    # would pass backslash-n and write one line holding both keys, dead.
    assert "join('\n')" in write["content"], write["content"]
    assert write["content"].endswith("\n"), write["content"][-8:]
    assert write["owner"] == write["group"] == "{{ human_user }}"
    assert "human_user" in write["dest"]
    assert write["backup"] is True
    assert write["mode"] == "0600"
    names = [task["name"] for task in tasks if isinstance(task, dict)]
    assert names.index("Give the human account the keys declared in group_vars") < names.index(
        "Remove the passwordless sudo grant on the admins group"
    )


def test_accounts_refuses_to_close_password_logins_without_a_declared_key():
    tasks = yaml.safe_load((ANSIBLE / "roles/accounts/tasks/main.yml").read_text())
    guards = [
        task["ansible.builtin.assert"]
        for task in tasks
        if isinstance(task, dict) and "ansible.builtin.assert" in task
    ]
    joined = "\n".join(str(check) for check in guards)
    assert "sshd_password_auth is defined" in joined
    assert "trusted_ssh_keys | length > 0" in joined
    assert "ansible_user | default('') != 'root'" in joined


def test_ansible_cfg_names_the_homelab_identity():
    cfg = (ANSIBLE / "ansible.cfg").read_text()
    assert "private_key_file = ~/.ssh/homelab_live" in cfg


def test_the_identity_is_named_in_one_place():
    for path in yaml_files():
        assert "ansible_ssh_private_key_file" not in path.read_text(), path
        assert "private_key_file" not in path.read_text(), path


def test_the_parity_read_accepts_a_syncs_lock_and_nothing_else():
    """A sync of the whole array holds the content lock for most of a day, and
    `snapraid status` then prints `Self test...`, writes `SnapRAID is already in
    use!` to stderr and exits 1. That is the array saying "busy", and taken as a
    failure it painted a correct node red at the end of the run for as long as
    the sync lasted — seen on `nas`, 2026-11-25, during the declared-key rollout.

    The condition is evaluated here rather than grepped, because "the lock answer
    is one escape and nothing else is" is the whole decision. `status` exits 2
    while blocks are unsynced, which on an array being written to is normal: that
    case prints the report and stays green.
    """
    tasks = yaml.safe_load((ANSIBLE / "roles/snapraid/tasks/main.yml").read_text())
    read = next(task for task in tasks if task.get("register") == "snapraid_status")
    failed_when = jinja2.Environment().compile_expression(read["failed_when"])

    def fails(rc, stdout, stderr):
        return bool(
            failed_when(snapraid_status=SimpleNamespace(rc=rc, stdout=stdout, stderr=stderr))
        )

    report = "SnapRAID status report\n  51 TB ...\n"
    assert fails(0, report, "") is False, "a clean read is green"
    assert fails(2, report, "") is False, "unsynced blocks print the report and are normal"
    assert fails(1, "Self test...\n", "SnapRAID is already in use!\n") is False, (
        "the lock answer is the array answering busy, not a broken host"
    )
    assert fails(1, "", "snapraid: error: cannot open /etc/snapraid.conf") is True
    assert fails(1, "Self test...\n", "") is True, "a run with no report and no lock answer fails"


def test_the_disks_role_keeps_a_failed_data_mount_from_holding_the_boot():
    """A mount that fails under `local-fs.target` starts `emergency.target`,
    which pulls in no `sshd`: the headless `nas` is then reachable only from a
    console. Every data line therefore carries `nofail` and a device timeout,
    while `/` and the ESP stay strict — a host that cannot mount its root is
    not one to keep booting."""
    defaults = ANSIBLE / "roles/disks/defaults/main.yml"
    assert defaults.exists(), "no disks role: the nine data lines are owned by nobody"
    options = load("roles/disks/defaults/main.yml")["disks_mount_options"]
    assert "nofail" in options
    assert any(option.startswith("x-systemd.device-timeout=") for option in options)

    tasks = yaml.safe_load((ANSIBLE / "roles/disks/tasks/main.yml").read_text())
    writes = [task["ansible.posix.mount"] for task in tasks
              if isinstance(task, dict) and "ansible.posix.mount" in task]
    assert writes, "nothing writes the data lines"
    for write in writes:
        assert write["state"] == "present", "`mounted` would remount a disk that is live"
        assert write["backup"] is True, "the previous file is what a rollback restores"
        assert "disks_mount_options" in str(write["opts"]), (
            "one option list, or a line drifts from the test above"
        )


def test_every_data_disk_is_declared_once_and_nothing_essential_is_optional():
    host = load("inventory/host_vars/nas.yml")
    assert "disks_mounts" in host, "the data lines are not declared for the host that holds them"
    mounts = host["disks_mounts"]
    paths = [mount["path"] for mount in mounts]
    assert set(paths) == {
        "/mnt/hdd0", "/mnt/hdd1", "/mnt/hdd2", "/mnt/hdd3",
        "/mnt/hdd4", "/mnt/hdd5", "/mnt/snap", "/mnt/ssd0", "/mnt/ultrafaststorage",
    }
    assert len(paths) == len(set(paths)) == 9
    assert not {"/", "/boot", "/boot/efi"} & set(paths), (
        "a host that cannot mount these should not come up"
    )
    for mount in mounts:
        assert mount["src"], "a line without a source is not a mount"


def test_the_disks_role_refuses_a_source_the_host_does_not_carry():
    """A declared UUID that no device carries would be written into fstab and
    fail at the next boot. The run, with a human present, is where it is refused."""
    path = ANSIBLE / "roles/disks/tasks/main.yml"
    assert path.exists(), "no disks role to guard the table"
    text = path.read_text()
    assert "'storage' in group_names" in text
    assert "lsblk" in text and "UUID" in text
    assert "isblk" in text, "the LVM source is a path, and it is checked as one"


def test_the_union_cannot_hold_the_boot_either():
    options = load("roles/union/defaults/main.yml")["union_options"]
    assert "nofail" in options, (
        "a mergerfs that fails to mount must not stop the host from reaching sshd"
    )


def test_the_disks_are_owned_before_the_union_is_made_over_them():
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert "- role: disks" in site
    assert site.index("- role: disks") < site.index("- role: union")


def test_the_units_role_is_wired_for_the_cluster_nodes_only():
    """The failed units are the four Kubernetes nodes' problem. The two edge Pis
    run their own compose stacks and are not in scope."""
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert "- role: units" in site
    tasks = (ANSIBLE / "roles/units/tasks/main.yml").read_text()
    assert "'cluster' in group_names" in tasks


def test_the_cluster_nodes_hold_no_swap():
    """`nas` and `nuc0` carried a line to a `/swap.img` that had been deleted,
    `streaming` a working 8G file, and `rbp2` none: three answers to one question.
    The role gives it one — the nodes do not swap — and refuses to end a run
    while a device is still on."""
    tasks = yaml.safe_load((ANSIBLE / "roles/units/tasks/main.yml").read_text())
    commands = [task["ansible.builtin.command"] for task in tasks
                if isinstance(task, dict) and "ansible.builtin.command" in task]
    assert any("swapoff" in str(command) for command in commands), (
        "a live swap device is turned off now, not left for the next boot"
    )

    lines = [task["ansible.builtin.lineinfile"] for task in tasks
             if isinstance(task, dict) and "ansible.builtin.lineinfile" in task]
    swap_line = next((line for line in lines if "swap" in str(line.get("regexp"))), None)
    assert swap_line, "the fstab line that keeps generating the failed unit is not removed"
    assert swap_line["state"] == "absent"
    assert swap_line["backup"] is True, "the previous table is what a rollback restores"

    deletes = [task["ansible.builtin.file"] for task in tasks
               if isinstance(task, dict)
               and task.get("ansible.builtin.file", {}).get("state") == "absent"]
    assert any(str(entry["path"]) == "{{ units_swapfile }}" for entry in deletes), (
        "the file the line pointed at goes too, or 8G sits there for nobody"
    )
    assert any("isreg" in str(task) for task in tasks), (
        "a path that is a block device is refused, never deleted as a file"
    )

    reads = [task for task in tasks
             if isinstance(task, dict) and task.get("register") == "units_swap_after"]
    assert reads and "swapon" in reads[0]["ansible.builtin.command"]
    asserts = [task["ansible.builtin.assert"]["that"] for task in tasks
               if isinstance(task, dict) and "ansible.builtin.assert" in task]
    assert any("units_swap_after" in str(assertion) for assertion in asserts), (
        "the run proves the node stopped swapping instead of assuming it"
    )


def test_a_failed_unit_with_no_file_left_is_cleared_not_kept_red():
    """`snap-core20-2769.mount` names a snap revision that is gone and the forced
    first sync is a transient unit: neither can be restarted, and both sit in
    `systemctl --failed` for ever. Only those are cleared. A unit whose file
    still exists and fails is a real failure, and the role leaves it visible."""
    tasks = yaml.safe_load((ANSIBLE / "roles/units/tasks/main.yml").read_text())
    read = next(task for task in tasks
                if isinstance(task, dict) and task.get("register") == "units_failed")
    assert "--failed" in read["ansible.builtin.command"]
    assert "--quiet" in read["ansible.builtin.command"], (
        "`0 loaded units listed` is printed without it, and would be read as a unit name"
    )

    clear = next(task for task in tasks
                 if isinstance(task, dict)
                 and "reset-failed" in str(task.get("ansible.builtin.command", ""))
                 and "not-found" in str(task.get("when", "")))
    condition = str(clear["when"])
    assert "not-found" in condition, "a unit whose file is gone is cleared"
    assert "Transient=yes" in condition, "a unit that never comes back is cleared"
    assert "loaded" not in condition.replace("not-found", ""), (
        "a unit that still exists is never cleared"
    )


def test_the_rc_local_leftover_is_removed_from_the_host_that_has_one():
    """`streaming`'s `/etc/rc.local` has no shebang, so systemd answers `Exec
    format error` at every boot — while `ipconfig.service` already sets the same
    queue length and succeeded at the same boot."""
    host = load("inventory/host_vars/streaming.yml")
    assert host["units_rc_local_absent"] is True
    for other in ("nas", "rbp2"):
        assert "units_rc_local_absent" not in load(f"inventory/host_vars/{other}.yml"), (
            f"{other} has no rc.local to remove; a flag there would invent one"
        )

    tasks = yaml.safe_load((ANSIBLE / "roles/units/tasks/main.yml").read_text())
    removed = [task["ansible.builtin.file"] for task in tasks
               if isinstance(task, dict)
               and task.get("ansible.builtin.file", {}).get("state") == "absent"]
    paths = {str(entry["path"]) for entry in removed}
    assert "/etc/rc.local" in paths, "the file systemd cannot execute is left in place"
    assert "/etc/systemd/system/rc-local.service" in paths, (
        "the unit file the image installed goes with it"
    )
    guarded = [task for task in tasks
               if isinstance(task, dict)
               and task.get("ansible.builtin.file", {}).get("path") == "/etc/rc.local"]
    assert "units_rc_local_absent" in str(guarded[0]["when"]), (
        "the removal is declared per host, never for every node"
    )

    resets = [task for task in tasks
              if isinstance(task, dict)
              and "reset-failed rc-local.service" in str(task.get("ansible.builtin.command", ""))
              and "units_rc_local_absent" in str(task.get("when"))]
    assert resets, (
        "Ubuntu's own rc-local.service is still loaded from /lib, so removing the "
        "script leaves the old failure on the list until it is cleared by name"
    )


def test_wait_online_waits_for_the_interface_the_host_has():
    """cloud-init's netplan marks `rbp2`'s only interface `optional: true`, which
    renders `RequiredForOnline=no`. The unit then waits for an interface that
    nothing requires and times out, every boot. Naming the interface is enough:
    with it, the check returns in 0.05 s."""
    host = load("inventory/host_vars/rbp2.yml")
    assert host["units_wait_online_interface"] == "eth0"
    for other in ("nas", "streaming"):
        assert "units_wait_online_interface" not in load(f"inventory/host_vars/{other}.yml"), (
            f"{other} does not carry this failure; the drop-in is per host"
        )

    tasks = yaml.safe_load((ANSIBLE / "roles/units/tasks/main.yml").read_text())
    copies = [task["ansible.builtin.copy"] for task in tasks
              if isinstance(task, dict) and "ansible.builtin.copy" in task]
    dropin = next(copy for copy in copies
                  if "systemd-networkd-wait-online.service.d" in str(copy["dest"]))
    assert "--interface={{ units_wait_online_interface }}" in dropin["content"], (
        "the unit is told which interface to wait for"
    )
    assert "ExecStart=\n" in dropin["content"] or dropin["content"].count("ExecStart=") == 2, (
        "a drop-in cannot add to the vendor ExecStart; the empty assignment resets it"
    )
    started = [task["ansible.builtin.systemd"] for task in tasks
               if isinstance(task, dict)
               and task.get("ansible.builtin.systemd", {}).get("name")
               == "systemd-networkd-wait-online.service"]
    assert started and started[0]["state"] == "started", (
        "the unit is started once told what to wait for, so the fix is proved"
    )


def resolver_tasks():
    return yaml.safe_load((ANSIBLE / "roles/resolver/tasks/main.yml").read_text())


def test_the_resolver_role_owns_the_nodes_resolv_conf():
    """None of the four nodes took its nameservers from the repository: `nas` and
    `nuc0` read a hand-edited `resolvconf` head (Pi + 1.1.1.1), `streaming` and
    `rbp2` read the stub, and DHCP supplied the uplink list. Card 889: CoreDNS
    inherited nuc0's file with `dnsPolicy: Default` and answered one
    `*.kub.local` query in three with NXDOMAIN. The role has to own all three
    places, or the next DHCP lease puts a public resolver back."""
    tasks = resolver_tasks()
    texts = [task.get("ansible.builtin.file") or task.get("ansible.builtin.copy")
             or task.get("ansible.builtin.template") for task in tasks]
    links = [t for t in texts if t and t.get("state") == "link"]
    assert links and links[0]["path"] == "/etc/resolv.conf", (
        "the symlink is the file every process reads"
    )
    assert links[0]["src"] == "/run/systemd/resolve/resolv.conf", (
        "the stub at 127.0.0.53 is the one thing a container cannot follow"
    )
    dests = {t.get("dest") for t in texts if t and t.get("dest")}
    assert "/etc/netplan/90-resolvers.yaml" in dests, (
        "netplan is what refuses DHCP's nameservers"
    )
    assert "/etc/systemd/resolved.conf.d/90-pihole-resolvers.conf" in dests, (
        "the drop-in keeps the stub listener off and clears the packaged list"
    )


def test_the_resolver_list_is_the_two_edge_addresses_and_nothing_else():
    defaults = load("roles/resolver/defaults/main.yml")
    assert "groups['edge']" in defaults["resolver_nameservers"]
    assert "hostvars" in defaults["resolver_nameservers"]
    assert "ansible_host" in defaults["resolver_nameservers"], (
        "the inventory stays the one place an address is written"
    )

    netplan = (ANSIBLE / "roles/resolver/templates/90-resolvers.yaml.j2").read_text()
    assert "use-dns: false" in netplan, "DHCP's nameservers are the ones that must go"
    assert "nameservers:" in netplan and "{{ resolver_nameservers | join(', ') }}" in netplan
    assert "dhcp4: false" not in netplan, "the address still comes from DHCP"

    tasks = resolver_tasks()
    guards = [task["ansible.builtin.assert"] for task in tasks
              if isinstance(task, dict) and "ansible.builtin.assert" in task]
    assert any("resolver_nameservers | length == 2" in str(guard.get("that")) for guard in guards), (
        "a third host in `edge` would silently become a resolver"
    )


def test_the_resolver_drop_in_matches_the_edge_pis():
    """The Pis already carry the same drop-in, written by hosts-pi.sh. Two copies
    are two chances to drift, so the directives have to agree even though the
    comments differ (one names the script, the other the role)."""
    role = (ANSIBLE / "roles/resolver/files/90-pihole-resolvers.conf").read_text()
    pi = (ANSIBLE / "playbooks/templates/runners/90-pihole-resolvers.conf").read_text()

    def directives(text):
        return [
            line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith(("#", "["))
        ]

    assert directives(role) == directives(pi) == ["DNS=", "DNSStubListener=no"], (
        "an empty global DNS leaves netplan in charge, and the stub must be off"
    )


def test_unattended_upgrades_holds_the_nvidia_driver_on_streaming():
    """unattended-upgrades bumped the NVIDIA userspace packages without a
    module DKMS could build, and `nvidia.com/gpu` dropped to 0. The GPU host
    must declare patterns that match every NVIDIA package and no other host
    may carry them."""
    host = load("inventory/host_vars/streaming.yml")
    patterns = host["unattended_upgrades_blacklist"]
    for package in (
        "nvidia-dkms-580-server",
        "nvidia-utils-580-server",
        "nvidia-kernel-source-580-server",
        "nvidia-kernel-common-580-server",
        "nvidia-compute-utils-580-server",
        "nvidia-headless-580-server",
        "nvidia-firmware-580-server-580.196.11",
        "libnvidia-cfg1-580-server",
        "libnvidia-compute-580-server",
        "libnvidia-decode-580-server",
        "libnvidia-encode-580-server",
        "xserver-xorg-video-nvidia-580-server",
        "libxnvctrl0",
    ):
        assert any(re.match(pattern, package) for pattern in patterns), (
            f"no blacklist pattern matches {package}"
        )
    assert "linux-headers-generic" in host["unattended_upgrades_packages"], (
        "DKMS needs the headers to rebuild for a new kernel"
    )
    for other in ("nas", "nuc0", "rbp2", "rbp0", "rbp1"):
        path = ANSIBLE / f"inventory/host_vars/{other}.yml"
        if not path.exists():
            continue
        other_host = yaml.safe_load(path.read_text()) or {}
        assert "unattended_upgrades_blacklist" not in other_host, (
            f"{other} has no GPU; it keeps the distribution's unattended-upgrades policy"
        )


def test_unattended_upgrades_role_writes_a_dropin_after_the_distribution_file():
    defaults = load("roles/unattended_upgrades/defaults/main.yml")
    dropin = defaults["unattended_upgrades_dropin"]
    assert dropin.startswith("/etc/apt/apt.conf.d/")
    assert pathlib.PurePosixPath(dropin).name > "50unattended-upgrades", (
        "keep the drop-in after the distribution's file so the host policy is read last"
    )
    tasks = yaml.safe_load((ANSIBLE / "roles/unattended_upgrades/tasks/main.yml").read_text())
    templates = [
        task["ansible.builtin.template"] for task in tasks
        if isinstance(task, dict) and "ansible.builtin.template" in task
    ]
    assert templates and templates[0]["dest"] == "{{ unattended_upgrades_dropin }}"
    site = (ANSIBLE / "playbooks/site.yml").read_text()
    assert "- unattended_upgrades" in site or "- role: unattended_upgrades" in site
    template = jinja2.Template(
        (ANSIBLE / "roles/unattended_upgrades/templates/unattended-upgrades-local.conf.j2").read_text()
    )
    rendered = template.render(
        unattended_upgrades_blacklist=["^nvidia-", "^libnvidia-"],
        inventory_hostname="streaming",
    )
    assert "Unattended-Upgrade::Package-Blacklist {" in rendered
    assert '"^nvidia-";' in rendered
    assert '"^libnvidia-";' in rendered
    assert 'Unattended-Upgrade::Automatic-Reboot "false";' in rendered
    removals = [
        task["ansible.builtin.file"] for task in tasks
        if isinstance(task, dict) and "ansible.builtin.file" in task
    ]
    assert removals and removals[0]["state"] == "absent", (
        "a host that declares no blacklist must not keep the drop-in"
    )
    text = (REPO / "docs/runbooks/gpu-operator.md").read_text()
    assert "51unattended-upgrades-local" in text
    assert "hold the NVIDIA packages out of unattended-upgrades" in text
    assert "Upgrading the driver deliberately" in text


def test_the_resolver_role_proves_its_own_outcome():
    tasks = resolver_tasks()
    reads = [task for task in tasks if isinstance(task, dict)
             and task.get("register") == "resolver_resolv_conf"]
    assert reads, "the role reads back what it wrote"
    assert reads[0]["changed_when"] is False
    assert any(isinstance(task, dict) and "ansible.builtin.meta" in task
               and task["ansible.builtin.meta"] == "flush_handlers" for task in tasks), (
        "the handlers write the file, so the read cannot come before them"
    )
    asserts = [task for task in tasks if isinstance(task, dict)
               and "ansible.builtin.assert" in task
               and "sort == resolver_nameservers | sort" in str(task["ansible.builtin.assert"].get("that"))]
    assert asserts, "a file naming a third server must fail the run, not pass it"

