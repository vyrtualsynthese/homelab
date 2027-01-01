# CrowdSec Centralized Allowlists Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the CAPI blocklist LAN whitelist from the deprecated `capi_whitelists_path` file to a centralized allowlist, keep the address list in git as a record, and prove the blocklist still cannot reach the LAN.

**Architecture:** The allowlist lives in the LAPI database and is created once with `cscli`; the chart stops rendering the file and its key, the runbook carries the eight values as the git record, and a test fails when that record and the postoverflow whitelist drift apart.

**Tech Stack:** CrowdSec 1.8.3 (chart 0.24.3), `cscli allowlists`, Helm values, pytest under `hack/tests/`, ArgoCD GitOps off `develop`.

**Spec:** `docs/superpowers/specs/2026-12-11-crowdsec-centralized-allowlists-design.md`

## Global Constraints

- Allowlist name is `homelab-lan`; it holds exactly `192.168.1.41`, `192.168.1.27`, `192.168.1.46`, `192.168.1.48`, `192.168.1.0/24`, `10.8.0.0/24`, `10.42.0.0/16`, `10.43.0.0/16`.
- Create the live allowlist **before** removing the file and key from git, so neither control is ever absent.
- The postoverflow whitelist `config.postoverflows.s01-whitelist` is **not** removed.
- Rebase onto `origin/develop` before the final checks and run the full suite on that tree.
- Commit messages use the repo's emoji prefix; a message with backticks is written with `git commit -F`.

## Review Focus

- The change is ordered: an allowlist that does not exist when the file is removed leaves the LAN bannable. Task 1 proves the allowlist before Task 2 removes the file.
- The drift test must fail when either list changes alone; it reads the runbook, not only the chart.
- After a DB rebuild from an empty claim, the allowlist is absent until the runbook command is re-run; the runbook step is the recovery.
- A missing `capi_whitelists_path` must not leave the engine reading a nonexistent file; Task 2 asserts the key is gone.
- The WAF now skips allowlisted LAN traffic; no repo test can prove a live posture, so the runbook states it and proof 5 keeps reading the decisions list.

---

### Task 0: Commit the spec and this plan

**Files:**
- Commit: `docs/superpowers/specs/2026-12-11-crowdsec-centralized-allowlists-design.md`
- Commit: `docs/superpowers/plans/2026-12-11-crowdsec-centralized-allowlists.md`

- [ ] **Step 1: Commit the design and plan**

```bash
git add docs/superpowers/specs/2026-12-11-crowdsec-centralized-allowlists-design.md docs/superpowers/plans/2026-12-11-crowdsec-centralized-allowlists.md
git commit -F - <<'MSG'
📝 docs(crowdsec): design the centralized allowlist migration
MSG
```

---

### Task 1: Create and prove the live allowlist

**Files:** none (live LAPI state).

**Interfaces:**
- Produces: the allowlist `homelab-lan` in the LAPI database, holding the eight values.

- [ ] **Step 1: Create the allowlist and add the values**

```bash
kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists create homelab-lan \
  -d "never create a decision for the LAN, the tunnel, the pods or a node"
kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists add homelab-lan \
  192.168.1.41 192.168.1.27 192.168.1.46 192.168.1.48 \
  192.168.1.0/24 10.8.0.0/24 10.42.0.0/16 10.43.0.0/16 \
  -d "the operator's own network"
```

- [ ] **Step 2: Prove the allowlist holds the eight values**

Run: `kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists inspect homelab-lan`
Expected: the header names `homelab-lan` and the table lists all eight values.

- [ ] **Step 3: Prove no CAPI decision falls in the four ranges**

Run:
`cscli decisions list` defaults to `--limit 100` and its JSON is a list of alert objects each holding a
`decisions` array, so ask for every decision and flatten:

```bash
kubectl -n security exec deploy/crowdsec-lapi -- cscli decisions list --origin CAPI --limit 0 -o json \
  | python3 -c '
import sys, json, ipaddress
d = json.load(sys.stdin)
vals = [x["value"] for a in d for x in a.get("decisions", [])]
nets = [ipaddress.ip_network(n) for n in ("192.168.1.0/24","10.8.0.0/24","10.42.0.0/16","10.43.0.0/16")]
def hit(v):
    try:
        a = ipaddress.ip_address(str(v)); return any(a in n for n in nets)
    except ValueError:
        return any(ipaddress.ip_network(str(v), strict=False).overlaps(n) for n in nets)
bad = [v for v in vals if hit(v)]
print("decisions:", len(vals), "bad:", bad)
raise SystemExit(1 if bad else 0)'
```
Expected: `decisions: <thousands>`, `bad: []`, exit 0.

---

### Task 2: Remove the deprecated blocklist file and key

**Files:**
- Modify: `cluster/helm/security/crowdsec/values.yaml` (delete `config.capi_whitelists.yaml`, delete `api.server.capi_whitelists_path`, correct the postoverflow comment that calls it a second file)
- Test: `hack/tests/test_crowdsec_chart.py`

**Interfaces:**
- Consumes: the live allowlist from Task 1 (already active).
- Produces: `config.yaml.local` without `capi_whitelists_path`; `config` without `capi_whitelists.yaml`.

- [ ] **Step 1: Replace the three CAPI-file tests with the absence tests**

In `hack/tests/test_crowdsec_chart.py`, delete `test_the_blocklist_cannot_insert_a_lan_address`,
`test_the_blocklist_filter_is_set_where_the_engine_reads_it` and
`test_the_two_whitelists_name_the_same_addresses`, and add:

```python
    def test_the_capi_whitelist_file_is_gone(self):
        # The blocklist filter is the centralized allowlist now. The deprecated
        # file and its key are removed rather than left inert: a file the engine
        # still reads is a second, silent control that can disagree.
        self.assertNotIn("capi_whitelists.yaml", self.crowdsec["config"])

    def test_the_deprecated_blocklist_key_is_gone(self):
        config = yaml.safe_load(self.crowdsec["config"]["config.yaml.local"])
        self.assertNotIn("capi_whitelists_path", config["api"]["server"])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py -k "capi_whitelist_file_is_gone or deprecated_blocklist_key_is_gone"`
Expected: FAIL — both keys are still present.

- [ ] **Step 3: Edit `values.yaml`**

- Delete the `capi_whitelists.yaml: |` block (the four `ips:` and four `cidrs:`) and the comment paragraph above it, keeping the postoverflow block intact.
- Delete `capi_whitelists_path: /etc/crowdsec_data/capi_whitelists.yaml` and its three comment lines under `api.server`.
- In the postoverflow comment that says the blocklist's boundary is "a second file for a reason", replace it with the new fact: the blocklist is filtered by the centralized allowlist `homelab-lan` in the LAPI database, recorded in `docs/runbooks/crowdsec.md`, so this list stays as the local-alert control and the address test.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/security/crowdsec/values.yaml hack/tests/test_crowdsec_chart.py
git commit -F - <<'MSG'
♻️ refactor(crowdsec): the blocklist whitelist is a centralized allowlist
MSG
```

---

### Task 3: Record the allowlist in the runbook and pin it with a drift test

**Files:**
- Modify: `docs/runbooks/crowdsec.md` (proof 5, the "What is where" row, the rebuild step, the WAF-bypass note)
- Test: `hack/tests/test_crowdsec_chart.py`

**Interfaces:**
- Consumes: the postoverflow whitelist in `values.yaml` (the addresses it already names).
- Produces: a fenced `yaml` block in the runbook holding `allowlist: homelab-lan` and `values:`.

- [ ] **Step 1: Write the failing drift test**

Add to `hack/tests/test_crowdsec_chart.py`:

```python
    def test_the_runbook_records_the_allowlist_the_postoverflow_names(self):
        # The allowlist lives in the LAPI database, so the runbook is the git
        # record of what it must contain. This fails when either list changes
        # alone, which is the only way the two can drift silently.
        post = yaml.safe_load(
            self.crowdsec["config"]["postoverflows"]["s01-whitelist"]["whitelist-lan.yaml"]
        )["whitelist"]
        text = (ROOT / "docs/runbooks/crowdsec.md").read_text()
        blocks = re.findall(r"```yaml\n(.*?)```", text, re.S)
        records = [b for b in blocks if "allowlist: homelab-lan" in b]
        self.assertEqual(len(records), 1)
        record = yaml.safe_load(records[0])
        self.assertEqual(set(record["values"]), set(post["ip"]) | set(post["cidr"]))
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py -k runbook_records`
Expected: FAIL — `len(records)` is 0.

- [ ] **Step 3: Rewrite proof 5 and add the record**

In `docs/runbooks/crowdsec.md`:

- Replace the `loaded capi whitelist` instructions with the allowlist check: `cscli allowlists inspect homelab-lan` names the eight values, then `cscli decisions list --origin CAPI --limit 0 -o json` still holds none in the four ranges (the JSON is grouped alerts; flatten `alert["decisions"]`). Keep the dated results (2026-11-27, 2026-12-08) with a note that they predate the migration.
- Add the record block and the re-create commands:

````markdown
```yaml
allowlist: homelab-lan
description: "never create a decision for the LAN, the tunnel, the pods or a node"
values:
  - 192.168.1.41
  - 192.168.1.27
  - 192.168.1.46
  - 192.168.1.48
  - 192.168.1.0/24
  - 10.8.0.0/24
  - 10.42.0.0/16
  - 10.43.0.0/16
```

```bash
kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists create homelab-lan \
  -d "never create a decision for the LAN, the tunnel, the pods or a node"
kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists add homelab-lan \
  192.168.1.41 192.168.1.27 192.168.1.46 192.168.1.48 \
  192.168.1.0/24 10.8.0.0/24 10.42.0.0/16 10.43.0.0/16 \
  -d "the operator's own network"
```
````

- State that the list lives in `crowdsec.db` (backed up nightly as `crowdsec-db-pvc`), so a restore keeps it and an empty rebuild needs the commands above.
- State the posture change: an allowlisted address also skips AppSec/WAF and bot detection, which is the accepted trade.
- Update the "What is where" row that names `capi_whitelists.yaml` to name the allowlist instead.
- Sweep for stale references: `grep -rn "capi_whitelists" docs/ cluster/` must name only the historical specs/plans and this runbook's dated proofs and migration note.

- [ ] **Step 4: Run the tests and the docs check**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py`
Expected: PASS.
Run: `hack/check-docs.sh --base origin/develop`
Expected: exit 0.

- [ ] **Step 5: Commit**

```bash
git add docs/runbooks/crowdsec.md hack/tests/test_crowdsec_chart.py
git commit -F - <<'MSG'
📝 docs(crowdsec): the allowlist is the blocklist filter, recorded in git
MSG
```

---

### Task 4: File the handbook record and hand over

**Files:** none in this repository.

**Interfaces:**
- Consumes: the decision in the spec and the proof from Tasks 1–3.
- Produces: one handbook task card, `blocked` by this card, in the handbook project's `Backlog`.

- [ ] **Step 1: File the handbook decision-record card**

Create a `task` card in project `handbook` (id 14), `Backlog` (155), priority 2, with a `blocked`
relation to card 933 and a `Docs:` line naming `handbook/docs/decisions/`. Its title:
"Record the CrowdSec centralized-allowlist decision". Body: what was decided, why, the WAF cost, and
that the addresses live in the homelab runbook.

- [ ] **Step 2: Rebase and run the full gate**

```bash
git fetch origin && git rebase origin/develop
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
hack/check-charts.sh
hack/check-app-version.sh
hack/check-docs.sh --base origin/develop
hack/check-exposure.sh
```
Expected: zero failures.

- [ ] **Step 3: Push and open the pull request against `develop`**

```bash
git push -u origin feature/crowdsec-centralized-allowlists
```
Open the PR against `develop` with the decision, the live proof, and the WAF cost in the body.

- [ ] **Step 4: Hand over card 933**

Post the handover comment (`PR:`, `Cards:`, `Memory:`, `Verification`, `Security:`, `Observability:`),
move to `Validation`, set `percent_done` 1.0, and run `audit.py --project 2 --task 933`.
