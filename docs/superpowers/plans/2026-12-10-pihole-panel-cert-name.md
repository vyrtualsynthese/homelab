# Pi-hole panel certificate names both names — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The two Pi-hole leaves also vouch for `pi.hole`, so neither panel reports `CERTIFICATE_DOMAIN_MISMATCH` while `pihole.settings` stays one file for both hosts.

**Architecture:** `hack/internal-cert.sh --host NAME` learns a repeatable `--alt NAME` that adds `DNS:NAME` to that leaf's SAN. The two Pi-hole leaves are re-minted with it, copied to the hosts, applied with `hosts-pi.sh setup`, and their pins re-exported into `hack/pihole/`.

**Tech Stack:** bash + OpenSSL (certificate minting), Docker Compose Pi-hole on the two edge Pis, pytest (text and end-to-end checks), the parity checker `hack/check_pihole_parity.py`.

**Spec:** `docs/superpowers/specs/2026-12-10-pihole-panel-cert-name-design.md`

## Global Constraints

- The leaf is signed by the existing internal CA in `~/.config/secrets/kub-local/`; never `--force-ca`.
- Combined PEM = certificate first, then key; the panel reads it as uid 1000 (`vronteix`).
- `pihole.settings` stays byte-identical on both hosts: no per-host placeholder, no `webserver.domain` line.
- `sudo` is not passwordless on the Pis: `setup` is run by the operator, one host at a time.
- Run the repo checks named in `AGENTS.md` §6 before the pull request; board card is [/tasks/1506](/tasks/1506).

## Review Focus

- A name added with `--alt` must appear in the certificate the panel actually serves, not only in the file on disk.
- Copying a new `pihole.pem` must not leave it unreadable to uid 1000; `setup` re-hands ownership, but the copy must not lock the panel out if it restarts before that.
- Re-exporting a pin must read the certificate the panel serves, not the file on the workstation.
- The two hosts must not restart together: `setup rbp1` waits for DNS, then `setup rbp0`.
- `--alt` must not leak into the cluster leaf's SAN or change it.

---

### Task 1: `--alt` on the host leaf, with a test

**Files:**
- Modify: `hack/internal-cert.sh:44-60` (arguments), `:107-141` (the `--host` branch)
- Test: `hack/tests/test_internal_cert.py`

**Interfaces:**
- Produces: `hack/internal-cert.sh --host <name> --alt <name> […]`, each `--alt` appended to the leaf's SAN as `DNS:<name>`.

- [ ] **Step 1: Write the failing test**

```python
def test_a_host_leaf_can_carry_a_second_name(tmp_path):
    """`--alt` puts a second DNS name in the leaf, and the SAN keeps the host name."""
    env = dict(os.environ, HOME=str(tmp_path))
    subprocess.run(["bash", str(REPO / "hack/internal-cert.sh")], env=env,
                   check=True, capture_output=True)
    subprocess.run(
        ["bash", str(REPO / "hack/internal-cert.sh"),
         "--host", "panel.example.kub.local", "--alt", "pi.hole"],
        env=env, check=True, capture_output=True,
    )
    pem = tmp_path / ".config/secrets/kub-local/panel.example.kub.local.pem"
    san = subprocess.run(
        ["openssl", "x509", "-in", str(pem), "-noout", "-ext", "subjectAltName"],
        check=True, capture_output=True, text=True).stdout
    assert "DNS:panel.example.kub.local" in san
    assert "DNS:pi.hole" in san
```

Add `import os`, `import subprocess` at the top of the file.

- [ ] **Step 2: Run it and see it fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_internal_cert.py`
Expected: FAIL — the script exits 2 on `--alt` (`unknown argument`).

- [ ] **Step 3: Implement `--alt`**

In `hack/internal-cert.sh`: declare `ALT_NAMES=()` beside `HOST_NAME`; add the case
`--alt) ALT_NAMES+=("${2:?--alt needs a name}"); shift 2 ;;`; in the `--host` branch build

```bash
host_san="DNS:$HOST_NAME"
for alt in "${ALT_NAMES[@]}"; do host_san="$host_san,DNS:$alt"; done
sign_leaf "$HOST_NAME" "$host_san" "$HOST_CRT" "$HOST_KEY"
```

and add `--alt NAME` to the usage header line under `--host`. A run with `--alt` and no `--host`
exits 2 with `--alt needs --host`, so the cluster leaf cannot gain a name by accident.

- [ ] **Step 4: Run it and see it pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_internal_cert.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add hack/internal-cert.sh hack/tests/test_internal_cert.py
git commit -m "🚀 feat(certs): let a host leaf carry a second name"
```

### Task 2: Name the new command where the mint is documented

**Files:**
- Modify: `ansible/pi/README.md` (the certificate section and the `certs/` row), `docs/runbooks/internal-ca.md` (the four `--host` commands and the Pi-hole paragraph), `ansible/playbooks/templates/runners/pihole.settings:81-89`, `ansible/pi/hosts-pi.sh:778-779` and `:2153-2156`

- [ ] **Step 1: Update the docs and the hints**

The Pi-hole commands read `hack/internal-cert.sh --host pihole-rbpX.kub.local --alt pi.hole`; each page says in one sentence why the second name is there (FTL's default `webserver.domain`), and that `webserver.domain` stays out of `pihole.settings` so the file remains one for both hosts.

- [ ] **Step 2: Run the documentation checks**

Run: `bash hack/check-docs.sh --base origin/develop`
Expected: exit 0.

- [ ] **Step 3: Commit**

```bash
git add ansible docs
git commit -m "📝 docs(pi): name pi.hole in the panel's leaf"
```

### Task 3: Mint, apply, re-pin, prove

**Files:**
- Modify: `hack/pihole/rbp0.pem`, `hack/pihole/rbp1.pem`

**Interfaces:**
- Consumes: `hack/internal-cert.sh --alt` from Task 1; the operator's `sudo ./hosts-pi.sh setup` per host.

- [ ] **Step 1: Mint both leaves and combine them**

```bash
hack/internal-cert.sh --host pihole-rbp0.kub.local --alt pi.hole
hack/internal-cert.sh --host pihole-rbp1.kub.local --alt pi.hole
for h in rbp0 rbp1; do
  cat ~/.config/secrets/kub-local/pihole-$h.kub.local.pem \
      ~/.config/secrets/kub-local/pihole-$h.kub.local-key.pem \
    > /tmp/opencode/pihole-$h.pem
done
```

- [ ] **Step 2: Copy each to its host**

Copy to `~/dockers/certs/pihole.pem` on `rbp0` (192.168.1.22) and `rbp1` (192.168.1.38) as `vronteix`, and read back the served name list from the file to confirm the two names are there.

- [ ] **Step 3: Operator applies, one host at a time**

Ask the operator for `sudo ./hosts-pi.sh setup rbp1`, then `rbp0`, from `/home/ansible/hosts/pi/` (or the installed script). After each, `dig @192.168.1.38` (or `.22`) must answer before the next host starts.

- [ ] **Step 4: Re-export both pins**

```bash
echo | openssl s_client -connect 192.168.1.22:443 2>/dev/null | openssl x509 > hack/pihole/rbp0.pem
echo | openssl s_client -connect 192.168.1.38:443 2>/dev/null | openssl x509 > hack/pihole/rbp1.pem
```

- [ ] **Step 5: Prove it**

`/api/info/messages` on both panels answers `"messages": []`; `python3 hack/check_pihole_parity.py` prints `result: OK`; `./hosts-pi.sh verify rbp0` and `rbp1` print no difference; `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests` passes.

- [ ] **Step 6: Commit the pins**

```bash
git add hack/pihole
git commit -m "⬆️ cert(pi): carry pi.hole in both panel leaves"
```
