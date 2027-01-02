import fcntl
import hashlib
import ipaddress
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import time

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "ansible/pi/hosts-pi.sh"


def run(*args, root=None, env=None, script=None):
    merged = dict(os.environ)
    if root:
        merged["PI_ROOT"] = str(root)
    merged.update(env or {})
    return subprocess.run(
        [str(script or SCRIPT), *args], capture_output=True, text=True, env=merged
    )


COMPOSE_HEADER = "--- /home/vronteix/dockers/docker-compose.yml\n"


def rendered_compose(host):
    """The compose block as text, newline-normalised, ending in one newline —
    the same shape `read_text()` gives the file written on the Pi."""
    out = run("render", host)
    assert out.returncode == 0, out.stderr
    assert COMPOSE_HEADER in out.stdout, out.stdout
    block = out.stdout.split(COMPOSE_HEADER, 1)[1]
    return block.split("\n--- ", 1)[0] + "\n"


CADDYFILE_HEADER = "--- /home/vronteix/dockers/Caddyfile\n"


def rendered_caddyfile(host):
    """The Caddyfile block, shaped the same way."""
    out = run("render", host)
    assert out.returncode == 0, out.stderr
    assert CADDYFILE_HEADER in out.stdout, out.stdout
    block = out.stdout.split(CADDYFILE_HEADER, 1)[1]
    return block.split("\n--- ", 1)[0] + "\n"


def test_render_prints_the_pinned_images_for_each_pi():
    for host in ("rbp0", "rbp1"):
        out = run("render", host)
        assert out.returncode == 0, out.stderr
        assert "jacklul/pihole:2026.12.0" in out.stdout
        assert "wg-easy:15.5.0" in out.stdout
        assert '"51821:51821/udp"' in out.stdout


def test_wg_easy_15_gets_its_settings_from_the_panel_not_the_environment():
    """v15 keeps its configuration in its own database and refuses to start
    when PASSWORD or PASSWORD_HASH is in the environment — which is what a v14
    env_file passed in. What it does read is the panel's port and the proxy it
    sits behind."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    service = compose["services"]["wg-easy"]
    assert service["image"] == "ghcr.io/wg-easy/wg-easy:15.5.0"
    environment = dict(item.split("=", 1) for item in service["environment"])
    assert environment["PORT"] == "5000"
    assert environment["INSECURE"] == "false", "caddy terminates TLS in front of it"
    assert environment["TRUSTED_PROXIES"] == "172.30.0.0/24"
    assert "PASSWORD" not in environment
    assert "PASSWORD_HASH" not in environment
    assert "env_file" not in service, (
        "v15 reads its database and refuses to start on a v14 env_file"
    )


def test_the_panel_carries_no_oauth_block():
    """The edge-auth decision: no provider exists, sign-in is local, and the
    compose file's next touch is when the unused block goes."""
    block = rendered_compose("rbp0")
    assert "OAUTH" not in block, block
    assert "wg-easy.env" not in block, block


def test_the_panel_is_not_published_and_caddy_is_the_only_way_in():
    """The finding this closes: 5000 answered plain HTTP on every interface.
    It is now reachable on the compose network alone, and caddy holds the only
    socket the LAN can open."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    assert compose["services"]["wg-easy"]["ports"] == ["51821:51821/udp"], (
        "only the WireGuard UDP port is published; the panel's 5000 is not"
    )

    caddy = compose["services"]["caddy"]
    assert caddy["image"] == "caddy:2.11.9"
    assert caddy["ports"] == ["8443:8443"]
    assert "./Caddyfile:/etc/caddy/Caddyfile:ro" in caddy["volumes"]
    assert "./certs:/certs:ro" in caddy["volumes"]
    assert caddy["networks"] == ["panel"]
    assert compose["services"]["wg-easy"]["networks"] == ["panel"]
    assert compose["networks"]["panel"]["ipam"]["config"][0]["subnet"] == (
        "172.30.0.0/24"
    )
    assert (
        "--collector.textfile.directory=/host/var/lib/node-exporter/textfile"
        in compose["services"]["node_exporter"]["command"]
    ), "the series the edge scripts publish are read by no one otherwise"


def test_the_smart_exporter_runs_unprivileged_with_one_device():
    """The security finding behind #578: the exporter was `privileged: true` and
    published 9902 on every interface. smartctl needs CAP_SYS_RAWIO for the
    SG_IO passthrough and the one device node; a published port is DNAT'd before
    ufw, so the endpoint answered the whole LAN with the disk's serial."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    exporter = compose["services"]["smartctl-exporter"]
    assert "privileged" not in exporter
    assert "ports" not in exporter
    assert exporter["network_mode"] == "host", (
        "a published port would keep it outside ufw's INPUT chain"
    )
    assert exporter["cap_drop"] == ["ALL"]
    assert exporter["cap_add"] == ["SYS_RAWIO"]
    assert exporter["devices"] == ["/dev/sda:/dev/sda"]
    assert exporter["security_opt"] == ["no-new-privileges:true"]


def test_the_pihole_panel_serves_a_leaf_from_the_internal_ca():
    """Pi-hole minted its own CN=pi.hole leaf, and both hosts presented the same
    one, so no client could verify it against the address it dialled. Each host
    now serves one combined PEM from the internal CA, named by
    `webserver.tls.cert`, and ./certs reaches the container read-only."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    assert "./certs:/certs:ro" in compose["services"]["pihole"]["volumes"]

    settings = (
        REPO / "ansible/playbooks/templates/runners/pihole.settings"
    ).read_text()
    assert "FTLCONF_webserver_tls_cert=/certs/pihole.pem" in settings

    for host, name in (
        ("rbp0", "pihole-rbp0.kub.local"),
        ("rbp1", "pihole-rbp1.kub.local"),
    ):
        out = run("render", host)
        assert out.returncode == 0, out.stderr
        assert name in out.stdout


def test_each_pihole_name_wins_over_the_wildcard():
    """The cluster's exporter dials the name, so the record has to beat the
    `*.kub.local` wildcard above it; dnsmasq matches the longest suffix."""
    dns = (
        REPO / "ansible/playbooks/templates/runners/02-my-wildcard-dns.conf"
    ).read_text()
    assert "address=/pihole-rbp0.kub.local/192.168.1.22" in dns
    assert "address=/pihole-rbp1.kub.local/192.168.1.38" in dns


def test_the_new_internal_zone_answers_with_the_cluster_address():
    """The Android phone resolves `*.kub.local` as mDNS and never asks a DNS server on Wi-Fi.
    `.kub.internal` is an ordinary unicast name, so the wildcard has to exist before any chart is
    renamed; without it the new hosts are NXDOMAIN on every LAN client."""
    dns = (
        REPO / "ansible/playbooks/templates/runners/02-my-wildcard-dns.conf"
    ).read_text()
    assert "address=/kub.internal/192.168.1.46" in dns
    # The old zone keeps answering through the soak: the edge Pi names and the redirect need it.
    assert "address=/kub.local/192.168.1.46" in dns


def test_the_local_answers_are_cached_for_minutes_not_a_day():
    """A local answer is cached by every client, so a day-long TTL stranded them on
    the old address across a node move or a failover. `verify` compares the file
    the host carries with this template, and nothing else pins the value."""
    dns = (
        REPO / "ansible/playbooks/templates/runners/02-my-wildcard-dns.conf"
    ).read_text()
    assert "local-ttl=300" in dns
    assert "local-ttl=86400" not in dns


def test_renovate_may_bump_wg_easy_again():
    """The hold at <15 existed only until the v14 config was migrated. Leaving
    it behind freezes the image on the release that carried the migration."""
    renovate = json.loads((REPO / ".github/renovate.json").read_text())
    holds = [
        rule
        for rule in renovate["packageRules"]
        if "ghcr.io/wg-easy/wg-easy" in rule.get("matchPackageNames", [])
    ]
    assert not holds, holds


def test_render_refuses_a_host_it_does_not_know():
    out = run("render", "rbp9")
    assert out.returncode == 2
    assert "rbp9" in out.stderr


def test_the_two_hosts_render_the_same_stack():
    """One database, one port, one endpoint: the two hosts must render the same
    bytes, or a config minted on one names something the other does not serve."""
    assert rendered_compose("rbp0") == rendered_compose("rbp1")


def test_both_hosts_publish_the_wireguard_port():
    for host in ("rbp0", "rbp1"):
        block = rendered_compose(host)
        assert '"51821:51821/udp"' in block, block
        assert "51822" not in block, block
        assert "@WG_UDP_PORT@" not in block, block


def test_each_host_serves_the_panel_on_its_own_name():
    """One label under the internal wildcard, one leaf, one port. The Caddyfile
    is the only rendered file that carries the name, so the compose stays
    byte-identical across the two hosts."""
    rbp0 = rendered_caddyfile("rbp0")
    rbp1 = rendered_caddyfile("rbp1")
    assert "https://vpn-rbp0.kub.local:8443 {" in rbp0
    assert "vpn-rbp1.kub.local" not in rbp0
    assert "https://vpn-rbp1.kub.local:8443 {" in rbp1
    for block in (rbp0, rbp1):
        assert "@PANEL_HOST@" not in block
        assert "tls /certs/tls.pem /certs/tls-key.pem" in block
        assert "reverse_proxy wg-easy:5000" in block
        assert "admin off" in block
        assert "auto_https off" in block


def test_setup_places_the_caddyfile_and_verify_names_a_different_one(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    placed = stack / "Caddyfile"
    assert placed.read_text() == rendered_caddyfile("rbp1")

    placed.write_text("https://wrong:8443 {\n}\n")
    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {placed}" in out.stdout


def test_setup_refuses_without_each_cert_file(tmp_path):
    for missing in ("certs/tls.pem", "certs/tls-key.pem", "certs/pihole.pem"):
        root = tmp_path / missing.replace("/", "-")
        stack = _pi_fixture(root)
        (stack / missing).unlink()

        out = run("setup", "rbp0", root=root)

        assert out.returncode == 1, missing
        assert missing in out.stderr, out.stderr


def test_the_placed_file_is_what_render_printed(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)

    assert run("setup", "rbp0", root=root).returncode == 0
    assert (stack / "docker-compose.yml").read_text() == rendered_compose("rbp0")
    assert b"\r\n" in (stack / "docker-compose.yml").read_bytes()


def test_setup_is_idempotent(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    first = run("setup", "rbp1", root=root)
    assert first.returncode == 0, first.stderr
    second = run("setup", "rbp1", root=root)
    assert second.returncode == 0, second.stderr
    assert "changed=0" in second.stdout
    # A run over a host that already matches restarts nothing: the only docker
    # commands it may print are none, and the tree it reports is the same one.
    assert "--force-recreate" not in second.stdout
    assert "tree: applied" in second.stdout


def _apply_lock(root):
    return root / "run/hosts-pi/apply.lock"


def test_setup_refuses_while_another_apply_holds_the_host(tmp_path):
    """2026-12-10: two sessions applied one Pi ten minutes apart and the second
    reverted the first. The lock is the half a run still in flight cannot walk
    past; the refusal names the holder, its tree and when it started, and it
    lands before the first file is written or a container recreated."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    lock = _apply_lock(root)
    lock.parent.mkdir(parents=True)
    (root / "run/hosts-pi/apply.lock.holder").write_text(
        "pid=4242\nhost=rbp0\nuser=root\ntree=0123456789abcdef\nrevision=abc1234\n"
        "since=2026-12-10T12:10:00Z\n"
    )

    with open(lock, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            out = run("setup", "rbp0", root=root)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)

    assert out.returncode == 1
    assert "another apply is inside rbp0" in out.stderr, out.stderr
    assert "pid 4242" in out.stderr
    assert "abc1234" in out.stderr
    assert "2026-12-10T12:10:00Z" in out.stderr
    assert not (root / "home/vronteix/dockers/Caddyfile").exists(), (
        "the refusal lands before the first file is written"
    )


def test_setup_records_the_tree_it_applied_and_verify_wants_that_tree(tmp_path):
    """The lock stops a collision; the stamp catches the other half, a second
    session that arrives after the first finished. `setup` says which tree it
    applied, and `verify` fails while the tree on the host is not the caller's."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    assert "tree: applied" in out.stdout, out.stdout

    holder = (root / "run/hosts-pi/apply.lock.holder").read_text()
    assert "tree=" in holder, "the holder record lets the refusal name the run"
    stamp = (root / "var/lib/hosts-pi/applied-tree").read_text()
    assert "tree=" in stamp
    assert "host=rbp1" in stamp
    assert run("verify", "rbp1", root=root).returncode == 0

    # A second session's checkout: one template older than the host's. It applies
    # its own tree, which is the overwrite; the check is that the host says so.
    other = tmp_path / "other-ansible"
    shutil.copytree(REPO / "ansible", other)
    settings = other / "playbooks/templates/runners/pihole.settings"
    settings.write_text(settings.read_text() + "\n# a checkout that predates the merge\n")
    stale = other / "pi/hosts-pi.sh"

    out = run("setup", "rbp1", root=root, script=stale)
    assert out.returncode == 0, out.stderr
    assert "tree: replaced" in out.stdout, out.stdout
    assert run("verify", "rbp1", root=root, script=stale).returncode == 0

    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert "DIFFERS the tree this host applied" in out.stdout, out.stdout
    assert "last applied by" in out.stdout


def test_verify_from_the_installed_copy_accepts_the_tree_that_applied(tmp_path):
    """A host runs `verify` from /usr/local/sbin, not from the tree that was
    copied over. The fingerprint is content only, so the installed copy and its
    templates hash the same as the tree `setup` came from — an absolute path in
    it would make every verify on a real host fail."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0

    out = run("verify", "rbp1", root=root, script=root / "usr/local/sbin/hosts-pi.sh")

    assert out.returncode == 0, out.stdout + out.stderr
    assert "tree:" in out.stdout
    assert "this tree" in out.stdout


def test_setup_refuses_when_an_env_file_is_missing(tmp_path):
    (tmp_path / "home/vronteix/dockers").mkdir(parents=True)
    out = run("setup", "rbp0", root=tmp_path)
    assert out.returncode == 1
    assert "pihole.env" in out.stderr


def test_verify_accepts_the_hosts_file_cloud_init_writes(tmp_path):
    """`manage_etc_hosts: true` in these images makes cloud-init rewrite
    /etc/hosts on every boot, in its own layout. A script that owned the file
    would be overwritten and then report a difference no run could settle —
    which is what rbp1 did after its unattended-upgrades reboot."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    _plant_sync_keys(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    (root / "etc/hosts").write_text(
        "# Your system has configured 'manage_etc_hosts' as True.\n"
        "127.0.1.1 rbp1 rbp1\n"
        "127.0.0.1 localhost\n"
    )

    out = run("verify", "rbp1", root=root)

    assert "etc/hosts" not in out.stdout, out.stdout
    assert out.returncode == 0, out.stdout


def test_verify_names_what_is_missing(tmp_path):
    (tmp_path / "home/vronteix/dockers").mkdir(parents=True)
    out = run("verify", "rbp0", root=tmp_path)
    assert out.returncode == 1
    assert "docker-compose.yml" in out.stdout


def test_the_root_device_is_read_not_assumed():
    text = SCRIPT.read_text()
    assert "sda" not in text
    assert "/proc/mounts" in text


def sh(code):
    return subprocess.run(
        ["bash", "-c", f'source "{SCRIPT}"; {code}'],
        capture_output=True,
        text=True,
        env=dict(os.environ),
    )


def test_sourcing_the_script_does_not_run_a_verb():
    out = sh("echo ok")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "ok"


def test_a_version_inside_its_band_matches_and_a_major_jump_does_not():
    assert (
        sh(
            'version_in_band "5:29.10.1-1~ubuntu.26.04" "5:29.*" && echo in'
        ).stdout.strip()
        == "in"
    )
    assert (
        sh(
            'version_in_band "5:30.0-1~ubuntu.26.04" "5:29.*" || echo out'
        ).stdout.strip()
        == "out"
    )
    assert (
        sh(
            'version_in_band "5:28.3.2-1~ubuntu.24.04" "5:29.*" || echo out'
        ).stdout.strip()
        == "out"
    )


def test_the_pin_list_names_the_four_packages_once_each():
    out = sh("engine_pairs").stdout.split()
    assert out == [
        "docker-ce",
        "5:29.*",
        "docker-ce-cli",
        "5:29.*",
        "containerd.io",
        "2.4.*",
        "docker-compose-plugin",
        "5.8.*",
    ]


def test_engine_drift_checks_nothing_under_a_fixture():
    out = sh("ROOT=/tmp; engine_drift; echo rc=$?")
    assert "engine: not checked (PI_ROOT is set)" in out.stdout
    assert "rc=0" in out.stdout


def test_render_prints_the_engine_it_would_install():
    out = run("render", "rbp0")
    assert out.returncode == 0, out.stderr
    for pin in (
        "docker-ce=5:29.*",
        "docker-ce-cli=5:29.*",
        "containerd.io=2.4.*",
        "docker-compose-plugin=5.8.*",
    ):
        assert pin in out.stdout
    assert "/etc/apt/keyrings/docker.asc" in out.stdout


def test_setup_leaves_the_engine_alone_in_a_fixture(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    assert "engine: not touched (PI_ROOT is set)" in out.stdout
    assert not (root / "etc/apt").exists()


def test_every_apt_call_waits_for_the_dpkg_lock():
    """A fresh image starts unattended-upgrades within minutes of its first
    boot, and it holds `/var/lib/dpkg/lock-frontend`. Both Pis of the 2026-12-11
    reflash aborted on it before restic, the backup units and the stack. apt's
    own `DPkg::Lock::Timeout` is the wait, so every call site goes through it."""
    text = SCRIPT.read_text()
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert 'apt-get -o "DPkg::Lock::Timeout=' in text
    for prefix in ("apt-get update", "apt-get install"):
        assert not any(prefix in line for line in code), (
            f"a bare `{prefix}` bypasses the lock wait"
        )


def test_wait_for_resolver_returns_once_the_name_resolves():
    out = sh(
        'sleep(){ :; }; RESOLVER_WAIT=5; n=0; '
        'getent(){ n=$((n + 1)); [ "$n" -ge 2 ]; }; '
        'wait_for_resolver registry-1.docker.io; echo rc=$?'
    )
    assert "rc=0" in out.stdout, out.stdout + out.stderr


def test_wait_for_resolver_gives_up_and_names_the_name():
    out = sh(
        'sleep(){ :; }; RESOLVER_WAIT=3; getent(){ return 2; }; '
        'wait_for_resolver registry-1.docker.io || echo rc=$?'
    )
    assert "did not resolve within 3s" in out.stderr, out.stderr
    assert "rc=1" in out.stdout, out.stdout


def test_setup_waits_for_the_resolver_before_the_stack():
    """`setup` applies netplan and restarts systemd-resolved, then runs
    `docker compose up -d`, which has to resolve registry-1.docker.io. On rbp0
    the pull ran inside that window and the run ended with no stack."""
    setup = SCRIPT.read_text().split("cmd_setup()", 1)[1]
    wait = setup.index('wait_for_resolver "$RESOLVER_PROBE"')
    compose = setup.index("docker compose up -d --remove-orphans")
    assert wait < compose, "the stack starts before name resolution is back"


def test_ipv4_drift_names_a_link_local_only_host():
    """rbp0's first boot of 2026-12-11 came up with a link-local address only:
    systemd-networkd was started in the initramfs, stopped at switch-root, and
    never came back. `verify` names it in one line."""
    out = sh(
        'ip(){ :; }; '
        'ipv4_drift rbp0 || echo rc=$?'
    )
    assert "no global IPv4 address" in out.stdout, out.stdout
    assert "rc=1" in out.stdout, out.stdout


def test_ipv4_drift_accepts_a_global_address():
    out = sh(
        'ip(){ echo "2: eth0    inet 192.168.1.22/24 brd 192.168.1.255 '
        'scope global eth0"; }; ipv4_drift rbp0; echo rc=$?'
    )
    assert "rc=0" in out.stdout, out.stdout


def test_ipv4_drift_names_a_lan_address_a_bridge_would_hide():
    """docker0 carries a global address of its own, so "a global IPv4 exists"
    passes on a host whose LAN address is gone. The host's own address is the
    question."""
    out = sh(
        'ip(){ echo "3: docker0 inet 172.17.0.1/16 brd 172.17.255.255 '
        'scope global docker0"; }; ipv4_drift rbp0 || echo rc=$?'
    )
    assert "should carry 192.168.1.22" in out.stdout, out.stdout
    assert "rc=1" in out.stdout, out.stdout


def test_the_engine_suite_is_read_not_hard_coded():
    text = SCRIPT.read_text()
    assert "/etc/os-release" in text
    for codename in ("resolute", "noble", "jammy"):
        assert codename not in text


def test_verify_says_it_cannot_check_the_engine_in_a_fixture(tmp_path):
    (tmp_path / "home/vronteix/dockers").mkdir(parents=True)
    out = run("verify", "rbp0", root=tmp_path)
    assert "engine: not checked (PI_ROOT is set)" in out.stdout
    assert out.returncode == 1  # the stack is still missing, as before


def test_backup_then_restore_puts_the_stack_back(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    _plant_sync_keys(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    backup = tmp_path / "backup"
    out = run("backup", str(backup), "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    assert (backup / "dockers/pihole.env").exists()
    assert (backup / "dockers/certs/tls-key.pem").exists(), (
        "the panel's TLS key leaves the host only inside the backup"
    )
    assert (backup / "etc/hostname").exists()
    # Neither key half is regenerated by a setup: the pair was exchanged by hand,
    # and a reflash that loses them leaves the standby unable to pull until
    # somebody mints and installs another.
    assert (backup / "wg/etc-wg-sync/id_ed25519").exists()
    assert (backup / "wg/wg-sync/.ssh/authorized_keys").exists()

    (stack / "docker-compose.yml").unlink()
    (root / "etc/hostname").unlink()
    (root / "etc/wg-sync/id_ed25519").unlink()
    (root / "var/lib/wg-sync/.ssh/authorized_keys").unlink()

    out = run("restore", str(backup), "rbp1", root=root)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (stack / "docker-compose.yml").exists()
    key = root / "etc/wg-sync/id_ed25519"
    assert key.read_text().startswith("-----BEGIN OPENSSH PRIVATE KEY-----")
    assert key.stat().st_mode & 0o777 == 0o600
    assert "restrict" in (root / "var/lib/wg-sync/.ssh/authorized_keys").read_text()
    # A restore is a writer too: it takes the apply lock and, once its verify
    # agrees, records the tree the host now matches.
    assert "tree: applied" in out.stdout, out.stdout
    assert "tree=" in (root / "var/lib/hosts-pi/applied-tree").read_text()


def test_the_template_does_not_start_a_second_router():
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    assert "traefik" not in compose["services"], (
        "neither host runs its own Traefik: the cluster's router owns 80/443 for "
        "*.kub.home.ashudev.com, and a copy here served --api.insecure=true with no "
        "certificate store of its own"
    )
    for host in ("rbp0", "rbp1"):
        assert "traefik" not in yaml.safe_load(rendered_compose(host))["services"], host


def test_setup_removes_a_service_the_template_no_longer_declares():
    """`docker compose up -d` starts what the file names and leaves the rest
    running. rbp0's live stack still has the router this template dropped."""
    text = SCRIPT.read_text()
    assert "--remove-orphans" in text


def test_setup_converges_every_service_before_recreating_pihole():
    """`up -d <service>` touches only that service. When a mounted file changed,
    the plain run must still happen first, or an image bump in the same run is
    left running the old container while verify (names and state only) says ok."""
    text = SCRIPT.read_text()
    plain = "docker compose up -d --remove-orphans >/dev/null"
    recreate = "docker compose up -d --force-recreate pihole >/dev/null"
    assert plain in text
    assert recreate in text, "pihole is recreated with a command of its own"
    assert text.index(plain) < text.index(recreate), "the full converge comes first"


def test_setup_rewrites_a_file_that_verify_would_flag(tmp_path):
    """A file missing its final newline: setup must repair it, not bless it.
    Otherwise verify flags it forever and setup's only answer is changed=0."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    _plant_sync_keys(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    placed = stack / "etc-dnsmasq.d/02-my-wildcard-dns.conf"
    placed.write_bytes(placed.read_bytes().rstrip(b"\n"))
    assert run("verify", "rbp1", root=root).returncode == 1

    out = run("setup", "rbp1", root=root)

    assert "changed=1" in out.stdout, out.stdout
    assert run("verify", "rbp1", root=root).returncode == 0


def test_setup_restarts_pihole_when_a_mounted_file_changed():
    """A bind mount is resolved at container start. Writing a config under a
    running pihole leaves the old mount in place, so the change is invisible."""
    text = SCRIPT.read_text()
    assert "--force-recreate pihole" in text
    assert "PI_ROOT is set" in text, "the docker branch stays behind the PI_ROOT guard"


SSHD_DROPIN = "etc/ssh/sshd_config.d/00-homelab.conf"

SSHD_CONFIG_FIXTURE = """\
# This is the sshd server system-wide configuration file.  See
# sshd_config(5) for more information.

Include /etc/ssh/sshd_config.d/*.conf

#PasswordAuthentication yes
PasswordAuthentication no
X11Forwarding yes
"""

SUDOERS_FIXTURE = """\
Defaults	env_reset
root	ALL=(ALL:ALL) ALL
%admin ALL=(ALL) ALL
%sudo	ALL=(ALL:ALL) ALL
@includedir /etc/sudoers.d
%admins ALL=(ALL) NOPASSWD: ALL
"""


def _pi_fixture(root):
    """A Pi as the 2026-11-24 measurement found it: a key in the human account,
    cloud-init's sshd drop-in ahead of the main file's own `no`, the `%admins`
    grant, and cloud-init's grant for the retired `ubuntu` account. The files the
    operator supplies are there too — `pihole.env`, the three certificates and the
    sync key half this host holds — because `setup` refuses without them and
    writes none of them."""
    stack = root / "home/vronteix/dockers"
    stack.mkdir(parents=True)
    (stack / "pihole.env").write_text("FTLCONF_webserver_api_password=x\n")
    (stack / "certs").mkdir()
    (stack / "certs/tls.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    (stack / "certs/tls-key.pem").write_text("-----BEGIN PRIVATE KEY-----\n")
    (stack / "certs/pihole.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    # The modes the runbook's copy leaves behind, written out rather than
    # inherited from the umask: under `umask 077` these four paths are created at
    # 0700/0600 already, `ensure_cert_modes` then has nothing to change and prints
    # none of its `certs:` lines, and the test that reads them passed or failed on
    # the caller's umask instead of on the script.
    (stack / "certs").chmod(0o755)
    for leaf in ("tls.pem", "tls-key.pem", "pihole.pem"):
        (stack / "certs" / leaf).chmod(0o644)
    (root / "home/vronteix/.ssh").mkdir(parents=True)
    (root / "home/vronteix/.ssh/authorized_keys").write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBIltfI3EkKuIHapGzdy1weSV5AiBigks/Pm4zR9Xqd5 valentin@laptop\n"
    )
    (root / "proc").mkdir()
    (root / "proc/mounts").write_text("LABEL=writable / ext4 rw 0 0\n")
    (root / "boot/firmware").mkdir(parents=True)
    (root / "boot/firmware/cmdline.txt").write_text(
        "console=serial0 root=PARTUUID=aaaa-01 rootwait\n"
    )
    (root / "boot/firmware/config.txt").write_text("arm_64bit=1\n")
    (root / "etc/ssh/sshd_config.d").mkdir(parents=True)
    (root / "etc/ssh/sshd_config.d/50-cloud-init.conf").write_text(
        "PasswordAuthentication yes\n"
    )
    (root / "etc/ssh/sshd_config").write_text(SSHD_CONFIG_FIXTURE)
    (root / "etc/sudoers").write_text(SUDOERS_FIXTURE)
    (root / "etc/sudoers.d").mkdir(parents=True)
    (root / "etc/sudoers.d/90-cloud-init-users").write_text(
        "ubuntu ALL=(ALL) NOPASSWD:ALL\n"
    )
    # The two account states `verify` reads as a status and never a value: the
    # human account usable, which is the 2026-12-12 repair, and no line for the
    # automation account, which step 8 creates. A test that wants the locked
    # account `user-data` leaves behind rewrites this field.
    (root / "etc/shadow").write_text(
        "root:*:19000:0:99999:7:::\n"
        "vronteix:$y$j9T$fixture$0:20400:0:99999:7:::\n"
    )
    env_file = root / "etc/restic/edge.env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        "RESTIC_REPOSITORY=s3:https://example.invalid/bucket/edge-rbp0\n"
        "RESTIC_PASSWORD=test\nAWS_ACCESS_KEY_ID=test\nAWS_SECRET_ACCESS_KEY=test\n"
    )
    env_file.chmod(0o600)
    _plant_sync_keys(root)
    # The rate producer's input, present on any host where Pi-hole has run. A
    # fixture that lacked it would make every `verify` name it, which is the
    # finding the missing-database test drives by deleting it.
    _rate_database(stack, [])
    return stack


# The line the authority's `wg-sync` account accepts and nothing else: every
# option `restrict` closes, one forced `cat` of the snapshot, and the standby's
# address. It is operator-written, which is why `verify` reads it back.
SYNC_AUTH_LINE = (
    'restrict,command="/bin/cat /var/lib/wg-easy-sync/wg-easy.db",'
    'from="192.168.1.38" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5 wg-sync@rbp1\n'
)


def _plant_sync_keys(root):
    """Both halves of the pair, where the operator puts them: the private key the
    standby dials with, and the authorized_keys line the authority accepts. `setup`
    refuses without its own half and never writes either; `_pi_fixture` plants both
    so the other tests see a host that is ready, and a test about the drift deletes
    one to see it named."""
    key = root / "etc/wg-sync/id_ed25519"
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    keys = root / "var/lib/wg-sync/.ssh/authorized_keys"
    keys.parent.mkdir(parents=True, exist_ok=True)
    keys.write_text(SYNC_AUTH_LINE)


CONFIG_FILES = (
    ("etc-pihole-updatelists/pihole-updatelists.conf", "pihole-updatelists.conf"),
    ("etc-dnsmasq.d/02-my-wildcard-dns.conf", "02-my-wildcard-dns.conf"),
)


def test_setup_places_the_two_mounted_config_files(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    for relative, template in CONFIG_FILES:
        placed = stack / relative
        assert placed.is_file(), relative
        assert (
            placed.read_text()
            == (REPO / "ansible/playbooks/templates/runners" / template).read_text()
        )


def test_verify_names_each_config_file_that_differs(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    for relative, _ in CONFIG_FILES:
        placed = stack / relative
        kept = placed.read_bytes()
        placed.write_bytes(b"address=/wrong.local/10.0.0.1\n")
        out = run("verify", "rbp1", root=root)
        assert out.returncode == 1
        assert f"DIFFERS {placed}" in out.stdout
        placed.write_bytes(kept)


DAEMON_JSON = REPO / "ansible/playbooks/templates/runners/daemon.json"


def test_setup_places_the_docker_metrics_config(tmp_path):
    """Docker reads only its own daemon.json, so this file is the sole opener of
    :9323. A reflash that skipped it left both edge targets down while the hosts
    were otherwise healthy (2026-12-11)."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    placed = root / "etc/docker/daemon.json"
    assert placed.is_file()
    assert placed.read_text() == DAEMON_JSON.read_text()
    assert "9323" in placed.read_text()


def test_verify_names_a_different_docker_metrics_config(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    placed = root / "etc/docker/daemon.json"
    placed.write_text('{ "metrics-addr" : "127.0.0.1:9323" }\n')

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {placed}" in out.stdout


UPDATELISTS_CONF = (
    REPO / "ansible/playbooks/templates/runners/pihole-updatelists.conf"
)
BLOCKLIST_SET = REPO / "ansible/playbooks/templates/runners/pihole-blocklists.txt"
RAW_PREFIX = "https://raw.githubusercontent.com/vyrtualsynthese/homelab/develop/"


def test_the_updater_names_the_blocklist_set_committed_beside_it():
    """The updater has no way to exclude one adlist, so its BLOCKLISTS_URL names
    this repository's own file. The URL is checked against the tree rather than
    trusted: a path that moved leaves a hand run with a 404 and, because a failed
    list download disables what it used to manage, no blocklists at all."""
    conf = UPDATELISTS_CONF.read_text()
    assert "ADLISTS_URL" not in conf, "the deprecated key is aliased, not read"
    match = re.search(r'^BLOCKLISTS_URL="([^"]+)"', conf, re.MULTILINE)
    assert match, conf
    url = match.group(1)
    assert url.startswith(RAW_PREFIX), url
    assert REPO / url[len(RAW_PREFIX) :] == BLOCKLIST_SET, url
    assert BLOCKLIST_SET.is_file(), url


def test_the_blocklist_set_leaves_out_the_list_that_answers_410():
    """urlhaus's hostfile answers HTTP 410, and firebog's tick list still serves
    it: the adlist stays in gravity.db, every refresh marks it unavailable and
    FTL warns at start (card 866). The pin is what keeps it out."""
    lines = [line.strip() for line in BLOCKLIST_SET.read_text().splitlines()]
    urls = [line for line in lines if line and not line.startswith("#")]
    assert urls, "the set is empty, so gravity would import no blocklist"
    assert all(url.startswith("https://") for url in urls), urls
    assert not any("urlhaus" in url for url in urls), urls


def test_a_directory_in_place_of_a_config_file_is_refused_not_deleted(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    victim = stack / "etc-dnsmasq.d/02-my-wildcard-dns.conf"
    victim.mkdir(parents=True)

    out = run("setup", "rbp1", root=root)

    assert out.returncode == 1
    assert str(victim) in out.stderr
    assert victim.is_dir(), "the script deletes nothing"


def test_restore_keeps_a_boot_line_it_cannot_check(tmp_path):
    """The backup's cmdline.txt names the disk the image was written to. Writing
    it back onto a different disk makes the Pi unbootable, and the machine that
    would fix it is the one that will not start."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    _plant_sync_keys(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    backup = tmp_path / "backup"
    assert run("backup", str(backup), "rbp1", root=root).returncode == 0
    (backup / "boot/cmdline.txt").write_text(
        "console=serial0 root=PARTUUID=bbbb-02 rootwait\n"
    )
    (root / "boot/firmware/cmdline.txt").unlink()
    (root / "boot/firmware/config.txt").unlink()

    out = run("restore", str(backup), "rbp1", root=root)

    assert out.returncode == 0, out.stdout + out.stderr
    assert "PARTUUID" in out.stderr
    assert not (root / "boot/firmware/cmdline.txt").exists()
    assert (root / "boot/firmware/config.txt").exists(), (
        "config.txt carries no disk identity"
    )


def test_verify_does_not_pass_a_stack_that_is_not_up():
    text = SCRIPT.read_text()
    assert "docker compose ps --all" in text, (
        "ps without --all hides a stopped container"
    )
    assert "docker compose config --services" in text, (
        "the declared services are the ones to compare"
    )


SETTINGS_HEADER = "--- /home/vronteix/dockers/pihole.settings\n"
NETPLAN_HEADER = "--- /etc/netplan/50-cloud-init.yaml\n"
UNBOUND_HEADER = "--- /home/vronteix/dockers/unbound.conf\n"


def rendered_section(host, header):
    """One block of `render`'s output, normalised the way write_abs writes it."""
    out = run("render", host)
    assert out.returncode == 0, out.stderr
    assert header in out.stdout, out.stdout
    return out.stdout.split(header, 1)[1].split("\n--- ", 1)[0] + "\n"


def test_both_pis_get_the_same_pihole_settings():
    """On 2026-11-25 the two panels differed in four of 167 settings, because the
    file was hand-kept on each host. One rendered file is what makes that
    impossible: the password is the only thing left in pihole.env."""
    rbp0 = rendered_section("rbp0", SETTINGS_HEADER)
    rbp1 = rendered_section("rbp1", SETTINGS_HEADER)
    assert rbp0 == rbp1, "the two hosts must render byte-identical settings"
    for line in (
        "FTLCONF_dns_upstreams=127.0.0.1#5335",
        "FTLCONF_dns_dnssec=false",
        "FTLCONF_dns_blockTTL=2",
        "FTLCONF_dns_rateLimit_count=10000",
        "FTLCONF_dns_listeningMode=ALL",
        "FTLCONF_dns_revServers=true,192.168.1.0/24,192.168.1.1,local",
    ):
        assert line in rbp0, line
    assert "WEBPASSWORD" not in rbp0, "the password is a secret and is never rendered"
    assert "FTLCONF_webserver_api_password" not in rbp0, (
        "the v6 name of the same secret"
    )
    assert not re.search(r"^PIHOLE_DNS_=", rbp0, re.M), (
        "a v5 key FTL ignores, next to the one it reads"
    )


def test_both_pis_get_the_same_recursor_settings():
    """One recursor per host, and the same bytes on both: the host name never
    appears in it, so nothing about the file can drift between the pair."""
    rbp0 = rendered_section("rbp0", UNBOUND_HEADER)
    rbp1 = rendered_section("rbp1", UNBOUND_HEADER)
    assert rbp0 == rbp1, "the two hosts must render byte-identical recursor settings"
    assert "port: 5335" in rbp0, "Pi-hole owns 53 on the host"
    assert "access-control: 0.0.0.0/0 refuse" in rbp0, (
        "the lock behind the loopback-only publish"
    )
    assert "access-control: 172.30.0.1/32 allow" in rbp0, (
        "the published port arrives from the panel network's gateway"
    )
    assert "172.30.0.0/24 allow" not in rbp0, (
        "wg-easy masquerades a peer to its own panel address, so the whole "
        "subnet allowed would let a VPN peer skip Pi-hole"
    )
    for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"):
        assert f"access-control: {block} refuse" in rbp0, (
            "the image's own allow for this block would outrank a bare 0.0.0.0/0"
        )


def test_the_recursor_is_published_on_loopback_only():
    """The recursor is the one thing that resolves from the root servers now, and
    an open resolver on the LAN is what this must not become. Docker publishes a
    port on every address unless the bind address is written, so it is written."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    unbound = compose["services"]["unbound"]
    assert sorted(unbound["ports"]) == [
        "127.0.0.1:5335:5335/tcp",
        "127.0.0.1:5335:5335/udp",
    ], "a port published without a bind address answers the LAN"
    assert "network_mode" not in unbound, (
        "host networking would put a 0.0.0.0 listener on the LAN"
    )
    assert compose["services"]["pihole"]["depends_on"] == ["unbound"]


def test_the_recursor_runs_without_privilege():
    """It binds 5335, so it needs no capability at all, and it starts as the
    image's unbound account so it never calls setuid either. Pi-hole and
    wg-easy keep NET_ADMIN because they need it; this one does not."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    unbound = compose["services"]["unbound"]
    assert unbound["user"] == "101:102"
    assert unbound["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in unbound["security_opt"]


def test_setup_places_the_recursor_settings(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    _plant_sync_keys(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    assert (stack / "unbound.conf").read_text() == (
        REPO / "ansible/playbooks/templates/runners/unbound.conf"
    ).read_text()
    assert (stack / "unbound.conf").stat().st_mode & 0o777 == 0o644, (
        "the recursor reads it as uid 101, so the mode is set rather than "
        "inherited from the run's umask"
    )
    (stack / "unbound.conf").write_text("server:\n    port: 53\n")
    assert run("verify", "rbp1", root=root).returncode == 1

    (stack / "unbound.conf").write_text(
        (REPO / "ansible/playbooks/templates/runners/unbound.conf").read_text()
    )
    (stack / "unbound.conf").chmod(0o600)
    assert run("verify", "rbp1", root=root).returncode == 1, (
        "a mode the recursor cannot read back is drift, not a detail"
    )


def test_setup_starts_the_recursor_before_repointing_pihole():
    """The recursor is the only resolver in Pi-hole's path. `up -d` returns when
    the container exists, not when unbound has accepted its config, and the full
    stack run recreates pihole when its definition changed — the depends_on that
    named the recursor did that on 2026-12-10 — so the guard has to sit between
    the recursor's own run and the full one, not only before the pihole recreate.
    """
    text = SCRIPT.read_text()
    assert "start of service" in text
    guard = "if ! wait_for_unbound; then"
    assert guard in text
    assert text.index(guard) < text.index(
        "docker compose up -d --force-recreate pihole >/dev/null"
    ), "the guard has to run before pihole is repointed"
    assert text.index("docker compose up -d unbound >/dev/null") < text.index(guard)
    assert text.index(guard) < text.index(
        "docker compose up -d --remove-orphans >/dev/null"
    ), "the full run recreates pihole too, so it comes after the check"


def test_setup_restarts_the_recursor_before_pihole():
    """A rewritten unbound.conf is invisible to a running container, and pihole
    asks the recursor from its first query, so the recursor is recreated first."""
    text = SCRIPT.read_text()
    unbound = "docker compose up -d --force-recreate unbound >/dev/null"
    pihole = "docker compose up -d --force-recreate pihole >/dev/null"
    assert unbound in text
    assert text.index(unbound) < text.index(pihole)


def test_both_pis_resolve_through_pihole():
    """1.1.1.1 answered around the blocklist, and 127.0.0.1 is unreachable from
    inside a container — which is why rbp0's containers queried rbp1 instead."""
    for host in ("rbp0", "rbp1"):
        netplan = yaml.safe_load(rendered_section(host, NETPLAN_HEADER))
        addresses = netplan["network"]["ethernets"]["eth0"]["nameservers"]["addresses"]
        assert addresses == ["192.168.1.22", "192.168.1.38"], addresses
        assert "1.1.1.1" not in addresses
        assert "127.0.0.1" not in addresses


def test_setup_places_the_shared_settings_and_the_resolvers(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    _plant_sync_keys(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    assert (stack / "pihole.settings").read_text() == (
        REPO / "ansible/playbooks/templates/runners/pihole.settings"
    ).read_text()
    netplan = root / "etc/netplan/50-cloud-init.yaml"
    assert netplan.read_text() == rendered_section("rbp1", NETPLAN_HEADER)
    resolved = root / "etc/systemd/resolved.conf.d/90-pihole-resolvers.conf"
    assert resolved.read_text() == rendered_section("rbp1", RESOLVED_HEADER)
    assert run("verify", "rbp1", root=root).returncode == 0


def test_netplan_is_applied_only_on_a_real_host():
    """A live resolver change is not something a fixture run should perform."""
    text = SCRIPT.read_text()
    assert "netplan apply" in text
    apply_line = text.index("netplan apply")
    guard = text.rindex('-z "$ROOT"', 0, apply_line)
    assert guard > text.index("cmd_setup()"), "the apply sits behind the PI_ROOT guard"


def test_the_resolver_list_is_the_two_edge_addresses():
    """The script carries the two addresses because it runs on the host, where
    the inventory is not. The inventory stays the record, so they are compared."""
    netplan = yaml.safe_load(rendered_section("rbp0", NETPLAN_HEADER))
    addresses = netplan["network"]["ethernets"]["eth0"]["nameservers"]["addresses"]
    edge = yaml.safe_load((REPO / "ansible/inventory/hosts.yml").read_text())["all"][
        "children"
    ]["edge"]["hosts"]
    assert addresses == [edge["rbp0"]["ansible_host"], edge["rbp1"]["ansible_host"]]


RESOLVED_HEADER = "--- /etc/systemd/resolved.conf.d/90-pihole-resolvers.conf\n"


def test_resolv_conf_lists_the_piholes_instead_of_the_loopback():
    """With the stub listener on, /etc/resolv.conf is 127.0.0.53, Docker drops
    that entry and falls back to 8.8.8.8 — the blocklist bypassed from inside
    the host that serves it. The drop-in also names no server: netplan does."""
    rbp0 = rendered_section("rbp0", RESOLVED_HEADER)
    rbp1 = rendered_section("rbp1", RESOLVED_HEADER)
    assert rbp0 == rbp1, "one file, no per-host server"
    assert "DNSStubListener=no" in rbp0
    assert "\nDNS=\n" in rbp0, "the nameservers come from netplan"
    assert "192.168.1." not in rbp0, "an address here would be a second record of it"


def test_the_wildcard_file_carries_every_local_override():
    """The overrides also lived in FTLCONF_misc_dnsmasq_lines in each host's
    pihole.env, which settings now clears. Dropping one here would stop it
    resolving on the LAN, and `ashudev.com` only ever worked through that
    duplicate. The old `address=/.ashudev.com/` wildcard is deliberately gone:
    it also sent public names such as `ci.ashudev.com` to `.46` on the LAN."""
    out = run("render", "rbp0")
    assert out.returncode == 0, out.stderr
    block = out.stdout.split(
        "--- /home/vronteix/dockers/etc-dnsmasq.d/02-my-wildcard-dns.conf\n", 1
    )[1]
    block = block.split("\n--- ", 1)[0]
    active = [line for line in block.splitlines() if line and not line.startswith("#")]
    assert not any(line.startswith("address=/.ashudev.com/") for line in active)
    for line in (
        "address=/livebox.local/192.168.1.1",
        "address=/kub.local/192.168.1.46",
        "address=/rbp0.local/192.168.1.22",
        "address=/rbp1.local/192.168.1.38",
        "address=/kub.home.ashudev.com/192.168.1.46",
        "host-record=ashudev.com,192.168.1.46",
        "host-record=www.ashudev.com,192.168.1.46",
        "host-record=dashy.ashudev.com,192.168.1.46",
    ):
        assert line in block, line


def test_setup_makes_the_vpn_database_unreadable_to_other_local_users(tmp_path):
    """A fresh container writes config/wg-easy.db 0644, and the file holds every
    peer's private key and the panel's password hash. Both Pis were narrowed by
    hand on 2026-11-26; a reflash, or a config directory the stack recreated,
    brings the readable copy back, so setup does it now."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    (stack / "config").mkdir()
    database = stack / "config/wg-easy.db"
    database.write_bytes(b"SQLite format 3\x00")
    database.chmod(0o644)

    out = run("setup", "rbp1", root=root)

    assert out.returncode == 0, out.stderr
    mode = database.stat().st_mode & 0o777
    assert mode == 0o600, oct(mode)
    assert f"wg-easy: {database} mode 644 -> 600" in out.stdout


def test_the_vpn_database_mode_is_narrowed_once_then_left_alone(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    (stack / "config").mkdir()
    database = stack / "config/wg-easy.db"
    database.write_bytes(b"SQLite format 3\x00")
    database.chmod(0o644)
    assert run("setup", "rbp1", root=root).returncode == 0

    second = run("setup", "rbp1", root=root)

    assert second.returncode == 0, second.stderr
    assert "changed=0" in second.stdout


def test_verify_names_a_readable_vpn_database(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    (stack / "config").mkdir()
    database = stack / "config/wg-easy.db"
    database.write_bytes(b"SQLite format 3\x00")
    assert run("setup", "rbp1", root=root).returncode == 0
    assert database.stat().st_mode & 0o777 == 0o600

    database.chmod(0o644)
    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {database} mode 644, expected 600" in out.stdout


def test_setup_does_not_invent_the_vpn_database_in_a_fixture(tmp_path):
    """The file is the container's; setup narrows the mode of what the panel
    wrote, and a host without a database is not one it can finish for it."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    assert not (stack / "config/wg-easy.db").exists()


def test_setup_hands_the_pihole_leaf_to_the_panel_account(tmp_path):
    """Pi-hole's web server drops to the image's `pihole` user and reads the
    certificate as that account. Copied as the runbook says — 0600 root:root in
    a 0700 directory — it is unreadable, and FTL then refuses to start its web
    server at all rather than fall back to a self-signed pair: both panels went
    dark on 2026-11-26. setup hands the directory and the leaf to the account the
    stack runs as, and says so."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    certs = stack / "certs"
    pem = certs / "pihole.pem"
    owner = (root / "home/vronteix").stat()

    out = run("setup", "rbp1", root=root)

    assert out.returncode == 0, out.stderr
    assert certs.stat().st_mode & 0o777 == 0o700
    assert certs.stat().st_uid == owner.st_uid
    assert pem.stat().st_mode & 0o777 == 0o600
    assert pem.stat().st_uid == owner.st_uid
    assert f"certs: {certs}" in out.stdout
    assert f"certs: {pem}" in out.stdout


def test_setup_leaves_the_vpn_key_root_only_beside_the_leaf(tmp_path):
    """The Caddy key shares the directory, so widening the directory for the
    panel must not widen the file: the VPN panel's private key stays for the
    account that runs Caddy and nobody else."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    key = stack / "certs/tls-key.pem"

    assert run("setup", "rbp1", root=root).returncode == 0

    assert key.stat().st_mode & 0o777 == 0o600
    second = run("setup", "rbp1", root=root)

    assert second.returncode == 0, second.stderr
    assert "certs:" not in second.stdout
    assert "changed=0" in second.stdout


def test_verify_names_a_leaf_the_panel_cannot_read(tmp_path):
    """An unreadable leaf is a panel that will not answer on 443, and nothing in
    the rendered files shows it."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    pem = stack / "certs/pihole.pem"
    assert run("setup", "rbp1", root=root).returncode == 0

    pem.chmod(0o640)
    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {pem} mode 640, expected 600" in out.stdout


def test_verify_names_a_vpn_key_another_account_can_read(tmp_path):
    """The mode is the whole protection on that file: the directory is 0700 and
    owned by the stack account, so a wider file mode hands the key to it."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    key = stack / "certs/tls-key.pem"
    assert run("setup", "rbp1", root=root).returncode == 0

    key.chmod(0o640)
    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {key} mode 640 lets another account read the VPN key" in out.stdout


def test_the_netplan_file_is_not_world_readable(tmp_path):
    """netplan prints 'Permissions ... are too open' on every apply, and the file
    describes the host's addresses, so setup narrows it."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0

    mode = (root / "etc/netplan/50-cloud-init.yaml").stat().st_mode & 0o777

    assert mode == 0o600, oct(mode)


def test_every_setup_flag_is_initialised():
    """The script runs under `set -u`, so a flag used in the branch a fixture
    never reaches crashes a real host halfway through a rollout — which is how
    `resolver_changed` reached rbp1 once."""
    text = SCRIPT.read_text()
    setup = text[text.index("cmd_setup()") :]
    local = next(
        line for line in setup.splitlines() if line.strip().startswith("local host=")
    )
    used = {
        word.strip('"$')
        for word in text.split()
        if word.strip('"$').endswith("_changed")
    }
    for flag in sorted(used):
        assert f"{flag}=0" in local, flag
    assert "--force-recreate wg-easy caddy fluent-bit" in text


def test_the_shared_settings_turn_on_the_dnsmasq_include():
    """Pi-hole v6 defaults misc.etc_dnsmasq_d to false, so the address= file was
    dead on both hosts — the overrides only worked through the env copy that
    settings now clears. Measured on rbp1: with the key, the overrides resolve again."""
    settings = rendered_section("rbp0", SETTINGS_HEADER)

    assert "FTLCONF_misc_etc_dnsmasq_d=true" in settings
    assert "\nFTLCONF_misc_dnsmasq_lines=\n" in settings


def test_the_shared_settings_keep_the_default_api_session_allowance():
    """16 is the panel's default. It was 64 while the parity check leaked a seat
    per run; the check now closes its own with `DELETE /api/auth`. The key stays
    written out because an environment variable cannot unset one, so a host that
    carried 64 in its pihole.toml would keep it if the line were only deleted."""
    settings = rendered_section("rbp0", SETTINGS_HEADER)

    assert "FTLCONF_webserver_api_max_sessions=16" in settings
    assert "FTLCONF_webserver_api_max_sessions=64" not in settings


def test_the_shared_settings_declare_the_panel_settings_env_can_carry():
    """Both panels carried these five and no file did, so a reflash lost them and
    `hack/check_pihole_parity.py` named them as drift git cannot reproduce.

    The two `FTLCONF_MAX*` lines were the v5 names: v6 has no key for either, so
    they set nothing while `database.maxDBdays` and `database.network.expire`
    stayed 30 in each host's `pihole.toml`. `eth0` is the container's only LAN
    interface, and `/macvendor.db` is the file the image carries — the FTL
    default `/etc/pihole/macvendor.db` does not exist on either host (measured
    2026-12-10 with `docker exec pihole ls`)."""
    settings = (
        REPO / "ansible/playbooks/templates/runners/pihole.settings"
    ).read_text().splitlines()

    for line in (
        "FTLCONF_database_maxDBdays=30",
        "FTLCONF_database_network_expire=30",
        "FTLCONF_dns_interface=eth0",
        "FTLCONF_dns_reply_host_force4=true",
        "FTLCONF_files_macvendor=/macvendor.db",
    ):
        assert line in settings, line
    assert not [line for line in settings if line.startswith("FTLCONF_MAX")]


def test_the_panel_closes_plain_http():
    """80 served the login and the session cookie in clear text over the LAN.
    Serving only the secure 443 is fail-closed: with `s` and no `o`, an
    unreadable leaf stops the web server rather than falling back to plaintext,
    which is the failure the 0600 root:root leaf caused on 2026-11-26."""
    settings = (
        REPO / "ansible/playbooks/templates/runners/pihole.settings"
    ).read_text()
    ports = [
        line
        for line in settings.splitlines()
        if line.startswith("FTLCONF_webserver_port=")
    ]
    assert ports == ["FTLCONF_webserver_port=443s"], ports


def test_the_panel_acl_names_the_lan_the_tunnel_and_the_panel_network():
    """A non-empty `webserver.acl` denies by default, so every allowed source has
    to be listed and none may drift from the subnets the firewall opens. The
    exporter and the parity check arrive from the LAN; a VPN peer's traffic is
    masqueraded to its container address on the panel network before it leaves,
    so `vpn_cidrs` alone would lock the remote admin out behind an ACL that
    reads complete."""
    inventory = yaml.safe_load((REPO / "ansible/inventory/hosts.yml").read_text())[
        "all"
    ]["children"]
    cluster = [spec["ansible_host"] for spec in inventory["cluster"]["hosts"].values()]
    lan = re.sub(r"\.\d+$", ".0/24", cluster[0])
    edge = yaml.safe_load((REPO / "ansible/inventory/group_vars/edge.yml").read_text())
    wanted = [lan, *edge["vpn_cidrs"], *edge["panel_cidrs"], "127.0.0.1/32"]
    expected = ",".join(f"+{cidr}" for cidr in wanted)
    settings = (
        REPO / "ansible/playbooks/templates/runners/pihole.settings"
    ).read_text()
    assert f"FTLCONF_webserver_acl={expected}" in settings.splitlines()


def _panel_acl_networks():
    """The subnets `webserver.acl` allows (`+`), as networks. A `-` entry is a
    deny; none is written today, and an empty ACL allows everything."""
    settings = (
        REPO / "ansible/playbooks/templates/runners/pihole.settings"
    ).read_text()
    line = next(
        entry
        for entry in settings.splitlines()
        if entry.startswith("FTLCONF_webserver_acl=")
    )
    return {
        ipaddress.ip_network(entry.lstrip("+"))
        for entry in line.split("=", 1)[1].split(",")
        if entry.startswith("+")
    }


def _edge_firewall_networks_on_443(record):
    """The source networks a record admits on 443: the YAML record with each
    named source set resolved (`roles/firewall/tasks/resolve.yml`), or the
    rendered `hosts-pi.sh` rule table with the same sets already expanded."""
    if record == "yaml":
        rules = yaml.safe_load(
            (REPO / "ansible/roles/firewall/vars/main.yml").read_text()
        )["firewall_rules_edge"]
        inventory = yaml.safe_load(
            (REPO / "ansible/inventory/hosts.yml").read_text()
        )["all"]["children"]
        cluster = [
            spec["ansible_host"] for spec in inventory["cluster"]["hosts"].values()
        ]
        lan = re.sub(r"\.\d+$", ".0/24", cluster[0])
        edge = yaml.safe_load(
            (REPO / "ansible/inventory/group_vars/edge.yml").read_text()
        )
        sources = {
            "lan": [lan],
            "vpn": edge["vpn_cidrs"],
            "panel": edge["panel_cidrs"],
            "nodes": cluster,
        }
        cidrs = {
            cidr
            for rule in rules
            if rule.get("port") == 443 and rule["proto"] == "tcp"
            for cidr in sources[rule["source"]]
        }
    else:  # the Pi's own rule table, read back from `render`
        cidrs = {
            line.split("from ", 1)[1].split(" ", 1)[0]
            for line in firewall_commands()
            if " to any port 443 " in line
        }
    return {ipaddress.ip_network(cidr) for cidr in cidrs}


def test_the_panel_acl_and_the_edge_firewall_admit_the_same_sources_on_443():
    """Two gates guard one door, and before this check nothing compared them:
    #868 added `+172.30.0.0/24` to the panel's ACL while ufw still dropped it,
    and two reviews caught the gap by hand. Every subnet the ACL allows has to
    be opened by an edge 443 rule, every 443 source has to be inside an ACL
    entry, and the YAML record and the reflashed Pi's rule table have to agree —
    a change to any one of the three alone now fails the suite.

    Loopback is the one entry with no ufw rule on purpose: ufw accepts `lo`
    before its INPUT rules, so `127.0.0.1/32` is outside the firewall's remit.
    It is dropped from the comparison by name, not by accident."""
    loopback = ipaddress.ip_network("127.0.0.0/8")
    acl = _panel_acl_networks()
    record = _edge_firewall_networks_on_443("yaml")
    rendered = _edge_firewall_networks_on_443("script")

    needs_firewall = {network for network in acl if not network.subnet_of(loopback)}
    for network in sorted(needs_firewall):
        assert any(
            network.subnet_of(open_net) for open_net in record
        ), f"{network} is in the panel ACL but no 443 ufw rule admits it: ufw drops it"
    for network in sorted(record):
        assert any(
            network.subnet_of(acl_net) for acl_net in acl
        ), f"443 is open from {network}, which the panel ACL does not admit"
    assert record == rendered, (
        "the firewall record and the reflashed Pi's rule table disagree on 443: "
        f"{sorted(map(str, record))} != {sorted(map(str, rendered))}"
    )


# ---------------------------------------------------------------------------------------------
# SSH and sudo: the two settings the layer owns on the cluster nodes and the Pis did not have.
# Measured on 2026-11-24 and again on 2026-11-26: `sshd -T` answered
# `passwordauthentication yes` on both Pis and /etc/sudoers carried the grant.
# ---------------------------------------------------------------------------------------------

ADMINS_GRANT = "%admins ALL=(ALL) NOPASSWD: ALL"
SSHD_HEADER = "--- /etc/ssh/sshd_config.d/00-homelab.conf\n"


def test_setup_closes_password_logins_with_a_dropin_that_sorts_first(tmp_path):
    """The main file already said `no`; cloud-init's own drop-in sorts first and
    wins, because sshd takes the first value it reads."""
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    dropin = root / SSHD_DROPIN
    assert dropin.is_file()
    assert "PasswordAuthentication no" in dropin.read_text()
    assert dropin.read_text() == rendered_section("rbp1", SSHD_HEADER)
    mode = dropin.stat().st_mode & 0o777
    assert mode == 0o644, oct(mode)


def test_setup_leaves_cloud_inits_sshd_dropin_alone(tmp_path):
    """It is cloud-init's file, and a later boot may rewrite it. Ours sorts ahead
    of it instead, which is what makes `no` the answer."""
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    assert (root / "etc/ssh/sshd_config.d/50-cloud-init.conf").read_text() == (
        "PasswordAuthentication yes\n"
    )


def test_setup_closes_password_logins_and_x11_in_the_main_file(tmp_path):
    """The drop-in is the one that wins; the main file is written as well so the
    two records agree and a run that loses the drop-in is not a silent reopening."""
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    text = (root / "etc/ssh/sshd_config").read_text()
    assert "\nPasswordAuthentication no\n" in text
    assert "\nX11Forwarding no\n" in text
    assert "#PasswordAuthentication yes" in text, (
        "a commented example is not a directive"
    )


def test_setup_refuses_to_close_password_logins_without_a_key(tmp_path):
    """Taking the password away from a host with no key is a lockout, and the
    machine that would fix it is the one nobody can log in to."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    (root / "home/vronteix/.ssh/authorized_keys").write_text("")

    out = run("setup", "rbp1", root=root)

    assert out.returncode == 1
    assert "authorized_keys" in out.stderr
    assert not (root / SSHD_DROPIN).exists(), "the guard runs before the change"


def test_verify_names_password_auth_still_on(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    (root / "etc/ssh/sshd_config.d/50-cloud-init.conf").write_text(
        "PasswordAuthentication yes\n"
    )
    (root / "etc/ssh/sshd_config").write_text(
        SSHD_CONFIG_FIXTURE.replace(
            "PasswordAuthentication no", "PasswordAuthentication yes"
        )
    )

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert "PasswordAuthentication" in out.stdout


def test_setup_removes_the_admins_passwordless_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    assert ADMINS_GRANT not in (root / "etc/sudoers").read_text()


def test_setup_leaves_the_rest_of_sudoers_alone(tmp_path):
    """%sudo stays as it ships: the human account keeps a password on sudo."""
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    text = (root / "etc/sudoers").read_text()
    assert "%sudo\tALL=(ALL:ALL) ALL" in text
    assert "root\tALL=(ALL:ALL) ALL" in text
    assert "@includedir /etc/sudoers.d" in text
    assert (root / "etc/sudoers").stat().st_mode & 0o777 == 0o440


def test_setup_removes_cloud_inits_sudoers_grant(tmp_path):
    """It names the `ubuntu` account the image's rename retired, so the next
    account to take that name is root without a password."""
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0

    assert not (root / "etc/sudoers.d/90-cloud-init-users").exists()


def test_verify_names_the_admins_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    sudoers = root / "etc/sudoers"
    sudoers.chmod(0o640)
    sudoers.write_text(SUDOERS_FIXTURE)

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert "admins" in out.stdout


def test_verify_names_a_locked_human_password(tmp_path):
    """The 2026-12-12 finding: both Pis carried `L` from the 2026-07-27 reflash
    while every other line passed, so `sudo` asked for a password no vault value
    satisfied. `user-data` sets `lock_passwd: true` on purpose, and this line is
    what says the host was never given the vault's value."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    shadow = root / "etc/shadow"
    shadow.write_text(
        shadow.read_text().replace("vronteix:$y$j9T$fixture$0:", "vronteix:!$y$j9T$fixture$0:")
    )

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert "DIFFERS the vronteix account has no usable password" in out.stdout, out.stdout
    assert "passwd -S says L" in out.stdout
    assert "sudo passwd vronteix" in out.stdout, "the fix is named, not just the difference"


def test_verify_names_an_automation_account_that_can_type_a_password(tmp_path):
    """The automation account is key-only with a NOPASSWD grant, so a usable
    password is a second credential nobody declared: the opposite of the human
    account, and the reason the two checks cannot share one rule."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    with open(root / "etc/shadow", "a") as shadow:
        shadow.write("ansible:$y$j9T$fixture$0:20400:0:99999:7:::\n")

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert "DIFFERS the ansible account has a usable password" in out.stdout, out.stdout
    assert "sudo passwd -l ansible" in out.stdout


def test_verify_accepts_the_locked_automation_account(tmp_path):
    """`roles/automation` creates it with `password_lock: true`, so `L` is the
    state both writers leave: a run that named it would report the fleet's own
    configuration as drift."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    with open(root / "etc/shadow", "a") as shadow:
        shadow.write("ansible:!$y$j9T$fixture$0:20400:0:99999:7:::\n")

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 0, out.stdout
    assert "ansible" not in out.stdout


def test_verify_names_a_missing_human_account_line(tmp_path):
    """A tree with no line for the account has no status to read, and saying so
    is not the same as saying the password is locked."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    shadow = root / "etc/shadow"
    shadow.write_text(
        "\n".join(
            line for line in shadow.read_text().splitlines() if not line.startswith("vronteix:")
        )
        + "\n"
    )

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert "no vronteix line in /etc/shadow" in out.stdout, out.stdout


def test_verify_reads_the_first_shadow_line_like_the_host_does(tmp_path):
    """`passwd -S` reads what getspnam answers: the first line for a name. A file
    with a second line for the same account is malformed, and reading it instead
    of the first would report a state the host does not have."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    with open(root / "etc/shadow", "a") as shadow:
        shadow.write("vronteix:!$y$j9T$fixture$0:20400:0:99999:7:::\n")

    out = run("verify", "rbp1", root=root)

    assert out.returncode == 0, out.stdout
    assert "vronteix account has no usable password" not in out.stdout


def test_the_sudoers_edit_is_validated_with_visudo():
    """A broken sudoers takes every account's sudo away at once, including the
    run that is writing it."""
    text = SCRIPT.read_text()
    assert "visudo -cf" in text
    edit = text.index("visudo -cf")
    assert text.rindex('-z "$ROOT"', 0, edit) > text.index("ensure_sudo_policy"), (
        "the validation sits behind the PI_ROOT guard, on a real host"
    )


def test_setup_reloads_sshd_only_on_a_real_host():
    text = SCRIPT.read_text()
    assert "systemctl reload ssh" in text
    reload = text.index("systemctl reload ssh")
    assert text.rindex('-z "$ROOT"', 0, reload) > text.index("ensure_sshd_policy")


def test_render_prints_the_ssh_and_sudo_state():
    out = run("render", "rbp0")
    assert out.returncode == 0, out.stderr
    assert SSHD_HEADER in out.stdout
    assert "PasswordAuthentication no" in out.stdout
    assert "X11Forwarding no" in out.stdout
    assert ADMINS_GRANT in out.stdout, "render names the line setup removes"


def test_the_pi_and_the_ansible_layer_write_the_same_ssh_policy():
    """The two records must not drift: the Pis cannot be reached by the layer, so
    a change to one alone leaves half the fleet on the other. The whole rendered
    file is compared, because `hosts-pi.sh verify` compares it byte for byte:
    a header that differs reports DIFFERS after a clean `site.yml` run."""
    variables = yaml.safe_load(
        (REPO / "ansible/inventory/group_vars/all.yml").read_text()
    )
    assert variables["sshd_password_auth"] is False, "the role is written to say no"
    tasks = yaml.safe_load(
        (REPO / "ansible/roles/accounts/tasks/main.yml").read_text()
    )
    content = next(
        task["ansible.builtin.copy"]["content"]
        for task in tasks
        if task.get("ansible.builtin.copy", {}).get("dest")
        == "/etc/ssh/sshd_config.d/00-homelab.conf"
    )
    role = content.replace(
        "{{ sshd_password_auth | ternary('yes', 'no') }}",
        "yes" if variables["sshd_password_auth"] else "no",
    )
    assert "{{" not in role, "the test knows every Jinja expression the role uses"
    assert rendered_section("rbp0", SSHD_HEADER) == role


def test_the_pi_and_the_ansible_layer_remove_the_same_grant():
    role = (REPO / "ansible/roles/accounts/tasks/main.yml").read_text()
    assert f"line: '{ADMINS_GRANT}'" in role
    assert ADMINS_GRANT in SCRIPT.read_text()


FIREWALL_HEADER = "--- ufw (the host firewall, enabled by setup on a real host)\n"


def firewall_commands(host="rbp0"):
    """The rules `render` prints, in the order `ufw show added` keeps them."""
    block = rendered_section(host, FIREWALL_HEADER)
    return [line for line in block.splitlines() if line.startswith("ufw ")]


def expected_firewall_commands(host="rbp0"):
    """The edge rule set resolved the way `roles/firewall/tasks/resolve.yml`
    resolves it: one rule per address, in inventory order."""
    rules = yaml.safe_load((REPO / "ansible/roles/firewall/vars/main.yml").read_text())[
        "firewall_rules_edge"
    ]
    inventory = yaml.safe_load((REPO / "ansible/inventory/hosts.yml").read_text())[
        "all"
    ]["children"]
    cluster = [spec["ansible_host"] for spec in inventory["cluster"]["hosts"].values()]
    lan = re.sub(r"\.\d+$", ".0/24", cluster[0])
    edge = yaml.safe_load((REPO / "ansible/inventory/group_vars/edge.yml").read_text())
    hosts = {
        name: spec["ansible_host"] for name, spec in inventory["edge"]["hosts"].items()
    }
    peer = [address for name, address in hosts.items() if name != host]
    sources = {
        "lan": [lan],
        "nodes": cluster,
        "vpn": edge["vpn_cidrs"],
        "panel": edge["panel_cidrs"],
        "peer": peer,
    }
    return [
        f"ufw allow from {address} to any port {rule['port']} "
        f"proto {rule['proto']} comment '{rule['comment']}'"
        if "port" in rule
        else f"ufw allow from {address} "
        f"proto {rule['proto']} comment '{rule['comment']}'"
        for rule in rules
        for address in sources[rule["source"]]
    ]


def test_the_pi_and_the_ansible_layer_allow_the_same_ports():
    """The Pis cannot be reached by the layer, so `hosts-pi.sh` carries the rule
    set and the role keeps the record. A change to one alone leaves half the
    fleet on the other, which is the state both hosts were in before this."""
    for host in ("rbp0", "rbp1"):
        assert firewall_commands(host) == expected_firewall_commands(host), host


VRRP_LINE = "ufw allow from %s proto vrrp comment 'VRRP advertisements from the other edge host'"


def test_the_vrrp_rule_names_a_protocol_not_a_port():
    """VRRP is IP protocol 112. `port 112 proto udp` matches nothing, the default
    deny drops every advertisement, and both hosts claim the address."""
    block = rendered_section("rbp0", FIREWALL_HEADER)
    assert VRRP_LINE % "192.168.1.38" in block, block
    assert "192.168.1.22 proto vrrp" not in block, block
    assert "112/udp" not in block, block
    assert VRRP_LINE % "192.168.1.22" in rendered_section("rbp1", FIREWALL_HEADER)


def test_the_vrrp_rule_is_declared_without_a_port():
    rules = yaml.safe_load((REPO / "ansible/roles/firewall/vars/main.yml").read_text())[
        "firewall_rules_edge"
    ]
    vrrp = [rule for rule in rules if rule["proto"] == "vrrp"]
    assert len(vrrp) == 1
    assert "port" not in vrrp[0]
    assert vrrp[0]["source"] == "peer"


def test_the_peer_source_refuses_a_run_that_names_no_host():
    """`peer` is the *other* edge Pi, so it needs a host it can resolve. Both an
    empty `FIREWALL_HOST` and one `check_host` refuses used to resolve to
    nothing, and the row then rendered `ufw allow from  proto vrrp`, a rule that
    names no source and so admits every one. The set fails instead, and no rule
    reaches the output."""
    for host, code, named in (("", 1, "FIREWALL_HOST"), ("rbp2", 2, "rbp2")):
        env = dict(os.environ, FIREWALL_HOST=host)

        out = subprocess.run(
            ["bash", "-c", f'source "{SCRIPT}"; firewall_source_addresses peer'],
            capture_output=True,
            text=True,
            env=env,
        )
        assert out.returncode == code, (host, out.stdout)
        assert named in out.stderr, (host, out.stderr)
        assert out.stdout == "", (host, out.stdout)

        out = subprocess.run(
            ["bash", "-c", f'source "{SCRIPT}"; desired_firewall_commands'],
            capture_output=True,
            text=True,
            env=env,
        )
        assert out.returncode != 0, (host, out.stdout)
        assert "ufw " not in out.stdout, (host, out.stdout)
        assert "proto vrrp" not in out.stdout, (host, out.stdout)


def test_the_edge_rule_set_opens_piholes_https_port():
    """Pi-hole's panel runs with network_mode: host, so its 443 reaches ufw's
    INPUT and a default deny takes it off the LAN — and the parity check with it.
    A published container port (caddy's 8443) would bypass INPUT instead."""
    rules = yaml.safe_load((REPO / "ansible/roles/firewall/vars/main.yml").read_text())[
        "firewall_rules_edge"
    ]
    https = {
        (rule["source"], rule["proto"]) for rule in rules if rule.get("port") == 443
    }
    assert https == {("lan", "tcp"), ("vpn", "tcp"), ("panel", "tcp")}


def test_the_edge_rule_set_no_longer_opens_piholes_http_port():
    """The panel answers on 443 only, so a rule opening 80 filters nothing and
    reads as protection the host does not have. 443 stays: Pi-hole is
    host-network, so unlike a published port it reaches INPUT and needs it."""
    rules = yaml.safe_load((REPO / "ansible/roles/firewall/vars/main.yml").read_text())[
        "firewall_rules_edge"
    ]
    ports = {rule.get("port") for rule in rules}
    assert 80 not in ports
    assert 443 in ports


def test_the_edge_rule_set_admits_dns_from_the_panel_network():
    """wg-easy masquerades a peer's traffic to its own address on the compose
    network, so ufw sees 172.30.0.2 and the tunnel rules match nothing. Without
    the panel pair a connected peer has no resolver at all — measured on rbp0 on
    2026-11-27, where the query was dropped with `SRC=172.30.0.2 DPT=53`."""
    rules = yaml.safe_load((REPO / "ansible/roles/firewall/vars/main.yml").read_text())[
        "firewall_rules_edge"
    ]
    dns = {(rule["source"], rule["proto"]) for rule in rules if rule.get("port") == 53}
    assert dns == {
        ("lan", "tcp"),
        ("lan", "udp"),
        ("vpn", "tcp"),
        ("vpn", "udp"),
        ("panel", "tcp"),
        ("panel", "udp"),
    }


def test_render_names_the_published_ports_ufw_never_sees():
    """A rule that filters nothing reads as protection, so the ports Docker
    DNATs are named next to the ones ufw does filter. The SMART exporter left
    that list on 2026-12-10: it runs on the host network, so 9902 is a real ufw
    rule now, not a published port."""
    block = rendered_section("rbp0", FIREWALL_HEADER)
    for port in ("51821/udp", "8443/tcp"):
        assert port in block, port
    assert "9902/tcp (smartctl-exporter) are published" not in block
    assert "9902/tcp (smartctl-exporter) is on the host network" in block
    assert "to any port 9902 proto tcp comment 'the SMART exporter, scraped by a pod that egresses as its node'" in block


def test_setup_leaves_the_firewall_alone_under_a_fixture(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    assert "firewall: not applied (PI_ROOT is set)" in out.stdout


def test_verify_says_it_cannot_check_the_firewall_under_a_fixture(tmp_path):
    (tmp_path / "home/vronteix/dockers").mkdir(parents=True)
    out = run("verify", "rbp0", root=tmp_path)
    assert "firewall: not checked (PI_ROOT is set)" in out.stdout
    assert out.returncode == 1  # the stack is still missing, as before


def test_setup_adds_every_rule_before_it_enables_the_firewall():
    """Enabling first is how a run loses its own SSH session: default deny lands
    before the rule that allows 22 from the LAN."""
    text = SCRIPT.read_text()
    body = text[text.index("ensure_firewall()") :]
    assert body.index("ufw allow from") < body.index("ufw --force enable")
    assert body.index("ufw default deny incoming") < body.index("ufw --force enable")
    assert "ufw default allow routed" in body, (
        "without allowed routing the containers lose their egress"
    )


def test_the_sync_account_is_created_into_the_group_the_snapshot_step_makes():
    """`ensure_snapshot` runs first and makes `wg-sync`, so the account step may
    not ask `useradd` to make it again: useradd answers "group wg-sync exists - if
    you want to add this user to that group, use -g" and exits 1, and `set -e`
    ends the run there. It did on rbp1 on 2026-12-02, after keepalived and the
    snapshot timer had landed and before the key and the sync timer did."""
    text = SCRIPT.read_text()
    body = text[text.index("ensure_sync_account()") :]
    body = body[: body.index("\n}\n") + 3]
    assert "groupadd --system wg-sync" in body, "the group may be missing on a host that never ran snapshot"
    assert "useradd --system --gid wg-sync" in body, body
    assert "--create-home" in body and "$WG_SYNC_ACCOUNT_HOME" in body, body


UFW_STUB = """#!/bin/bash
# The three calls ensure_firewall makes, with the state they change.
case "$1" in
  show)
    if [ -s "$UFW_STATE/added" ]; then
      echo "Added user rules (see 'ufw status' for running firewall):"
      cat "$UFW_STATE/added"
    fi
    ;;
  status)
    if [ -f "$UFW_STATE/active" ]; then
      echo "Status: active"
      echo "Default: deny (incoming), allow (outgoing), allow (routed)"
    else
      echo "Status: inactive"
    fi
    ;;
  allow)
    if [ "$4" = "to" ]; then
      printf "ufw allow from %s to any port %s proto %s comment '%s'\\n" \\
        "$3" "$7" "$9" "${11}" >> "$UFW_STATE/added"
    else
      printf "ufw allow from %s proto %s comment '%s'\\n" \\
        "$3" "$5" "$7" >> "$UFW_STATE/added"
    fi
    ;;
  default)
    printf '%s\\n' "$2 $3" >> "$UFW_STATE/defaults"
    ;;
  --force)
    touch "$UFW_STATE/active"
    ;;
esac
"""


def test_ensure_firewall_applies_every_rule_and_is_idempotent(tmp_path):
    """The apply path cannot run in a fixture, so it is driven against a stub:
    every declared rule reaches ufw once, the defaults and the enable land after
    them, and a second run changes nothing."""
    state = tmp_path / "state"
    state.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "ufw"
    stub.write_text(UFW_STUB)
    stub.chmod(0o755)
    env = dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        UFW_STATE=str(state),
        SSH_CLIENT="",
        FIREWALL_HOST="rbp0",
        # Both pinned so the run does not depend on the ufw of the machine the
        # tests run on, nor on a before.rules that machine may not have.
        PI_UFW_PROTOCOLS="tcp udp ipv6 esp ah igmp gre vrrp",
        PI_UFW_BEFORE_RULES=str(tmp_path / "before.rules"),
    )
    code = (
        f'source "{SCRIPT}"; ROOT=""; CHANGED=0; '
        "ensure_firewall >/dev/null; echo first=$CHANGED; "
        "CHANGED=0; ensure_firewall >/dev/null; echo second=$CHANGED"
    )
    out = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=env)

    assert out.returncode == 0, out.stderr
    assert "first=25" in out.stdout, out.stdout  # 23 rules, the defaults, the enable
    assert "second=0" in out.stdout, out.stdout
    assert sorted((state / "added").read_text().splitlines()) == sorted(
        firewall_commands()
    )
    assert (state / "defaults").read_text().splitlines() == [
        "deny incoming",
        "allow routed",
    ]
    assert (state / "active").exists()


BEFORE_RULES_SKELETON = """\
*filter
:ufw-before-input - [0:0]
:ufw-not-local - [0:0]
-A ufw-before-input -i lo -j ACCEPT
-A ufw-before-input -m conntrack --ctstate INVALID -j DROP
-A ufw-before-input -j ufw-not-local
COMMIT
# don't delete the 'COMMIT' line or these rules won't be processed
"""


def ufw_stub_env(tmp_path, protocols, host="rbp1"):
    """The stub `ufw` and the two pinned facts, so a run of ensure_firewall needs
    neither root nor the machine's own ufw: `protocols` is the name list the
    build under test carries, and `before_rules` is a file it may write."""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "ufw"
    stub.write_text(UFW_STUB)
    stub.chmod(0o755)
    before_rules = tmp_path / "before.rules"
    if not before_rules.exists():
        before_rules.write_text(BEFORE_RULES_SKELETON)
    return dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        UFW_STATE=str(state),
        SSH_CLIENT="",
        FIREWALL_HOST=host,
        PI_UFW_PROTOCOLS=protocols,
        PI_UFW_BEFORE_RULES=str(before_rules),
    )


def run_ensure_firewall(env, times=1):
    code = f'source "{SCRIPT}"; ROOT=""; CHANGED=0; '
    for turn in range(times):
        code += f'ensure_firewall >/dev/null; echo turn{turn}=$CHANGED; CHANGED=0; '
    out = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_a_protocol_ufw_has_no_name_for_is_written_by_number_into_before_rules(tmp_path):
    """rbp1's ufw 0.36.1 has no `vrrp` in its list and refuses the rule however
    it is spelled, so `setup` stops at the VRRP allow and the rest of the run
    never happens. The rule is written into before.rules by number instead, once,
    and a host whose ufw learns the name loses the block again."""
    env = ufw_stub_env(tmp_path, "tcp udp ipv6 esp ah igmp gre")
    before_rules = tmp_path / "before.rules"
    state = tmp_path / "state"

    out = run_ensure_firewall(env, times=2)
    text = before_rules.read_text()

    assert "turn0=25" in out, out  # 22 named rules, the block, the defaults, the enable
    assert "turn1=0" in out, out
    assert text.count("### BEGIN") == 1, text
    assert "-A ufw-before-input -p 112 -s 192.168.1.22 -j ACCEPT" in text, text
    assert "# VRRP advertisements from the other edge host" in text, text
    assert "### END edge-failover" in text, text
    assert text.index("### BEGIN") < text.index("### END") < text.index("COMMIT"), text
    assert "proto vrrp" not in (state / "added").read_text(), "ufw cannot take it"

    # The same host after an ufw upgrade: the rule ufw can name replaces the block,
    # so the packet is accepted once and the file keeps no second copy.
    env["PI_UFW_PROTOCOLS"] = "tcp udp ipv6 esp ah igmp gre vrrp"
    out = run_ensure_firewall(env)
    assert "turn0=2" in out, out  # the named rule, and the block it replaces
    assert "###" not in before_rules.read_text()
    assert VRRP_LINE % "192.168.1.22" in (state / "added").read_text()
    assert before_rules.read_text() == BEFORE_RULES_SKELETON, "the file is back to the stock bytes"


def test_verify_names_a_before_rules_block_that_does_not_match(tmp_path):
    """The block is a second record, so `verify` reads it: a host that is otherwise
    converged and lost the rule must not report clean."""
    env = ufw_stub_env(tmp_path, "tcp udp ipv6 esp ah igmp gre")
    code = f'source "{SCRIPT}"; ROOT=""; firewall_drift'
    out = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "not the rule ufw cannot name" in out.stdout, out.stdout
    assert "-A ufw-before-input -p 112 -s 192.168.1.22 -j ACCEPT" in out.stdout

    run_ensure_firewall(env)
    out = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stdout
    assert "DIFFERS" not in out.stdout


BACKUP_EXCLUDED = ("pihole-FTL.db", "pihole-FTL.db-wal", "listsCache", "gravity_old.db")


def fake_restic(tmp_path, exit_code=0, keep=None):
    """A restic that records its argv instead of contacting a bucket.

    `keep` copies the last argument (the staged tree) before exiting, which is how
    a test reads what the run staged once the run has cleaned up after itself.
    """
    binary = tmp_path / "restic"
    log = tmp_path / "restic-argv"
    keep_cmd = (
        f'for arg in "$@"; do last="$arg"; done; cp -a "$last" {keep}' if keep else ":"
    )
    binary.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> {log}\n{keep_cmd}\nexit {exit_code}\n'
    )
    binary.chmod(0o755)
    return {"PI_RESTIC": str(binary), "PI_RESTIC_LOG": str(log)}


def _sqlite(path, table="domainlist", column="domain", value="ads.example"):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {column} TEXT)")
    con.execute(f"INSERT INTO {table} ({column}) VALUES (?)", (value,))
    con.commit()
    con.close()


def _stack_with_excludables(root):
    stack = root / "home/vronteix/dockers"
    pihole = stack / "etc-pihole"
    pihole.mkdir(parents=True, exist_ok=True)
    _sqlite(pihole / "gravity.db")
    (pihole / "gravity_old.db").write_bytes(b"old")
    for name in ("pihole-FTL.db", "pihole-FTL.db-wal"):
        (pihole / name).write_bytes(b"x")
    (pihole / "listsCache").mkdir()
    (pihole / "listsCache/a.txt").write_text("x")
    (stack / "config").mkdir()
    _sqlite(stack / "config/wg-easy.db", table="client", column="name", value="phone")
    return stack


def test_stream_copies_a_live_database_through_the_sqlite_api(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    stack = _stack_with_excludables(root)
    live = stack / "etc-pihole/gravity.db"
    # The writer is still attached: the committed row sits in the -wal, not in
    # the main file, which is exactly why a byte copy is not a backup.
    con = sqlite3.connect(live)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("INSERT INTO domainlist (domain) VALUES ('live.example')")
    con.commit()
    assert (live.parent / "gravity.db-wal").exists()

    out = run(
        "stream", "rbp0", root=root, env=fake_restic(tmp_path, keep=tmp_path / "kept")
    )
    con.close()
    assert out.returncode == 0, out.stdout + out.stderr

    copy = tmp_path / "kept/dockers/etc-pihole/gravity.db"
    check = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
    rows = check.execute("SELECT domain FROM domainlist ORDER BY domain").fetchall()
    check.close()
    assert rows == [("ads.example",), ("live.example",)]
    assert not (copy.parent / "gravity.db-wal").exists()
    assert not (copy.parent / "gravity.db-shm").exists()


def test_stream_refuses_a_database_it_cannot_read(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)
    (root / "home/vronteix/dockers/etc-pihole/broken.db").write_text("not a database")

    out = run("stream", "rbp0", root=root)
    assert out.returncode != 0
    assert "broken.db" in out.stderr


def test_stream_runs_restic_as_the_host_with_its_stream_tag(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)

    out = run("stream", "rbp0", root=root, env=fake_restic(tmp_path))
    assert out.returncode == 0, out.stdout + out.stderr
    argv = (tmp_path / "restic-argv").read_text()
    assert "backup" in argv
    assert "--host rbp0" in argv
    assert "--tag stream=edge-rbp0" in argv
    assert "--retry-lock 2h" in argv
    assert str(root / "var/lib/pi-backup/tree") in argv


def test_stream_fails_when_the_restic_run_fails(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)

    out = run("stream", "rbp0", root=root, env=fake_restic(tmp_path, exit_code=1))
    assert out.returncode != 0


def test_stream_refuses_without_the_env_file(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)
    (root / "etc/restic/edge.env").unlink()

    out = run("stream", "rbp0", root=root, env=fake_restic(tmp_path))
    assert out.returncode != 0
    assert "/etc/restic/edge.env" in out.stderr


def test_stream_refuses_a_world_readable_credential(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)
    (root / "etc/restic/edge.env").chmod(0o644)

    out = run("stream", "rbp0", root=root, env=fake_restic(tmp_path))
    assert out.returncode != 0
    assert "0600" in out.stderr


def test_stream_refuses_an_env_file_a_failed_command_wrote(tmp_path):
    """What rbp0 did on 2026-11-26: an error box landed in the credential file,
    sourcing it printed `│: not found`, and restic answered with an invalid
    Authorization header. The refusal must name the file and the line count."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    (root / "etc/restic/edge.env").write_text(
        "RESTIC_REPOSITORY=s3:https://example.invalid/bucket/edge-rbp0\n"
        "RESTIC_PASSWORD=test\n"
        "AWS_ACCESS_KEY_ID=\n"
        "│ Error: No value for required variable\n"
        "│\n"
        "AWS_SECRET_ACCESS_KEY=\n"
    )

    out = run("stream", "rbp0", root=root, env=fake_restic(tmp_path))
    assert out.returncode != 0
    assert "/etc/restic/edge.env holds 6 lines" in out.stderr, out.stderr


def test_verify_names_an_env_file_whose_keys_are_not_the_four(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    env_file = root / "etc/restic/edge.env"
    env_file.write_text(
        "RESTIC_REPOSITORY=s3:https://example.invalid/bucket/edge-rbp1\n"
        "RESTIC_PASSWORD=test\n"
        "AWS_ACCESS_KEY_ID=test\n"
        "AWS_SECRET_KEY_ID=test\n"
    )
    env_file.chmod(0o600)

    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert "AWS_SECRET_KEY_ID" in out.stderr, out.stderr


def test_stream_leaves_no_tree_behind_after_a_successful_run(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)

    out = run("stream", "rbp0", root=root, env=fake_restic(tmp_path))
    assert out.returncode == 0, out.stdout + out.stderr
    assert not (root / "var/lib/pi-backup/tree").exists()


def test_stream_stages_the_stack_without_the_three_excluded_paths(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)

    out = run(
        "stream", "rbp0", root=root, env=fake_restic(tmp_path, keep=tmp_path / "kept")
    )
    assert out.returncode == 0, out.stdout + out.stderr
    tree = tmp_path / "kept"
    assert (tree / "dockers/etc-pihole/gravity.db").exists()
    assert (tree / "dockers/pihole.env").exists()
    assert (tree / "dockers/config/wg-easy.db").exists()
    for name in BACKUP_EXCLUDED:
        assert not (tree / "dockers/etc-pihole" / name).exists(), name


def test_the_manual_copy_still_holds_the_query_log(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    (root / "home/vronteix/dockers/etc-pihole").mkdir(parents=True, exist_ok=True)
    (root / "home/vronteix/dockers/etc-pihole/pihole-FTL.db").write_bytes(b"x")
    dest = tmp_path / "usb"
    out = run("backup", str(dest), "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    assert (dest / "dockers/etc-pihole/pihole-FTL.db").exists(), (
        "the exclusions belong to the nightly stream; the pre-reflash USB copy keeps everything"
    )


def test_prune_forgets_with_the_charts_retention(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)

    out = run("prune", "rbp0", root=root, env=fake_restic(tmp_path))
    assert out.returncode == 0, out.stdout + out.stderr
    argv = (tmp_path / "restic-argv").read_text()
    for flag in (
        "forget",
        "--keep-daily 7",
        "--keep-weekly 4",
        "--keep-monthly 12",
        "--prune",
        "--retry-lock 2h",
    ):
        assert flag in argv, flag


def test_the_pi_retention_matches_the_chart():
    values = yaml.safe_load((REPO / "cluster/helm/backup/values.yaml").read_text())[
        "retention"
    ]
    out = subprocess.run(
        [
            "bash",
            "-c",
            f'. "{SCRIPT}"; echo "$RETENTION_DAILY $RETENTION_WEEKLY $RETENTION_MONTHLY"',
        ],
        capture_output=True,
        text=True,
    )
    assert out.stdout.split() == [
        str(values["keepDaily"]),
        str(values["keepWeekly"]),
        str(values["keepMonthly"]),
    ]


def test_setup_writes_the_backup_units_for_its_host(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0
    service = (root / "etc/systemd/system/pi-backup.service").read_text()
    assert "ExecStart=/usr/local/sbin/hosts-pi.sh stream rbp1" in service
    assert "EnvironmentFile=/etc/restic/edge.env" in service
    timer = (root / "etc/systemd/system/pi-backup.timer").read_text()
    # The zone is part of the calendar: rbp1's clock is UTC and rbp0's is
    # Europe/Paris, and both must fire at the same instant (measured 2026-11-26).
    assert "OnCalendar=*-*-* 04:30:00 Europe/Paris" in timer
    assert "RandomizedDelaySec=15min" in timer
    assert "Persistent=true" in timer
    prune = (root / "etc/systemd/system/pi-backup-prune.timer").read_text()
    assert "OnCalendar=Sun *-*-* 05:30:00 Europe/Paris" in prune


def test_the_backup_units_give_restic_a_cache_directory(tmp_path):
    """A unit inherits no HOME. Without a cache dir restic stops in four seconds
    with "unable to locate cache directory", which is what the nightly run did
    from 2026-11-27 to 2026-11-29."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0

    for unit in ("pi-backup.service", "pi-backup-prune.service"):
        text = (root / f"etc/systemd/system/{unit}").read_text()
        assert "CacheDirectory=restic" in text, unit
        assert "Environment=RESTIC_CACHE_DIR=/var/cache/restic" in text, unit


def test_setup_installs_the_script_where_root_will_run_it(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp1", root=root).returncode == 0
    installed = root / "usr/local/sbin/hosts-pi.sh"
    assert installed.exists()
    assert (installed.stat().st_mode & 0o777) == 0o555
    assert installed.read_text() == SCRIPT.read_text()


def installed_copy(tmp_path):
    """The script where `setup` puts it, with no ../playbooks beside it — which is
    what /usr/local/sbin looks like on a host, and where the timers run it."""
    installed = tmp_path / "usr/local/sbin/hosts-pi.sh"
    installed.parent.mkdir(parents=True)
    installed.write_text(SCRIPT.read_text())
    installed.chmod(0o555)
    return installed


def ansible_tree(tmp_path, mode):
    """The two halves `setup` reads from the ansible tree, laid out as it finds
    them: the script in `ansible/pi/`, the templates in `ansible/playbooks/`.
    The files are planted at `mode` on purpose — `cp -a` preserves it and the
    umask does not touch it, so the installed copy can only be 0644 because
    setup chmods it. A checkout's own 0644 source would pass either way."""
    tree = tmp_path / "ansible"
    script = tree / "pi/hosts-pi.sh"
    script.parent.mkdir(parents=True)
    script.write_text(SCRIPT.read_text())
    script.chmod(0o755)
    templates = tree / "playbooks/templates/runners"
    shutil.copytree(REPO / "ansible/playbooks/templates/runners", templates)
    for path in templates.rglob("*"):
        if path.is_file():
            path.chmod(mode)
    return script, templates


def test_stream_runs_from_the_installed_copy_with_no_templates_beside_it(tmp_path):
    """The nightly timer runs /usr/local/sbin/hosts-pi.sh, not the ansible tree.
    A hard `cd` to ../playbooks at load made every verb die there before dispatch,
    so the first real run could never have staged or streamed anything."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    _stack_with_excludables(root)

    out = run(
        "stream",
        "rbp0",
        root=root,
        env=fake_restic(tmp_path),
        script=installed_copy(tmp_path),
    )
    assert out.returncode == 0, out.stderr
    assert "streamed rbp0" in out.stdout


def test_a_verb_that_renders_says_which_tree_has_the_templates(tmp_path):
    out = run("render", "rbp0", script=installed_copy(tmp_path))
    assert out.returncode == 1
    assert "ansible tree" in out.stderr


def test_setup_installs_the_templates_so_verify_needs_no_ansible_tree(tmp_path):
    """verify renders the same files setup wrote, and a host that has no checkout
    runs it from /usr/local/sbin. Without this copy it refused there.

    The source tree is planted 0666: `cp -a` keeps that mode, so the installed
    copy is 0644 only because setup chmods it, not because the umask says so."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    script, source = ansible_tree(tmp_path, mode=0o666)

    assert run("setup", "rbp1", root=root, script=script).returncode == 0
    templates = root / "usr/local/lib/hosts-pi/templates"
    assert (templates / "docker-compose.yml").stat().st_mode & 0o777 == 0o644
    assert sorted(p.name for p in templates.iterdir()) == sorted(
        p.name for p in source.iterdir()
    )

    out = run("render", "rbp0", root=root, script=root / "usr/local/sbin/hosts-pi.sh")
    assert out.returncode == 0, out.stderr
    assert COMPOSE_HEADER in out.stdout


def test_setup_retires_the_legacy_cron_and_its_dead_keys(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    cron = root / "var/spool/cron/crontabs/root"
    cron.parent.mkdir(parents=True)
    cron.write_text("0 4 * * * /home/vronteix/scripts/backup.sh\nMAILTO=root\n")
    env = root / "etc/environment"
    env.write_text(
        "PATH=/usr/bin:/bin\nRESTIC_PASSWORD=x\nAWS_ACCESS_KEY_ID=x\n"
        "AWS_SECRET_ACCESS_KEY=x\nRESTIC_REPOSITORY=x\n"
    )

    assert run("setup", "rbp1", root=root).returncode == 0
    assert "backup.sh" not in cron.read_text()
    assert "MAILTO=root" in cron.read_text()
    assert env.read_text() == "PATH=/usr/bin:/bin\n"


def test_setup_converges_a_host_that_never_had_the_legacy_job(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)

    assert run("setup", "rbp0", root=root).returncode == 0


def test_setup_is_idempotent_for_the_retirement(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    cron = root / "var/spool/cron/crontabs/root"
    cron.parent.mkdir(parents=True)
    cron.write_text("0 4 * * * /home/vronteix/scripts/backup.sh\nMAILTO=root\n")

    assert run("setup", "rbp1", root=root).returncode == 0
    first = cron.read_text()
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    assert cron.read_text() == first


def test_setup_installs_nothing_and_touches_no_service_under_pi_root(tmp_path):
    """A developer machine must not gain a restic binary or a started unit."""
    root = tmp_path / "pi"
    _pi_fixture(root)

    out = run("setup", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    assert "restic: not installed under PI_ROOT" in out.stdout
    assert "systemd: not touched under PI_ROOT" in out.stdout


def test_the_state_script_records_a_failed_run_without_moving_the_success(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"

    env = {"PI_ROOT": str(root)}
    subprocess.run(
        [str(script), "record", "0", "1700000000"],
        env={**os.environ, **env},
        check=True,
    )
    subprocess.run(
        [str(script), "record", "1", "1700003600"],
        env={**os.environ, **env},
        check=True,
    )

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_last_run_timestamp_seconds 1700003600" in prom
    assert "pi_backup_last_exit_code 1" in prom
    assert "pi_backup_last_success_timestamp_seconds 1700000000" in prom
    assert not list((root / "var/lib/node-exporter/textfile").glob("*.tmp"))


def test_the_published_file_is_readable_by_the_collector(tmp_path):
    """node_exporter runs as `nobody`. A 0600 file — which is what mktemp, and
    so a plain rename, leaves behind — is a textfile error and no series."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    subprocess.run(
        [str(script), "seed"], env={**os.environ, "PI_ROOT": str(root)}, check=True
    )
    textfile = root / "var/lib/node-exporter/textfile"
    prom = textfile / "pi_backup.prom"

    assert prom.stat().st_mode & 0o777 == 0o644, oct(prom.stat().st_mode)
    assert textfile.stat().st_mode & 0o777 == 0o755, oct(textfile.stat().st_mode)
    assert (textfile.parent).stat().st_mode & 0o755 == 0o755, oct(
        textfile.parent.stat().st_mode
    )


def test_a_pre_existing_unreadable_textfile_directory_is_opened_up(tmp_path):
    """rbp0 had /var/lib/node-exporter at 0700 from an earlier experiment; the
    collector could not even list it."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    textfile = root / "var/lib/node-exporter/textfile"
    textfile.parent.mkdir(parents=True, exist_ok=True)
    (textfile.parent).chmod(0o700)
    run("monitor", "rbp0", root=root)
    (textfile.parent).chmod(0o700)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    subprocess.run(
        [str(script), "seed"], env={**os.environ, "PI_ROOT": str(root)}, check=True
    )

    assert textfile.parent.stat().st_mode & 0o777 == 0o755, oct(
        textfile.parent.stat().st_mode
    )
    assert (textfile / "pi_backup.prom").stat().st_mode & 0o777 == 0o644


def test_the_state_script_keeps_the_timer_series_when_a_run_is_recorded(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}

    subprocess.run([str(script), "timer", "1", "0", "1700007200"], env=env, check=True)
    subprocess.run([str(script), "record", "0", "1700003600"], env=env, check=True)

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_timer_enabled 1" in prom
    assert "pi_backup_timer_active 0" in prom
    assert "pi_backup_timer_next_elapse_timestamp_seconds 1700007200" in prom
    assert "pi_backup_last_success_timestamp_seconds 1700003600" in prom


def test_record_strips_systemds_unix_timestamp_prefix(tmp_path):
    """`systemctl show --timestamp=unix` answers `@1795990629`; the state file
    took that verbatim and the textfile collector rejected the whole file."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}

    subprocess.run([str(script), "record", "0", "@1795990629"], env=env, check=True)
    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_last_run_timestamp_seconds 1795990629" in prom
    assert "@" not in prom


def test_a_corrupt_state_line_costs_one_series_not_the_whole_file(tmp_path):
    """One bad value used to make the collector reject every series in the file."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    state = root / "var/lib/hosts-pi/pi-backup.state"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("last_run=@1795990629\nlast_exit_code=1\n")
    env = {**os.environ, "PI_ROOT": str(root)}

    subprocess.run([str(script), "timer", "1", "1", "1796010000"], env=env, check=True)
    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_last_run_timestamp_seconds 1795990629" in prom
    assert "pi_backup_timer_enabled 1" in prom
    assert "pi_backup_timer_next_elapse_timestamp_seconds 1796010000" in prom
    assert "nan" not in prom and "@" not in prom


def test_record_treats_a_run_with_no_reported_status_as_a_failure(tmp_path):
    """systemd leaves EXIT_STATUS empty for a run killed by a signal, and a
    unit that never ran reports no timestamp at all."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}
    subprocess.run([str(script), "record", "0", "1700000000"], env=env, check=True)
    subprocess.run([str(script), "record", "", ""], env=env, check=True)

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_last_exit_code 1" in prom
    assert "pi_backup_last_success_timestamp_seconds 1700000000" in prom
    assert not re.search(r"^pi_backup_last_run_timestamp_seconds\s*$", prom, re.M)


def test_seed_says_it_reads_no_systemd_under_pi_root(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    out = subprocess.run(
        [str(script), "seed"],
        env={**os.environ, "PI_ROOT": str(root)},
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    assert "systemd: not read under PI_ROOT" in out.stdout


def test_monitor_writes_the_state_units_and_leaves_the_host_alone(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    unit = (root / "etc/systemd/system/pi-backup-state.service").read_text()
    assert "ExecStart=/usr/local/lib/hosts-pi/pi-backup-state seed" in unit
    timer = (root / "etc/systemd/system/pi-backup-state.timer").read_text()
    assert "OnCalendar=*:0/15" in timer
    assert "systemd: not touched under PI_ROOT" in out.stdout
    assert not (root / "usr/local/share/ca-certificates").exists()


def test_monitor_also_writes_the_prune_unit(tmp_path):
    """The prune unit failed on the same missing cache, and `setup` cannot reach
    the host while its wg-sync gate refuses."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("monitor", "rbp0", root=root).returncode == 0
    prune = (root / "etc/systemd/system/pi-backup-prune.service").read_text()
    assert "ExecStart=/usr/local/sbin/hosts-pi.sh prune rbp0" in prune
    assert "CacheDirectory=restic" in prune


def test_monitor_installs_the_verb_a_failed_run_calls(tmp_path):
    """`report` shells out to `/usr/local/sbin/hosts-pi.sh logs`, and `setup`
    installs that path only after its wg-sync gate, which blocks today."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    installed = root / "usr/local/sbin/hosts-pi.sh"
    assert installed.is_file(), out.stdout
    assert installed.read_text() == SCRIPT.read_text()
    assert installed.stat().st_mode & 0o777 == 0o555


def test_monitor_is_idempotent(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("monitor", "rbp0", root=root).returncode == 0
    first = (root / "etc/systemd/system/pi-backup.service").read_text()
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    assert (root / "etc/systemd/system/pi-backup.service").read_text() == first
    assert "changed=0" in out.stdout


def test_the_backup_unit_records_its_result_before_the_job_ends(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    unit = (root / "etc/systemd/system/pi-backup.service").read_text()
    assert (
        'ExecStopPost=-/usr/local/lib/hosts-pi/pi-backup-state record "$EXIT_STATUS"'
        in unit
    )
    assert unit.index("ExecStopPost=") > unit.index("ExecStart=")


def test_monitor_installs_the_ca_it_is_handed(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    ca = tmp_path / "local-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    out = run("monitor", "rbp0", "--ca", str(ca), root=root)
    assert out.returncode == 0, out.stderr
    installed = root / "usr/local/share/ca-certificates/ashulab-internal-ca.crt"
    assert installed.read_text() == ca.read_text()
    assert "ca: not refreshed under PI_ROOT" in out.stdout


def test_a_second_monitor_keeps_the_installed_root_and_says_so(tmp_path):
    """Two real runs warned that pushes would not verify on a host that already
    had the root installed."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    ca = tmp_path / "local-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    assert run("monitor", "rbp0", "--ca", str(ca), root=root).returncode == 0

    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    assert "already installed" in out.stdout
    assert "will not verify" not in out.stderr
    installed = root / "usr/local/share/ca-certificates/ashulab-internal-ca.crt"
    assert installed.read_text() == ca.read_text()


def test_monitor_refuses_an_argument_it_does_not_know(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    ca = tmp_path / "local-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    out = run("monitor", "rbp0", "--ca", str(ca), "extra", root=root)
    assert out.returncode == 2
    assert "usage" in out.stderr


def _export_ready(root, tmp_path):
    """Install the units and a stand-in root, the way the host would receive it."""
    root.mkdir(parents=True, exist_ok=True)
    ca = tmp_path / "local-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    out = run("monitor", "rbp0", "--ca", str(ca), root=root)
    assert out.returncode == 0, out.stderr
    (root / "var/lib/hosts-pi").mkdir(parents=True, exist_ok=True)


def test_logs_pushes_the_bundle_with_the_host_label(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_text("error: restic lock held\n")
    recorder = tmp_path / "curl"
    out_file = tmp_path / "bodies.jsonl"
    recorder.write_text(f"#!/bin/sh\ncat >> {out_file}\necho >> {out_file}\n")
    recorder.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    bodies = out_file.read_text()
    assert '"job":"pi-diagnostics"' in bodies
    assert '"host":"rbp0"' in bodies
    assert "restic lock held" in bodies
    assert "exported" in out.stdout


def test_logs_batches_at_four_hundred_lines(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_text(
        "".join(f"line {i}\n" for i in range(900))
    )
    recorder = tmp_path / "curl"
    calls = tmp_path / "calls"
    recorder.write_text(f"#!/bin/sh\ncat >> /dev/null\necho x >> {calls}\n")
    recorder.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    assert calls.read_text().count("x") == 3


def test_logs_bounds_the_push_so_a_dead_loki_cannot_hang_it(tmp_path):
    """A wedged Loki is the case this bundle exists to report, not one it may
    wait five minutes for."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    recorder = tmp_path / "curl"
    argv = tmp_path / "argv"
    recorder.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {argv}\ncat >/dev/null\n')
    recorder.chmod(0o755)
    (root / "var/lib/hosts-pi/last-run.log").write_text("error: no route\n")

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    args = argv.read_text().split()
    assert "--connect-timeout" in args, args
    assert "--max-time" in args, args


def test_record_and_the_quarter_hour_timer_do_not_lose_each_other(tmp_path):
    """Both writers rewrite the whole state file from what they read; without the
    lock the second one drops the first one's keys."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}

    for _ in range(5):
        record = subprocess.Popen([str(script), "record", "1", "1764000000"], env=env)
        timer = subprocess.Popen(
            [str(script), "timer", "enabled", "active", "1764100000"], env=env
        )
        assert record.wait() == 0
        assert timer.wait() == 0
        state = (root / "var/lib/hosts-pi/pi-backup.state").read_text()
        assert "last_exit_code=1" in state, state
        assert "timer_enabled=1" in state, state
        assert "timer_next_elapse=1764100000" in state, state


def test_logs_survives_a_line_over_the_loki_limit_and_invalid_utf8(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_bytes(
        b"x" * 300000 + b"\nerror: \xff\xfe\n"
    )
    recorder = tmp_path / "curl"
    bodies = tmp_path / "bodies.jsonl"
    recorder.write_text(f"#!/bin/sh\ncat >> {bodies}\necho >> {bodies}\n")
    recorder.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    payload = bodies.read_text()
    assert len(payload) > 0
    assert "error: " in payload  # the short line after the long one survived


def test_logs_refuses_to_push_without_the_internal_root(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("monitor", "rbp0", root=root).returncode == 0
    out = run("logs", "rbp0", root=root, env={"PI_CURL": "/bin/false"})
    assert out.returncode == 1
    assert "ca: missing" in out.stderr


def test_logs_prints_the_bundle_when_the_push_fails(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_text("error: access denied\n")
    failing = tmp_path / "curl"
    failing.write_text("#!/bin/sh\ncat >/dev/null\nexit 22\n")
    failing.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(failing)})
    assert out.returncode == 1
    assert "error: access denied" in out.stdout
    assert "export failed" in out.stderr


def test_report_does_nothing_when_the_run_succeeded(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    recorder = tmp_path / "curl"
    calls = tmp_path / "calls"
    recorder.write_text(f"#!/bin/sh\ncat >/dev/null\necho x >> {calls}\n")
    recorder.chmod(0o755)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {
        **os.environ,
        "PI_ROOT": str(root),
        "PI_CURL": str(recorder),
        "SERVICE_RESULT": "success",
    }
    out = subprocess.run(
        [str(script), "report"], env=env, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    assert not calls.exists()


def test_seed_starts_the_window_at_install_on_a_host_with_no_history(tmp_path):
    """A fresh image has no state and no run; a zero would make the rule read
    the epoch instead of a stream that has not had its first 04:30 yet."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}
    out = subprocess.run([str(script), "seed"], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    success = re.search(r"^pi_backup_last_success_timestamp_seconds (\d+)$", prom, re.M)
    assert success, prom
    assert int(success.group(1)) > 1_700_000_000
    assert "pi_backup_last_exit_code 0" in prom


def test_render_prints_the_units_it_would_write():
    out = run("render", "rbp0")
    assert out.returncode == 0, out.stderr
    assert "--- /etc/systemd/system/pi-backup.service" in out.stdout
    assert "stream rbp0" in out.stdout
    assert "0.19.1" in out.stdout


def test_verify_names_each_new_file_that_differs(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    (root / "etc/systemd/system/pi-backup.timer").write_text(
        "[Timer]\nOnCalendar=daily\n"
    )

    out = run("verify", "rbp0", root=root)
    assert out.returncode == 1
    assert "pi-backup.timer" in out.stdout


def test_verify_names_a_missing_env_file_and_a_legacy_cron(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    (root / "etc/restic/edge.env").unlink()
    cron = root / "var/spool/cron/crontabs/root"
    cron.parent.mkdir(parents=True, exist_ok=True)
    cron.write_text("0 4 * * * /home/vronteix/scripts/backup.sh\n")

    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert "/etc/restic/edge.env" in out.stdout
    assert "scripts/backup.sh" in out.stdout


KEEPALIVED_HEADER = "--- /etc/keepalived/keepalived.conf\n"
NOTIFY_HEADER = "--- /usr/local/lib/wg-vpn/wg-vrrp-notify.sh\n"
TRACK_HEADER = "--- /usr/local/lib/wg-vpn/wg-easy-running.sh\n"


def test_the_master_and_the_backup_differ_only_in_priority_and_address():
    rbp0 = rendered_section("rbp0", KEEPALIVED_HEADER)
    rbp1 = rendered_section("rbp1", KEEPALIVED_HEADER)
    for line, block in (
        ("state BACKUP", rbp0),
        ("priority 150", rbp0),
        ("unicast_src_ip 192.168.1.22", rbp0),
        ("state BACKUP", rbp1),
        ("priority 100", rbp1),
        ("unicast_src_ip 192.168.1.38", rbp1),
    ):
        assert line in block, (line, block)
    assert "192.168.1.38" in rbp0 and "192.168.1.22" in rbp1  # the unicast peer
    for block in (rbp0, rbp1):
        assert "192.168.1.9/24" in block
        assert "virtual_router_id 51" in block
        assert "advert_int 1" in block
        assert "preempt_delay 300" in block
        assert "wg_easy_running" in block
        assert "@VRRP_STATE@" not in block
        # keepalived runs `script` as an argv, so a pipeline in the conf is
        # arguments to docker inspect and the check fails every run: both hosts
        # would go FAULT and nobody would hold the address.
        assert 'script "/usr/local/lib/wg-vpn/wg-easy-running.sh"' in block
        script_line = next(
            line for line in block.splitlines() if line.strip().startswith("script ")
        )
        assert "|" not in script_line, script_line


def test_the_track_script_is_a_file_that_runs_the_check():
    """The wrapper is the shell keepalived never provides. Its own body is where
    the pipeline belongs, and the test names both halves so a later edit cannot
    move one without the other."""
    checked = rendered_section("rbp0", TRACK_HEADER)
    assert "docker inspect -f" in checked
    assert "wg-easy" in checked
    assert "grep -qx true" in checked


def test_the_notify_script_records_the_state_and_the_series(tmp_path):
    """keepalived calls it with one word; the file it writes is what the next
    task's failover and the alert read, so the mapping is asserted both ways."""
    script = tmp_path / "wg-vrrp-notify.sh"
    script.write_text(rendered_section("rbp0", NOTIFY_HEADER))
    script.chmod(0o755)
    env = dict(os.environ, WG_ROOT=str(tmp_path))
    series = tmp_path / "var/lib/node-exporter/textfile/wg-vpn-vrrp.prom"
    state = tmp_path / "run/wg-vpn/vrrp.state"
    for word, value in (("master", "1"), ("backup", "0")):
        out = subprocess.run(
            [str(script), word], capture_output=True, text=True, env=env
        )
        assert out.returncode == 0, out.stderr
        assert state.read_text().strip() == word
        assert series.read_text() == f"wg_vpn_vrrp_master {value}\n"
    assert series.stat().st_mode & 0o777 == 0o644


def test_neither_host_starts_in_the_master_state():
    """keepalived clears `preempt_delay` when the instance's initial state is
    MASTER — "Warning - preempt delay will not work with initial state MASTER -
    clearing" — and that delay is what keeps a rebooted rbp0 from taking the
    address back from a healthy rbp1. Measured on 2026-12-02: rbp0 came back and
    took it 4 s later, with the warning in its journal. The priority is what
    decides the election; the state only says how each host starts."""
    for host in ("rbp0", "rbp1"):
        block = rendered_section(host, KEEPALIVED_HEADER)
        assert "state BACKUP" in block, host
        # The template's own comment quotes the keepalived warning, so the
        # assertion is about the directive, not the text of the file.
        assert not re.search(r"^\s*state\s+MASTER\s*$", block, re.M), host
        assert "preempt_delay 300" in block, host


def test_setup_places_keepalived_and_refuses_to_guess_its_values(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("setup", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    conf = root / "etc/keepalived/keepalived.conf"
    assert "state BACKUP" in conf.read_text()
    assert "priority 150" in conf.read_text()
    assert (root / "usr/local/lib/wg-vpn/wg-vrrp-notify.sh").exists()


SNAPSHOT_HEADER = "--- /usr/local/lib/wg-vpn/wg-snapshot.sh\n"


def snapshot_script(tmp_path):
    block = rendered_section("rbp0", SNAPSHOT_HEADER)
    path = tmp_path / "wg-snapshot.sh"
    path.write_text(block)
    path.chmod(0o755)
    return path


SQLITE_STUB = """#!/bin/bash
printf '%s\\n' "$*" >> "$SQLITE_LOG"
case "$*" in
  *integrity_check*) echo "${SQLITE_INTEGRITY:-ok}" ;;
  *".backup"*)
    out="${2#*.backup }"; out="${out#\\'}"; out="${out%\\'}"
    if [ -f "$1" ]; then cp "$1" "$out"; else : > "$out"; fi
    # The mode the copy is created with, before the script's own chmod runs:
    # a key-bearing file another account can read while it is being written is
    # the leak the script's umask is there to prevent.
    printf 'mode %s\\n' "$(stat -c %a "$out")" >> "$SQLITE_LOG"
    if [ -n "${SQLITE_BACKUP_FAIL:-}" ]; then printf 'half a copy' > "$out"; exit 1; fi
    ;;
esac
"""

SNAPSHOT_DB = "home/vronteix/dockers/config/wg-easy.db"
SNAPSHOT_OUT = "var/lib/wg-easy-sync/wg-easy.db"
SNAPSHOT_PROM = "var/lib/node-exporter/textfile/wg-vpn-snapshot.prom"


def _snapshot_fixture(tmp_path, integrity=None, backup_fails=False):
    """A WG_ROOT with a live database, a stub sqlite3 first on PATH and the log
    the stub appends to. The stub copies the live database, so what the script
    publishes is the bytes it was given and a test can tell them apart from an
    empty file."""
    script = snapshot_script(tmp_path)
    wg_root = tmp_path / "pi"
    db = wg_root / SNAPSHOT_DB
    db.parent.mkdir(parents=True)
    db.write_bytes(b"SQLite format 3\x00the live database")
    # Written out rather than inherited from the test runner's umask: the mode
    # the copy is created with is the subject of one test, and a source database
    # the caller happened to leave at 0600 would mask it.
    db.chmod(0o644)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "sqlite3"
    stub.write_text(SQLITE_STUB)
    stub.chmod(0o755)
    log = tmp_path / "sqlite.log"
    env = dict(
        os.environ,
        PATH=f"{bindir}:{os.environ['PATH']}",
        WG_ROOT=str(wg_root),
        SQLITE_LOG=str(log),
    )
    if integrity is not None:
        env["SQLITE_INTEGRITY"] = integrity
    if backup_fails:
        env["SQLITE_BACKUP_FAIL"] = "1"
    return script, wg_root, log, env


def test_the_snapshot_uses_sqlite_backup_and_renames_atomically(tmp_path):
    """A copy taken while wg-easy writes can tear; .backup is the consistent read."""
    script, wg_root, log, env = _snapshot_fixture(tmp_path)
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert ".backup" in log.read_text()
    published = wg_root / SNAPSHOT_OUT
    assert published.read_bytes() == (wg_root / SNAPSHOT_DB).read_bytes()
    assert published.stat().st_size > 0
    prom = wg_root / SNAPSHOT_PROM
    assert "wg_vpn_snapshot_ok 1" in prom.read_text()
    assert "wg_vpn_snapshot_timestamp_seconds" in prom.read_text()


def test_the_snapshot_copy_is_owner_only_from_its_first_byte(tmp_path):
    """The copy holds every peer's private key and its 0640 lands only after the
    integrity check, so the file sqlite3 creates must not be readable by another
    account in the meantime. The run is started under a permissive umask, which
    is what a host with no setting would hand it."""
    script, wg_root, log, env = _snapshot_fixture(tmp_path)
    out = subprocess.run(
        ["bash", "-c", 'umask 022; exec "$@"', "bash", str(script)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert out.returncode == 0, out.stderr
    assert "mode 600" in log.read_text(), log.read_text()


def test_a_missing_database_publishes_ok_zero_and_writes_no_snapshot(tmp_path):
    """A fresh host has no database yet. sqlite3 answers a missing one by creating
    an empty file and exiting 0, and an integrity check on nothing prints ok, so a
    copy made here would take the place of the last good snapshot."""
    script, wg_root, log, env = _snapshot_fixture(tmp_path)
    (wg_root / SNAPSHOT_DB).unlink()
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "wg_vpn_snapshot_ok 0" in (wg_root / SNAPSHOT_PROM).read_text()
    assert not (wg_root / SNAPSHOT_OUT).exists()
    assert not log.exists(), "sqlite3 was asked to copy a database that is not there"


def test_an_empty_database_publishes_ok_zero_and_writes_no_snapshot(tmp_path):
    """The zero-byte file is the shape a half-created database has, and `-s` is
    what catches it without asking sqlite3 to bless it."""
    script, wg_root, _log, env = _snapshot_fixture(tmp_path)
    (wg_root / SNAPSHOT_DB).write_bytes(b"")
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "wg_vpn_snapshot_ok 0" in (wg_root / SNAPSHOT_PROM).read_text()
    assert not (wg_root / SNAPSHOT_OUT).exists()


def test_a_failed_integrity_check_publishes_ok_zero_and_keeps_the_old_snapshot(
    tmp_path,
):
    script, wg_root, _log, env = _snapshot_fixture(tmp_path, integrity="corrupt")
    previous = wg_root / SNAPSHOT_OUT
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"the snapshot from a minute ago")
    prom = wg_root / SNAPSHOT_PROM
    prom.parent.mkdir(parents=True)
    prom.write_text(
        "wg_vpn_snapshot_timestamp_seconds 1700000000\nwg_vpn_snapshot_ok 1\n"
    )
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "wg_vpn_snapshot_ok 0" in prom.read_text()
    assert previous.read_bytes() == b"the snapshot from a minute ago"
    assert not previous.with_name("wg-easy.db.tmp").exists()


def test_a_failed_snapshot_backup_leaves_no_copy_behind(tmp_path):
    """The destination of .backup is a key-bearing file; a run that gives up half
    way through it must not leave it in a shared directory."""
    script, wg_root, _log, env = _snapshot_fixture(tmp_path, backup_fails=True)
    previous = wg_root / SNAPSHOT_OUT
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"the snapshot from a minute ago")
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "wg_vpn_snapshot_ok 0" in (wg_root / SNAPSHOT_PROM).read_text()
    assert previous.read_bytes() == b"the snapshot from a minute ago"
    assert not previous.with_name("wg-easy.db.tmp").exists()


def test_a_failed_snapshot_run_keeps_the_last_good_timestamp(tmp_path):
    """The staleness rule counts from wg_vpn_snapshot_timestamp_seconds, so a run
    that fails every minute and stamps the clock every time would hide itself."""
    script, wg_root, _log, env = _snapshot_fixture(tmp_path, backup_fails=True)
    prom = wg_root / SNAPSHOT_PROM
    prom.parent.mkdir(parents=True)
    prom.write_text(
        "wg_vpn_snapshot_timestamp_seconds 1700000000\nwg_vpn_snapshot_ok 1\n"
    )
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    text = prom.read_text()
    assert "wg_vpn_snapshot_ok 0" in text
    assert "wg_vpn_snapshot_timestamp_seconds 1700000000" in text


def test_setup_places_the_snapshot_script_its_units_and_its_directory(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("setup", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    script = root / "usr/local/lib/wg-vpn/wg-snapshot.sh"
    assert script.stat().st_mode & 0o777 == 0o755
    assert (root / "var/lib/wg-easy-sync").is_dir()
    service = root / "etc/systemd/system/wg-vpn-snapshot.service"
    assert "ExecStart=/usr/local/lib/wg-vpn/wg-snapshot.sh" in service.read_text()
    timer = root / "etc/systemd/system/wg-vpn-snapshot.timer"
    assert "OnCalendar=*:0/1" in timer.read_text()
    assert "Persistent=true" in timer.read_text()


def test_the_snapshot_makes_its_directories_at_the_modes_setup_declares(tmp_path):
    """`umask 077` is what keeps the copy unreadable while it is written, and it
    also governs every directory the script creates. A directory made 0700 leaves
    node-exporter unable to read the textfile it is waiting for, which is the
    silent metric the alert watches; the two directories therefore name their
    modes instead of taking the umask."""
    script, wg_root, _log, env = _snapshot_fixture(tmp_path)
    textfile = wg_root / "var/lib/node-exporter/textfile"
    sync_dir = wg_root / "var/lib/wg-easy-sync"
    assert not textfile.exists() and not sync_dir.exists()

    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)

    assert out.returncode == 0, out.stderr
    assert sync_dir.stat().st_mode & 0o777 == 0o750
    assert textfile.stat().st_mode & 0o777 == 0o755
    assert textfile.parent.stat().st_mode & 0o777 == 0o755


def test_the_sync_makes_its_directories_at_the_modes_setup_declares(tmp_path):
    script, root, _logs, env = _sync_fixture(tmp_path, snapshot="b", force=True)
    sync_dir = root / "var/lib/wg-easy-sync"
    textfile = root / "var/lib/node-exporter/textfile"
    shutil.rmtree(sync_dir)

    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)

    assert out.returncode == 0, out.stderr
    assert sync_dir.stat().st_mode & 0o777 == 0o750
    assert textfile.stat().st_mode & 0o777 == 0o755
    assert textfile.parent.stat().st_mode & 0o777 == 0o755


def test_a_snapshot_copy_owned_by_another_account_is_named(tmp_path):
    """The copy is 0640 root:wg-sync on the host. A test that is not root cannot
    hand its own file to another account, so the expected owner is what moves:
    `verify` compares what stat reads with the one declared and names the
    difference, on the directory and on the copy."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    directory = root / "var/lib/wg-easy-sync"
    copy = directory / "wg-easy.db"
    copy.write_bytes(b"SQLite format 3\x00")
    copy.chmod(0o640)
    directory.chmod(0o750)
    owner = f"{copy.owner()}:{copy.group()}"

    out = run(
        "verify",
        "rbp1",
        root=root,
        env=unit_state(tmp_path) | {"PI_WG_SYNC_OWNER": "root:root"},
    )

    assert out.returncode == 1
    for path in (directory, copy):
        assert f"DIFFERS {path} is owned by {owner}, expected root:root" in out.stdout


def test_the_two_vpn_scripts_read_the_stack_path_from_one_place():
    """Both templates typed the stack directory as a literal while hosts-pi.sh
    derives it from HUMAN_USER, so a moved stack would have left one of them
    reading a database that is not there. The database comes from WG_DB and the
    compose file from STACK_DIR, so changing STACK_DIR moves both scripts."""
    out = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; STACK_DIR=/srv/elsewhere/dockers; WG_DB="$STACK_DIR/db/x.db"; '
            "desired_snapshot; desired_sync",
            "bash",
            str(SCRIPT),
        ],
        capture_output=True,
        text=True,
    )

    assert out.returncode == 0, out.stderr
    assert out.stdout.count('DB="$WG_ROOT/srv/elsewhere/dockers/db/x.db"') == 2
    assert 'STACK_DIR="/srv/elsewhere/dockers"' in out.stdout
    assert '"$STACK_DIR/docker-compose.yml"' in out.stdout
    assert "/home/vronteix/dockers" not in out.stdout


SYSTEMCTL_STUB = """#!/bin/bash
printf '%s\\n' "$*" >> "$SYSTEMCTL_LOG"
case "$1" in
  is-enabled)
    for unit in ${UNITS_RUNTIME:-}; do
      [ "$unit" = "$2" ] && { echo enabled-runtime; exit 0; }
    done
    echo enabled
    exit 0
    ;;
  is-active)
    for unit in ${UNITS_INACTIVE:-}; do
      [ "$unit" = "$3" ] && exit 3
    done
    exit 0
    ;;
esac
exit 0
"""


def unit_state(tmp_path, *, inactive=(), runtime=()):
    """The environment that stands a recorder in for systemctl, the seam
    PI_SYSTEMCTL gives the unit checks. Every unit answers enabled; the ones
    named in `inactive` answer the way a stopped unit does, exit 3, and the ones
    in `runtime` answer `enabled-runtime`, which is enabled only until a reboot."""
    bindir = tmp_path / "unit-bin"
    bindir.mkdir(exist_ok=True)
    stub = bindir / "systemctl"
    stub.write_text(SYSTEMCTL_STUB)
    stub.chmod(0o755)
    return {
        "PI_SYSTEMCTL": str(stub),
        "SYSTEMCTL_LOG": str(tmp_path / "systemctl.log"),
        "UNITS_INACTIVE": " ".join(inactive),
        "UNITS_RUNTIME": " ".join(runtime),
    }


def test_a_timer_enabled_only_until_the_next_boot_is_named(tmp_path):
    """`is-enabled` exits 0 for `enabled-runtime` too: the unit was armed by
    `enable --now --runtime` and is gone after a reboot, which is the failure the
    check exists for. The printed state decides, not the exit code."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    out = run(
        "verify",
        "rbp1",
        root=root,
        env=unit_state(tmp_path, runtime=["wg-vpn-sync.timer"]),
    )
    assert out.returncode == 1
    assert (
        "DIFFERS the sync timer is not enabled (systemd says 'enabled-runtime')"
        in out.stdout
    ), out.stdout


def test_an_enabled_but_stopped_snapshot_timer_is_named(tmp_path):
    """`is-enabled` is the half a stopped unit passes: the timer starts at the
    next boot and never in this one, so the copy stops advancing in silence."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    out = run(
        "verify", "rbp0", root=root, env=unit_state(tmp_path, inactive=["wg-vpn-snapshot.timer"])
    )
    assert out.returncode == 1
    assert "DIFFERS the snapshot timer is not active" in out.stdout
    assert "DIFFERS the snapshot timer is not enabled" not in out.stdout


def test_an_enabled_but_stopped_sync_timer_is_named(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    out = run(
        "verify", "rbp1", root=root, env=unit_state(tmp_path, inactive=["wg-vpn-sync.timer"])
    )
    assert out.returncode == 1
    assert "DIFFERS the sync timer is not active" in out.stdout
    assert "DIFFERS the sync timer is not enabled" not in out.stdout


def test_an_enabled_but_stopped_keepalived_is_named(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    out = run(
        "verify", "rbp0", root=root, env=unit_state(tmp_path, inactive=["keepalived"])
    )
    assert out.returncode == 1
    assert "DIFFERS the keepalived unit is not active" in out.stdout
    assert "DIFFERS the keepalived unit is not enabled" not in out.stdout


def test_an_enabled_but_stopped_backup_timer_is_named(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    out = run(
        "verify", "rbp0", root=root, env=unit_state(tmp_path, inactive=["pi-backup.timer"])
    )
    assert out.returncode == 1
    assert "DIFFERS the pi-backup.timer is not active" in out.stdout
    assert "DIFFERS the pi-backup.timer is not enabled" not in out.stdout


def test_a_snapshot_copy_another_account_can_read_is_named_and_repaired(tmp_path):
    """The copy holds every peer's private key. 0640 root:wg-sync is what the
    snapshot publishes, and a run that finds 0644 is a local account that can
    own every tunnel."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    copy = root / "var/lib/wg-easy-sync/wg-easy.db"
    copy.write_bytes(b"SQLite format 3\x00")
    copy.chmod(0o644)

    out = run("verify", "rbp0", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {copy} mode 644, expected 640" in out.stdout

    repaired = run("setup", "rbp0", root=root)

    assert repaired.returncode == 0, repaired.stderr
    assert copy.stat().st_mode & 0o777 == 0o640
    assert f"snapshot: {copy} mode -> 640" in repaired.stdout


def test_a_sync_directory_another_account_can_read_is_named_and_repaired(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    directory = root / "var/lib/wg-easy-sync"
    assert directory.stat().st_mode & 0o777 == 0o750
    directory.chmod(0o755)

    out = run("verify", "rbp0", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {directory} mode 755, expected 750" in out.stdout

    repaired = run("setup", "rbp0", root=root)

    assert repaired.returncode == 0, repaired.stderr
    assert directory.stat().st_mode & 0o777 == 0o750
    assert f"snapshot: {directory} mode -> 750" in repaired.stdout


SYNC_HEADER = "--- /usr/local/lib/wg-vpn/wg-sync.sh\n"
SYNC_DB = "home/vronteix/dockers/config/wg-easy.db"
SYNC_STAMP = "var/lib/wg-easy-sync/last-installed"
SYNC_PROM = "var/lib/node-exporter/textfile/wg-vpn-sync.prom"
SYNC_STATE = "run/wg-vpn/vrrp.state"
SYNC_TABLES = (
    "clients_table",
    "hooks_table",
    "interfaces_table",
    "user_configs_table",
    "users_table",
)


def sync_script(tmp_path):
    block = rendered_section("rbp1", SYNC_HEADER)
    path = tmp_path / "wg-sync.sh"
    path.write_text(block)
    path.chmod(0o755)
    return path


# The fingerprint is `select <columns> from <table> order by <key>` piped to
# sha256sum, so the stub answers each query from a row file beside the database
# and lets the real sha256sum do the hashing. Two databases with the same rows
# then hash the same, which is what a stamp is. The query itself is logged, so a
# test can read the column list and the ordering key the script actually sent.
SQLITE_SYNC_STUB = """#!/bin/bash
printf '%s\\n' "$*" >> "$SQLITE_LOG"
case "$*" in
  *integrity_check*) echo ok ;;
  *)
    db="$2"; query="$3"
    table="$(printf '%s' "$query" | sed -n 's/.* from \\([a-z_]*\\) order by.*/\\1/p')"
    if [ -f "$db.rows.$table" ]; then cat "$db.rows.$table"; fi
    ;;
esac
"""

SSH_SYNC_STUB = """#!/bin/bash
printf '%s\\n' "$*" >> "$SSH_LOG"
if [ -n "${SSH_FAIL:-}" ]; then exit 1; fi
cat "$SSH_SNAPSHOT"
# The fake sqlite3 answers from row files beside a database, so the fetched copy
# needs its own: `cat` alone would land a database whose every table reads empty.
for t in $SYNC_TABLES; do
  [ -f "$SSH_SNAPSHOT.rows.$t" ] && cp "$SSH_SNAPSHOT.rows.$t" "$DL.rows.$t"
done
"""

DOCKER_SYNC_STUB = """#!/bin/bash
printf '%s\\n' "$*" >> "$DOCKER_LOG"
case "$*" in
  *"ps --status running --services"*)
    # A host whose Panel is up answers with its service name; DOCKER_PANEL_STOPPED
    # is the `docker compose start` that failed and left the container down.
    [ -n "${DOCKER_PANEL_STOPPED:-}" ] || printf 'wg-easy\\n' ;;
  *"start wg-easy"*)
    [ -z "${DOCKER_START_FAILS:-}" ] ;;
esac
"""


def _sync_rows(base, marker):
    """Write one row file per table. `marker` is a string for all five, or a dict
    of table to marker so a test can move exactly one table."""
    for table in SYNC_TABLES:
        value = marker[table] if isinstance(marker, dict) else marker
        pathlib.Path(f"{base}.rows.{table}").write_text(f"1|{value}\n")


def _sync_fingerprint(marker):
    """The stamp the script must write for a database whose rows say `marker`."""
    lines = []
    for table in SYNC_TABLES:
        value = marker[table] if isinstance(marker, dict) else marker
        digest = hashlib.sha256(f"1|{value}\n".encode()).hexdigest()
        lines.append(f"{table} {digest}\n")
    return "".join(lines)


def _sync_fixture(
    tmp_path, *, local="a", snapshot="a", stamp="a", vrrp="backup", force=False
):
    """A WG_ROOT with the Panel's database, the authority's copy of it, and three
    stubs first on PATH: sqlite3 reads row files beside each database, ssh hands
    over the authority's copy, docker only records that it was called. No
    network and no container, which is what makes the refusal and the swap
    testable at all."""
    script = sync_script(tmp_path)
    root = tmp_path / "pi"
    db = root / SYNC_DB
    db.parent.mkdir(parents=True)
    db.write_bytes(b"SQLite format 3\x00the local database")
    _sync_rows(db, local)
    authority = tmp_path / "authority.db"
    authority.write_bytes(b"SQLite format 3\x00the authority database")
    _sync_rows(authority, snapshot)
    if stamp is not None:
        stamp_path = root / SYNC_STAMP
        stamp_path.parent.mkdir(parents=True, exist_ok=True)
        stamp_path.write_text(_sync_fingerprint(stamp))
    state = root / SYNC_STATE
    state.parent.mkdir(parents=True)
    state.write_text(vrrp + "\n")

    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (
        ("sqlite3", SQLITE_SYNC_STUB),
        ("ssh", SSH_SYNC_STUB),
        ("docker", DOCKER_SYNC_STUB),
    ):
        stub = bindir / name
        stub.write_text(body)
        stub.chmod(0o755)
    logs = {
        "sqlite": tmp_path / "sqlite.log",
        "ssh": tmp_path / "ssh.log",
        "docker": tmp_path / "docker.log",
    }
    for log in logs.values():
        log.write_text("")
    env = dict(
        os.environ,
        PATH=f"{bindir}:{os.environ['PATH']}",
        WG_ROOT=str(root),
        SQLITE_LOG=str(logs["sqlite"]),
        SSH_LOG=str(logs["ssh"]),
        SSH_SNAPSHOT=str(authority),
        SYNC_TABLES=" ".join(SYNC_TABLES),
        DL=str(root / "var/lib/wg-easy-sync/incoming.db"),
        DOCKER_LOG=str(logs["docker"]),
    )
    if force:
        env["WG_SYNC_FORCE"] = "1"
    return script, root, logs, env


def test_the_sync_refuses_when_the_standby_was_edited(tmp_path):
    """A change made on the standby is named, not erased: the operator decides.
    Only the table that moved is named — a message listing all five would send
    the operator looking at four tables that agree."""
    moved = {table: "a" for table in SYNC_TABLES}
    moved["clients_table"] = "edited"
    script, root, logs, env = _sync_fixture(
        tmp_path, local=moved, snapshot="a", stamp="a"
    )
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "wg_vpn_sync_diverged 1" in (root / SYNC_PROM).read_text()
    assert "docker" not in logs["docker"].read_text()
    assert "clients_table" in out.stderr  # the table that moved
    for table in SYNC_TABLES:
        if table != "clients_table":
            assert table not in out.stderr, table


def test_the_fingerprint_asks_for_the_columns_the_design_names(tmp_path):
    """`updated_at` is the one column a panel login can rewrite, so it is out of
    the users' line: a login on either host would otherwise read as divergence and
    either refuse forever or restart the panel for nothing."""
    script, root, logs, env = _sync_fixture(tmp_path)
    subprocess.run([str(script)], capture_output=True, text=True, env=env)
    queries = logs["sqlite"].read_text()
    for table, key in (
        ("clients_table", "id"),
        ("hooks_table", "id"),
        ("interfaces_table", "name"),
        ("user_configs_table", "id"),
        ("users_table", "id"),
    ):
        assert f" from {table} order by {key};" in queries, table
    users = [line for line in queries.splitlines() if " from users_table " in line]
    assert users, "users_table was never queried"
    assert "updated_at" not in users[0]
    assert "username" in users[0]  # the columns still describe the account


def test_the_sync_installs_a_changed_snapshot_and_records_it(tmp_path):
    """The stamp is how the next run knows what this host last agreed with."""
    script, root, logs, env = _sync_fixture(
        tmp_path, local="a", snapshot="b", stamp="a"
    )
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert "docker" in logs["docker"].read_text()  # stop/start around the swap
    assert "stop wg-easy" in logs["docker"].read_text()
    assert "start wg-easy" in logs["docker"].read_text()
    stamp = root / SYNC_STAMP
    assert stamp.read_text().split()[0] == "clients_table"
    assert stamp.read_text() == _sync_fingerprint("b")
    assert "wg_vpn_sync_ok 1" in (root / SYNC_PROM).read_text()
    assert (root / SYNC_DB).read_bytes() == (tmp_path / "authority.db").read_bytes()


def test_the_sync_does_nothing_when_nothing_changed(tmp_path):
    """Restarting the Panel on a host every minute is how a tunnel drops. The run
    still asks Docker whether the Panel is up — that is the repair — but starts
    and stops nothing."""
    script, root, logs, env = _sync_fixture(tmp_path)
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    docker = logs["docker"].read_text()
    assert "stop wg-easy" not in docker
    assert "start wg-easy" not in docker
    assert "wg_vpn_sync_ok 1" in (root / SYNC_PROM).read_text()
    assert "wg_vpn_sync_diverged 0" in (root / SYNC_PROM).read_text()


def test_a_run_with_nothing_to_install_starts_a_panel_left_stopped(tmp_path):
    """The install writes the stamp before it starts the Panel, so a start that
    failed leaves every later run on the nothing-changed path — which reported
    `ok 1` over a standby that answered no tunnel until a failover found it."""
    script, root, logs, env = _sync_fixture(tmp_path)
    env["DOCKER_PANEL_STOPPED"] = "1"
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert "start wg-easy" in logs["docker"].read_text()
    assert "stop wg-easy" not in logs["docker"].read_text(), (
        "nothing was installed, so the Panel was never stopped"
    )
    assert "wg_vpn_sync_ok 1" in (root / SYNC_PROM).read_text()


def test_a_panel_that_will_not_start_is_published_as_a_failure(tmp_path):
    """The one failure the operator has to see now: the copy is current and the
    Panel that serves it is down. A run that reported healthy here would stay
    invisible until the address moved, and a run that stamped the clock would
    hide it from the staleness rule as well."""
    script, root, logs, env = _sync_fixture(tmp_path)
    prom = root / SYNC_PROM
    prom.parent.mkdir(parents=True, exist_ok=True)
    prom.write_text("wg_vpn_sync_timestamp_seconds 1700000000\n")
    env["DOCKER_PANEL_STOPPED"] = "1"
    env["DOCKER_START_FAILS"] = "1"
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 1
    assert "would not start" in out.stderr
    written = prom.read_text()
    assert "wg_vpn_sync_ok 0" in written
    assert "wg_vpn_sync_timestamp_seconds 1700000000" in written, (
        "a failure must leave the timestamp the staleness rule counts from"
    )


def test_the_sync_defers_while_this_host_holds_the_address(tmp_path):
    """A master stops its own Panel to install a copy: that drops the tunnel."""
    script, root, logs, env = _sync_fixture(tmp_path, vrrp="master", snapshot="b")
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert "docker" not in logs["docker"].read_text()
    assert logs["ssh"].read_text() == "", "the address holder fetches nothing"


def test_the_fetch_never_asks_for_a_pty(tmp_path):
    """A pty rewrites a binary database on the way through, and ssh asks for one
    whenever a person runs the script from an interactive session — which is how
    the first by-hand run on rbp1 went ("PTY allocation request failed", harmless
    only because the authority refuses a pty)."""
    script, root, logs, env = _sync_fixture(tmp_path)
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    ssh_calls = logs["ssh"].read_text().splitlines()
    assert ssh_calls, "the fetch never ran"
    assert " -T " in f" {ssh_calls[0]} ", ssh_calls[0]


def test_a_second_run_waits_for_the_one_holding_the_lock(tmp_path):
    """Both runs stop the Panel and swap the database, and both write the same
    `incoming.db`: on rbp1 the timer's refusal deleted the fetched copy under the
    by-hand `--force` run, which then reported that the database the authority
    sent could not be read. The second run waits instead of skipping, so a
    `--force` typed during the tick still does its copy."""
    script, root, logs, env = _sync_fixture(tmp_path)
    lock = root / "var/lib/wg-easy-sync/sync.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    ready = tmp_path / "held"
    holder = subprocess.Popen(
        ["flock", str(lock), "bash", "-c", 'echo held > "$1"; sleep 10', "bash", str(ready)]
    )
    waiter = None
    try:
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        assert ready.exists(), "the lock holder never started"
        waiter = subprocess.Popen(
            [str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
        )
        time.sleep(1)
        assert waiter.poll() is None, "the second run did not wait for the lock"
        assert logs["ssh"].read_text() == "", "it fetched while another run held the lock"
        assert logs["docker"].read_text() == ""
        assert not (root / SYNC_PROM).exists(), "it published while it held no lock"
    finally:
        holder.kill()
        holder.wait()
    out, err = waiter.communicate(timeout=30)
    assert waiter.returncode == 0, err
    assert logs["ssh"].read_text() != "", "the run the lock released does its fetch"
    assert "wg_vpn_sync_ok 1" in (root / SYNC_PROM).read_text()


def test_a_run_that_waits_out_the_lock_fails_and_publishes_nothing(tmp_path):
    """A `--force` typed while a wedged run holds the lock exits 1: the operator
    has to see that its copy did not happen. Nothing is published, because the
    run holding the lock is the one that records the result."""
    script, root, logs, env = _sync_fixture(tmp_path)
    env["WG_SYNC_LOCK_WAIT"] = "1"
    lock = root / "var/lib/wg-easy-sync/sync.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen(
        ["flock", str(lock), "bash", "-c", "sleep 10"]
    )
    try:
        time.sleep(0.2)
        out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    finally:
        holder.kill()
        holder.wait()
    assert out.returncode == 1
    assert "nothing done" in out.stderr
    assert logs["ssh"].read_text() == ""
    assert not (root / SYNC_PROM).exists()


def test_a_run_that_gives_up_the_lock_leaves_the_holders_copy_alone(tmp_path):
    """The fetched copy and the staged database are the holder's while it works.
    A waiter that timed out, or a wait cut short by Ctrl-C, must not unlink them:
    that is the deletion of `incoming.db` under rbp1's first forced run
    (2026-12-02), one layer up in the same script."""
    script, root, logs, env = _sync_fixture(tmp_path)
    env["WG_SYNC_LOCK_WAIT"] = "1"
    lock = root / "var/lib/wg-easy-sync/sync.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    in_flight = root / "var/lib/wg-easy-sync/incoming.db"
    in_flight.write_bytes(b"SQLite format 3\x00the holder's fetch")
    staged = pathlib.Path(f"{root / SYNC_DB}.tmp")
    staged.write_bytes(b"SQLite format 3\x00the holder's staged swap")
    holder = subprocess.Popen(["flock", str(lock), "bash", "-c", "sleep 10"])
    try:
        time.sleep(0.2)
        out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    finally:
        holder.kill()
        holder.wait()
    assert out.returncode == 1
    assert in_flight.read_bytes() == b"SQLite format 3\x00the holder's fetch"
    assert staged.read_bytes() == b"SQLite format 3\x00the holder's staged swap"


def test_the_forced_copy_overwrites_a_diverged_standby(tmp_path):
    """WG_SYNC_FORCE=1 is the operator accepting the local edit is lost."""
    script, root, logs, env = _sync_fixture(
        tmp_path, local="edited", snapshot="a", stamp="a", force=True
    )
    out = subprocess.run([str(script)], capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert "docker" in logs["docker"].read_text()
    assert (root / SYNC_DB).read_bytes() == (tmp_path / "authority.db").read_bytes()


def test_the_vpn_sync_verb_refuses_the_authority(tmp_path):
    """The verb runs where the pull belongs. On rbp0 it would dial the host
    itself through a key rbp0 does not hold, and stopping that panel is the one
    thing the design never does while it carries the address."""
    root = tmp_path / "rbp0"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    # The script is absent on the authority, so the refusal has to be the host
    # check and not a missing file.
    out = run("vpn-sync", "rbp0", root=root)
    assert out.returncode == 1
    assert "rbp0 is the authority" in out.stderr
    assert "run 'hosts-pi.sh setup" not in out.stderr


def test_the_key_drift_names_the_half_each_host_needs(tmp_path):
    """Neither half is written here. The private key belongs on the standby, the
    authorized_keys line on the authority; `setup` refuses without its own half,
    and `verify` names the one that is missing rather than both."""
    for host, missing, present in (
        ("rbp0", "var/lib/wg-sync/.ssh/authorized_keys", "etc/wg-sync/id_ed25519"),
        ("rbp1", "etc/wg-sync/id_ed25519", "var/lib/wg-sync/.ssh/authorized_keys"),
    ):
        root = tmp_path / host
        _pi_fixture(root)
        (root / missing).unlink()

        # A setup that ran anyway would leave a half-configured host: the reason
        # the design makes this a refusal and not a warning.
        out = run("setup", host, root=root)
        assert out.returncode == 1
        assert f"MISSING {root / missing}" in out.stdout, out.stdout

        _plant_sync_keys(root)
        assert run("setup", host, root=root).returncode == 0
        if host == "rbp1":  # only the standby carries the pull
            script = root / "usr/local/lib/wg-vpn/wg-sync.sh"
            assert script.stat().st_mode & 0o777 == 0o755
            timer = root / "etc/systemd/system/wg-vpn-sync.timer"
            assert "OnCalendar=*:0/1" in timer.read_text()
        assert (root / "etc/wg-sync").stat().st_mode & 0o777 == 0o700

        (root / missing).unlink()
        out = run("verify", host, root=root)
        assert out.returncode == 1
        assert f"MISSING {root / missing}" in out.stdout, out.stdout
        assert str(root / present) not in out.stdout


def test_verify_names_each_option_an_authorized_keys_line_has_lost(tmp_path):
    """The line is operator-written and it is the whole of what `wg-sync` may do:
    one forced `cat`, from the standby, with `restrict` closing the rest. A line
    that lost one option is a shell on the host that holds every peer's key, and
    only the option that is gone should be named. The options are read as tokens,
    so one written into the trailing comment does not stand in for a missing one,
    and a second line is a key the account accepts without saying so."""
    root = tmp_path / "rbp0"
    _pi_fixture(root)
    assert run("setup", "rbp0", root=root).returncode == 0
    keys = root / "var/lib/wg-sync/.ssh/authorized_keys"
    assert keys.read_text() == SYNC_AUTH_LINE
    assert run("verify", "rbp0", root=root).returncode == 0

    for broken, message in (
        (
            SYNC_AUTH_LINE.replace("restrict,", ""),
            "expected exactly one restrict option, found 0",
        ),
        (
            SYNC_AUTH_LINE.replace(
                'command="/bin/cat /var/lib/wg-easy-sync/wg-easy.db",', ""
            ),
            'expected exactly one forced command '
            '(command="/bin/cat /var/lib/wg-easy-sync/wg-easy.db"), found 0',
        ),
        (
            SYNC_AUTH_LINE.replace('from="192.168.1.38"', 'from="192.168.1.99"'),
            'expected exactly one from="192.168.1.38", found 0',
        ),
        (
            SYNC_AUTH_LINE.replace(',from="192.168.1.38"', ""),
            'expected exactly one from="192.168.1.38", found 0',
        ),
        (
            SYNC_AUTH_LINE + "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5 second@key\n",
            "holds 2 key lines, expected the one restricted line",
        ),
        # The options moved into the trailing comment: a substring test reads
        # them, sshd does not, so the bare line has to be named as bare.
        (
            'restrict ssh-ed25519 AAAAC3NzaC1lZDI1NTE5 wg-sync@rbp1 '
            'from="192.168.1.38" command="/bin/cat /var/lib/wg-easy-sync/wg-easy.db"\n',
            "expected exactly one forced command",
        ),
        # sshd runs the first `command=` it parses, so a second one is a forced
        # command that is not the snapshot's, whatever else the line carries.
        (
            'command="/bin/cat /etc/passwd",restrict,'
            'command="/bin/cat /var/lib/wg-easy-sync/wg-easy.db",'
            'from="192.168.1.38" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5 wg-sync@rbp1\n',
            'carries an option the restricted line does not use '
            '(command="/bin/cat /etc/passwd")',
        ),
    ):
        keys.write_text(broken)
        out = run("verify", "rbp0", root=root)
        assert out.returncode == 1, broken
        assert f"DIFFERS {keys}: {message}" in out.stdout, out.stdout

    keys.write_text(SYNC_AUTH_LINE)
    assert run("verify", "rbp0", root=root).returncode == 0


def test_the_authority_carries_no_sync_timer(tmp_path):
    """Only the standby pulls. On the authority the account the script dials is
    the host itself and its key is not there, so every minute would publish a
    failed run and raise the staleness alert against the host that is working."""
    root = tmp_path / "rbp0"
    _pi_fixture(root)
    units = (
        "usr/local/lib/wg-vpn/wg-sync.sh",
        "etc/systemd/system/wg-vpn-sync.service",
        "etc/systemd/system/wg-vpn-sync.timer",
    )

    rendered = run("render", "rbp0")
    assert rendered.returncode == 0, rendered.stderr
    assert "--- /usr/local/lib/wg-vpn/wg-sync.sh\n" not in rendered.stdout, "rendered"
    assert "the authority, and only the standby pulls" in rendered.stdout

    assert run("setup", "rbp0", root=root).returncode == 0
    for unit in units:
        assert not (root / unit).exists(), unit

    for unit in units:  # what an older run left behind is the drift
        (root / unit).parent.mkdir(parents=True, exist_ok=True)
        (root / unit).write_text("planted\n")
    out = run("verify", "rbp0", root=root)
    assert out.returncode == 1
    assert "DIFFERS rbp0 is the authority and carries a sync unit" in out.stdout

    # Drift that only a hand could clear is worse than none: setup removes what
    # the authority must not carry, and the host converges.
    assert run("setup", "rbp0", root=root).returncode == 0
    for unit in units:
        assert not (root / unit).exists(), f"setup left {unit}"
    _plant_sync_keys(root)  # the authority's half is the authorized_keys line
    assert run("verify", "rbp0", root=root).returncode == 0


FLUENT_CONFIG_HEADER = "--- /home/vronteix/dockers/fluent-bit.conf\n"


def rendered_fluent_bit(host):
    """The Fluent Bit config block as render prints it."""
    return rendered_section(host, FLUENT_CONFIG_HEADER)


def test_the_edge_compose_runs_a_fluent_bit_shipper():
    """The FTL log has the rate-limit line and the exporter does not, so a
    shipper reads it on the host and pushes it to Loki. The pihole container has
    to expose the directory first: the log lives inside the container's own
    filesystem, not on a mounted volume."""
    compose = yaml.safe_load(
        (REPO / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
    )
    shipper = compose["services"]["fluent-bit"]
    assert shipper["image"].endswith("fluent/fluent-bit:5.2.3")
    assert "./logs/pihole:/var/log/pihole:ro" in shipper["volumes"]
    assert (
        "/usr/local/share/ca-certificates:/etc/ssl/internal-ca:ro"
    ) in shipper["volumes"]
    assert shipper["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in shipper["security_opt"]
    assert "./fluent-bit.conf:/fluent-bit/etc/fluent-bit.conf:ro" in shipper["volumes"]
    assert "./logs/pihole:/var/log/pihole" in compose["services"]["pihole"]["volumes"]


def test_the_shipper_config_keeps_only_rate_limit_lines_and_verifies_tls():
    """The query log is high volume and stays out; only the rate-limit lines are
    shipped, under a label set a rule can select on. TLS is verified against the
    internal root, never skipped."""
    config = rendered_fluent_bit("rbp0")
    assert "Path /var/log/pihole/FTL.log" in config
    assert "job=pihole-ftl" in config
    assert "host=rbp0" in config
    assert "@EDGE_HOST@" not in config
    assert "tls.ca_file /etc/ssl/internal-ca/ashulab-internal-ca.crt" in config
    assert "tls.verify On" in config
    assert "insecure_skip_verify" not in config
    assert "Rate-limiting|rate-limitation" in config
    # `log` is the tail record's key but not a value this output accepts; the
    # start-up check fails if it is used.
    assert "Drop_Single_Key raw" in config
    assert "Drop_Single_Key log" not in config
    # The second host names itself, so a rule can say which Pi answered.
    assert "host=rbp1" in rendered_fluent_bit("rbp1")


def test_setup_places_the_shipper_config_and_verify_names_a_different_one(tmp_path):
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    # The bind-mount sources exist before the stack starts, so the mount lands
    # on a directory and the log the shipper reads has a place.
    assert (stack / "logs/pihole").is_dir()
    assert (stack / "logs/fluent-bit").is_dir()
    placed = stack / "fluent-bit.conf"
    assert placed.read_text() == rendered_fluent_bit("rbp1")

    placed.write_text("[SERVICE]\n")
    out = run("verify", "rbp1", root=root)

    assert out.returncode == 1
    assert f"DIFFERS {placed}" in out.stdout


AUTOMATION_SUDOERS = "etc/sudoers.d/00-homelab-automation"
AUTOMATION_GRANT = "ansible ALL=(ALL) NOPASSWD: ALL"
AUTOMATION_HEADER = "--- /etc/sudoers.d/00-homelab-automation\n"


def test_setup_writes_the_automation_grant_when_it_is_absent(tmp_path):
    """Both Pis carry the ansible account, and the one passwordless grant lives in
    a file the Pi script did not write, check or carry. `setup` now writes it when
    the grant is missing, so a reflashed Pi that has not had the Ansible runs is
    still one `verify` away from saying so instead of looking converged."""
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
    """roles/automation writes the same line with its own header. A setup that
    rewrote it would make the two writers flip the file on every run, and a host
    that is correct would print `changed`."""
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
    path.chmod(0o640)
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
    """A broken sudoers takes every account's sudo away at once, including the
    run that is writing it. The validation has to sit inside the grant's own
    write, behind the PI_ROOT guard — the script already carries a second
    `visudo` for the `%admins` edit, so a bare search finds the wrong one."""
    text = SCRIPT.read_text()
    start = text.index("ensure_automation_sudoers() {")
    body = text[start:text.index("\n}", start)]
    assert "visudo -cf" in body
    assert body.index('-z "$ROOT"') < body.index("visudo -cf")


def test_setup_repairs_the_mode_of_the_automation_grant(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    path = root / AUTOMATION_SUDOERS
    path.write_text(f"{AUTOMATION_GRANT}\n")
    path.chmod(0o644)
    out = run("setup", "rbp1", root=root)
    assert out.returncode == 0, out.stdout + out.stderr
    assert path.stat().st_mode & 0o777 == 0o440
    assert f"sudo: set /{AUTOMATION_SUDOERS} to 0440" in out.stdout


def test_the_pi_and_the_ansible_layer_write_the_same_automation_grant():
    """The two records must not drift: the role owns the account and writes the
    grant, the Pi script repairs it when absent. One line, one account."""
    role = (REPO / "ansible/roles/automation/tasks/main.yml").read_text()
    variables = yaml.safe_load(
        (REPO / "ansible/inventory/group_vars/all.yml").read_text()
    )
    assert variables["automation_user"] == "ansible"
    assert "{{ automation_user }} ALL=(ALL) NOPASSWD: ALL" in role
    assert "dest: /etc/sudoers.d/00-homelab-automation" in role
    assert 'mode: "0440"' in role
    rendered = rendered_section("rbp0", AUTOMATION_HEADER)
    assert AUTOMATION_GRANT in rendered.splitlines()


def test_backup_and_restore_carry_the_automation_grant(tmp_path):
    """A reflash copy that loses the grant is not a reflash copy: until the Ansible
    runs, a restored Pi would have neither the account nor a record of what it is
    owed."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    backup = tmp_path / "backup"
    out = run("backup", str(backup), "rbp1", root=root)
    assert out.returncode == 0, out.stderr
    copied = backup / AUTOMATION_SUDOERS
    assert copied.exists(), "the grant left the reflash copy behind"
    (root / AUTOMATION_SUDOERS).unlink()
    out = run("restore", str(backup), "rbp1", root=root)
    assert out.returncode == 0, out.stdout + out.stderr
    restored = root / AUTOMATION_SUDOERS
    assert AUTOMATION_GRANT in restored.read_text().splitlines()
    assert restored.stat().st_mode & 0o777 == 0o440


def test_restore_refuses_a_symlinked_automation_grant(tmp_path):
    """restore runs as root against a tree that travelled on a stick. A symlink
    where the grant should be is not the grant, and following it would install
    whatever it points at."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    backup = tmp_path / "backup"
    assert run("backup", str(backup), "rbp1", root=root).returncode == 0
    copied = backup / AUTOMATION_SUDOERS
    copied.unlink()
    os.symlink("/etc/passwd", copied)
    out = run("restore", str(backup), "rbp1", root=root)
    assert out.returncode == 1
    assert "symlink" in out.stderr


RATE_PROM = "var/lib/node-exporter/textfile/pihole_client_rate.prom"
FTL_DB = "home/vronteix/dockers/etc-pihole/pihole-FTL.db"
RATE_SERVICE = "etc/systemd/system/pihole-client-rate.service"
RATE_TIMER = "etc/systemd/system/pihole-client-rate.timer"


def _rate_database(stack, rows):
    """The one table the producer reads. FTL's own `queries` view is wider, but
    the count needs only the client and the Unix timestamp; the fixture keeps the
    real column names so the SQL is the one the Pi runs."""
    database = stack / "etc-pihole/pihole-FTL.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS queries(timestamp INTEGER, client TEXT)"
    )
    connection.executemany(
        "INSERT INTO queries(timestamp, client) VALUES (?, ?)", rows
    )
    connection.commit()
    connection.close()
    return database


def test_rate_counts_each_client_over_one_full_minute(tmp_path):
    """The window is [now-120, now-60): exactly the minute FTL flushed and closed,
    so the count is the rate. A query in the newest, still-open minute and one
    older than the window must not be counted."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    now = int(time.time())
    _rate_database(
        stack,
        [
            (now - 110, "192.168.1.10"),
            (now - 70, "192.168.1.10"),
            (now - 90, "192.168.1.11"),
            (now - 30, "192.168.1.12"),  # the newest minute is not flushed yet
            (now - 150, "192.168.1.13"),  # older than the window
        ],
    )

    out = run("rate", root=root)
    assert out.returncode == 0, out.stderr
    prom = (root / RATE_PROM).read_text()
    lines = prom.splitlines()
    assert 'pihole_client_queries_per_minute{client="192.168.1.10"} 2' in lines
    assert 'pihole_client_queries_per_minute{client="192.168.1.11"} 1' in lines
    assert 'client="192.168.1.12"' not in prom
    assert 'client="192.168.1.13"' not in prom
    assert "pihole_client_rate_last_update_timestamp_seconds" in prom


def test_rate_writes_a_readable_file_and_leaves_no_temp(tmp_path):
    """node_exporter runs as `nobody`: a 0600 file or a 0700 directory is a
    textfile error and no series. The rename publishes one file and no temp."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    now = int(time.time())
    _rate_database(stack, [(now - 90, "10.0.0.5")])

    assert run("rate", root=root).returncode == 0

    textfile = root / "var/lib/node-exporter/textfile"
    prom = root / RATE_PROM
    assert prom.is_file()
    assert prom.stat().st_mode & 0o777 == 0o644, oct(prom.stat().st_mode)
    assert textfile.stat().st_mode & 0o777 == 0o755, oct(textfile.stat().st_mode)
    assert not list(textfile.glob("*.tmp"))


def test_rate_rewrites_the_whole_file_so_a_stopped_client_disappears(tmp_path):
    """A client that stops is a client that must leave the series: the file is
    rewritten whole each run, not appended to."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    now = int(time.time())
    database = _rate_database(
        stack, [(now - 90, "10.0.0.5"), (now - 90, "10.0.0.6")]
    )
    assert run("rate", root=root).returncode == 0
    assert 'client="10.0.0.5"' in (root / RATE_PROM).read_text()

    connection = sqlite3.connect(database)
    connection.execute("DELETE FROM queries")
    connection.execute(
        "INSERT INTO queries(timestamp, client) VALUES (?, ?)", (now - 90, "10.0.0.6")
    )
    connection.commit()
    connection.close()
    assert run("rate", root=root).returncode == 0

    prom = (root / RATE_PROM).read_text()
    assert 'client="10.0.0.5"' not in prom
    assert 'pihole_client_queries_per_minute{client="10.0.0.6"} 1' in prom


def test_rate_names_a_missing_database_and_writes_nothing(tmp_path):
    """A fresh host has no FTL database until Pi-hole first starts. The run has to
    name the path and leave the last good file alone, not publish an empty one."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    (root / FTL_DB).unlink()

    out = run("rate", root=root)

    assert out.returncode != 0
    assert str(root / FTL_DB) in out.stderr
    assert not (root / RATE_PROM).exists()


def test_rate_escapes_a_client_label_so_one_row_cannot_split_the_file(tmp_path):
    """The collector rejects the whole exposition for one malformed line, which
    would drop every series including the freshness gauge. A client value that
    somehow carries a newline and a quote is escaped into one label."""
    root = tmp_path / "pi"
    stack = _pi_fixture(root)
    now = int(time.time())
    _rate_database(stack, [(now - 90, 'bad\nclient"')])

    out = run("rate", root=root)

    assert out.returncode == 0, out.stderr
    prom = (root / RATE_PROM).read_text()
    metric_lines = [
        line
        for line in prom.splitlines()
        if line.startswith("pihole_client_queries_per_minute{")
    ]
    assert len(metric_lines) == 1
    assert 'client="bad\\nclient\\""' in metric_lines[0]
    assert "\n" not in metric_lines[0]
    assert "pihole_client_rate_last_update_timestamp_seconds" in prom


def test_verify_names_a_missing_ftl_database(tmp_path):
    """A host without FTL's long-term database publishes no rate at all, while
    every file `setup` wrote is still right. `verify` has to name the input."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0
    database = root / FTL_DB

    present = run("verify", "rbp1", root=root)
    assert present.returncode == 0, present.stdout + present.stderr
    assert "the rate producer has nothing to read" not in present.stdout

    database.unlink()
    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert f"MISSING {database}: the rate producer has nothing to read" in out.stdout


def test_setup_places_the_rate_units_and_verify_names_a_different_one(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("setup", "rbp1", root=root).returncode == 0

    service = root / RATE_SERVICE
    timer = root / RATE_TIMER
    assert service.is_file()
    assert timer.is_file()
    assert "ExecStart=/usr/local/sbin/hosts-pi.sh rate" in service.read_text()
    assert "OnCalendar=*:0/1" in timer.read_text()

    timer.write_text("[Timer]\nOnCalendar=*:0/5\n")

    out = run("verify", "rbp1", root=root)
    assert out.returncode == 1
    assert f"DIFFERS {timer}" in out.stdout


def test_render_prints_the_rate_units(tmp_path):
    out = run("render", "rbp1")

    assert out.returncode == 0, out.stderr
    assert "--- /etc/systemd/system/pihole-client-rate.service" in out.stdout
    assert "ExecStart=/usr/local/sbin/hosts-pi.sh rate" in out.stdout
    assert "--- /etc/systemd/system/pihole-client-rate.timer" in out.stdout
    assert "OnCalendar=*:0/1" in out.stdout
