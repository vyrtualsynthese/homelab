# Pi-hole panel exposure — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop the Pi-hole admin panel crossing the LAN in clear text: serve only HTTPS on 443 (the leaf from the internal CA is already installed), refuse every source subnet except the LAN, the tunnel and the masqueraded panel network, and stop opening plain port 80.

**Architecture:** Two config surfaces, one rendered per host by `hosts-pi.sh`. `pihole.settings` (rendered template, byte-identical on both Pis) owns the panel's own listen ports and ACL. The ufw rule set lives twice — `ansible/roles/firewall/vars/main.yml` (the record) and the `firewall_rule_table()` in `ansible/pi/hosts-pi.sh` (what a reflashed Pi applies) — and a test keeps them equal. Card #827 (wg-easy) is the twin; this is the Pi-hole half that D9 of the edge-dns design deferred.

**Tech Stack:** Ansible, a shell provisioning script (`hosts-pi.sh`), Pi-hole v6 (`FTLCONF_*` environment → `pihole.toml`), ufw, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-edge-dns-parity-design.md` (D9 and its "What this change does not do").

## Global Constraints

- Pi-hole v6 port flags: `s` = TLS, `o` = optional (bind failure is not fatal). A port without `s` is plain HTTP.
- Pi-hole v6 `webserver.acl`: comma-separated CIDRs, each prefixed `+` (allow) or `-` (deny); empty = allow all, non-empty = deny by default.
- Subnets: LAN `192.168.1.0/24`; tunnel `10.8.0.0/24` (`vpn_cidrs`); masqueraded peer source `172.30.0.0/24` (`panel_cidrs`), both in `ansible/inventory/group_vars/edge.yml`.
- The 443 leaf is already installed (`FTLCONF_webserver_tls_cert=/certs/pihole.pem`); this change touches neither the certificate nor its pin in `hack/check_pihole_parity.py`.
- Firewall comment text must never contain a `'` or `"` (ufw refuses the rule).
- No behaviour is applied by this branch: `hosts-pi.sh setup` and the firewall role run it on the hosts.

## Review Focus

- **Fail-closed on a missing certificate.** `443s` (not `443os`) makes FTL refuse to start its web server when the PEM is unreadable, rather than silently serving plaintext — the failure the 2026-11-26 `0600 root:root` leaf caused. The test pins the `s` flag.
- **The exporter and the parity check keep reaching the panel.** Both dial 443 from the LAN (exporter pod egresses as its node); the ACL must include `192.168.1.0/24` or the panel goes dark to monitoring. The ACL test asserts every source CIDR.
- **A VPN peer reaches the panel as `172.30.0.2`, not `10.8.0.0/24`.** wg-easy masquerades before it leaves; omitting `172.30.0.0/24` would cut remote admin off behind an ACL that reads complete. The ACL is derived from `edge.yml`, and the test compares against it.
- **Both firewall records move together.** Editing only `vars/main.yml` leaves a reflashed Pi opening 80; only `hosts-pi.sh` leaves the fleet definition disagreeing with the role. `test_the_pi_and_the_ansible_layer_allow_the_same_ports` is the gate.

---

### Task 1: The panel serves HTTPS only and refuses other subnets

**Files:**
- Modify: `ansible/playbooks/templates/runners/pihole.settings`
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Produces: `FTLCONF_webserver_port=443s` and `FTLCONF_webserver_acl=+192.168.1.0/24,+10.8.0.0/24,+172.30.0.0/24` in the shared settings.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_panel_closes_plain_http():
    """80 served the login and the session cookie in clear text. Serving only
    the secure 443 is fail-closed: an unreadable leaf stops the web server
    rather than falling back to plaintext."""
    settings = (REPO / "ansible/playbooks/templates/runners/pihole.settings").read_text()
    lines = settings.splitlines()
    assert "FTLCONF_webserver_port=443s" in lines
    assert not any(":80" in line or line.endswith("=80o") for line in lines
                   if line.startswith("FTLCONF_webserver_port="))


def test_the_panel_acl_names_the_lan_the_tunnel_and_the_panel_network():
    """Non-empty ACL denies by default, so every allowed source has to be
    listed. The exporter and the parity check arrive from the LAN; a VPN peer
    arrives masqueraded to 172.30.0.2, so `vpn_cidrs` alone would lock it out."""
    inventory = yaml.safe_load((REPO / "ansible/inventory/hosts.yml").read_text())["all"]["children"]
    lan = re.sub(r"\.\d+$", ".0/24", inventory["cluster"]["hosts"][next(iter(inventory["cluster"]["hosts"]))]["ansible_host"])
    edge = yaml.safe_load((REPO / "ansible/inventory/group_vars/edge.yml").read_text())
    expected = ",".join(f"+{cidr}" for cidr in [lan, *edge["vpn_cidrs"], *edge["panel_cidrs"]])
    settings = (REPO / "ansible/playbooks/templates/runners/pihole.settings").read_text()
    assert f"FTLCONF_webserver_acl={expected}" in settings.splitlines()
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "panel_closes or panel_acl" -v`
Expected: FAIL — the keys are absent from the template.

- [ ] **Step 3: Add the two keys to `pihole.settings`** (with a comment on each, matching the file's voice — the cert/ACL section sits after the `FTLCONF_webserver_tls_cert` key).

- [ ] **Step 4: Run to verify they pass**, then the whole file.

- [ ] **Step 5: Commit** `🔒 fix(pi): serve the Pi-hole panel on 443 only behind a LAN ACL`

### Task 2: The edge firewall stops opening port 80

**Files:**
- Modify: `ansible/roles/firewall/vars/main.yml`, `ansible/pi/hosts-pi.sh`
- Test: `hack/tests/test_pi_script.py`, `hack/tests/test_ansible_layer.py`

**Interfaces:**
- Consumes: 443 `lan`+`vpn` stays; 80 `lan` and 80 `vpn` are removed from both records.

- [ ] **Step 1: Write the failing test**

```python
def test_the_edge_rule_set_no_longer_opens_piholes_http_port():
    """80 is closed at the panel, so a rule for it filters nothing and reads
    as protection. 443 stays — Pi-hole is host-network, so it needs the rule."""
    rules = yaml.safe_load((REPO / "ansible/roles/firewall/vars/main.yml").read_text())["firewall_rules_edge"]
    ports = {rule.get("port") for rule in rules}
    assert 80 not in ports
    assert 443 in ports
```

- [ ] **Step 2: Run to verify it fails.**
- [ ] **Step 3: Remove the two `80` rows** from `firewall_rule_table()` in `hosts-pi.sh` and the two `port: 80` entries (and the mention of 80 in the section comment) in `vars/main.yml`; update the `443` comment to say the panel is HTTPS-only. Add `443|tcp|panel` to both records: a VPN peer's HTTPS reaches ufw as the masqueraded `172.30.0.2`, which only the DNS `panel` rules admitted, so the ACL's `+172.30.0.0/24` named a source ufw dropped — the same pattern as DNS.
- [ ] **Step 4: Run `test_pi_script.py` (whole) and `test_ansible_layer.py` — the parity test between the two records must stay green.**
- [ ] **Step 5: Commit** `🔒 fix(pi): stop opening the Pi-hole HTTP port in the edge firewall`

### Task 3: The pages that state the exposure say the new state

**Files:**
- Modify: `ansible/pi/README.md` (the "panel and API certificate" section), `docs/how-it-works/network.md` (the edge-Pis section), `docs/how-it-works/lan-and-firewall.md` (the edge table + the "host-network ports" paragraph)

- [ ] **Step 1: Update the three pages**: panel is HTTPS-only on 443 with a LAN/tunnel/panel ACL; the edge set opens 22, 53, 443 (no 80).
- [ ] **Step 2: Run `bash hack/check-docs.sh --base origin/develop`** — expect a clean pass (only the staleness report prints, and never fails).
- [ ] **Step 3: Run the full suite** `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`.
- [ ] **Step 4: Commit** `📝 docs: record the Pi-hole panel as HTTPS-only behind an ACL`
