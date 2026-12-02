# CrowdSec reads authentik's sign-in failures — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a failed authentik sign-in from a public address produce a CrowdSec decision, by running the agent on the node that writes the line and installing the parser that reads it.

**Architecture:** Two values changes and no template. The CrowdSec wrapper chart's agent stops being one Deployment on `streaming` and becomes a DaemonSet restricted to `streaming` and `nuc0`, mounting `/var/log/pods` beside `/var/log/traefik`, with a second `containerd` acquisition and the `firix/authentik` collection. authentik's server goes back to `info`, because `Created Event` — the line the parser reads — is logged at `INFO`, while the worker stays at `warning` for its deadlock runbook.

**Tech Stack:** Helm (chart `crowdsec` 0.24.3 / CrowdSec `v1.8.2`; chart `authentik` 2026.8.7), ArgoCD, Python `unittest` in `hack/tests`.

**Spec:** `docs/superpowers/specs/2026-11-27-crowdsec-coverage-design.md` — workstream B (§5). Workstreams A (§4) and C (§6) are not this plan.

## Global Constraints

- The LAN and the tunnel are never banned: `192.168.1.0/24`, `10.8.0.0/24`, `10.42.0.0/16`, `10.43.0.0/16` and the four node addresses stay in both whitelist files. Widening `allowed_ranges` is not widening what may be banned: it is the registration path only.
- `allowed_ranges` names the agent pods' node CIDRs and nothing else: `10.42.3.0/24` (`streaming`) and `10.42.2.0/24` (`nuc0`). Card #570 narrowed this on purpose; the comment beside it says why it has two entries now.
- The host mounts stay narrow: `/var/log/traefik` and `/var/log/pods`, read-only, and `hostVarLog` stays `false`.
- The server is at `info` and the worker at `warning`. One env entry per workload: do not put the level in `global.env` as well, or the container carries the same name twice.
- No secret in git; this plan creates none.
- 2-space YAML, no tabs. Commit prefixes: `🚀 feat:`, `🐛 fix:`, `📝 docs:`.
- Tests: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`.
- Charts: `hack/check-charts.sh --only security` and `--only authentik`.
- Docs gate: `hack/check-docs.sh --base origin/develop`. Exposure gate: `hack/check-exposure.sh`.

## Review Focus

- **The DaemonSet schedules somewhere it must not.** Expected: exactly `streaming` and `nuc0`; `rbp2` is ARM64 and `nas` has no authentik pod. The affinity is `requiredDuringScheduling`, not `preferred`, so a typo leaves pods Pending rather than landing on a third node. Task 1's test pins the two hostnames.
- **The acquisition reads a glob that matches nothing.** Expected: `/var/log/pods/authentik_*/*/*.log` matches both authentik pods' CRI files. `crowdsecurity/cri-logs` is installed by the image itself (`/docker_start.sh:222`), so `type: containerd` is parsed without another `PARSERS` entry — Task 1's test pins the type, and the runbook case is what proves the match at runtime.
- **The collection name is wrong.** Expected: `firix/authentik` installs `firix/authentik-logs` and `firix/authentik-bf`; verified against the hub on 2026-12-02. A wrong name crash-loops the agent's start script, which is loud. Task 1 asserts the collection string.
- **The log level lands on the worker.** Expected: worker at `warning` — its info lines are task logs, and its deadlock runbook depends on the quiet. Task 2 asserts the split, both directions.
- **The registration endpoint is widened more than it needs.** Expected: two `/24`s, not `10.42.0.0/16`. Task 1 asserts the exact list and asserts the wide ranges are absent.

---

### Task 1: One DaemonSet on both nodes, two acquisitions

**Files:**
- Modify: `cluster/helm/security/crowdsec/values.yaml`
- Test: `hack/tests/test_crowdsec_chart.py`

**Interfaces:**
- Consumes: `self.crowdsec` is the `crowdsec:` block of the wrapper values, so `agent.extraVolumes`, `agent.extraVolumeMounts`, `agent.additionalAcquisition`, `agent.env` and `config["config.yaml.local"]` keep their present shapes (lists of maps; a YAML string for the config).
- Produces: a DaemonSet named `crowdsec-agent`, `hostPath` volumes `traefik-logs` and `pod-logs`, and `allowed_ranges` with two entries. The runbook and the proof in Task 3 rely on both node names and on the label `program: authentik-server`.

- [ ] **Step 1: Replace the four tests that assert the old shape**

In `hack/tests/test_crowdsec_chart.py`, replace `test_the_agent_is_a_deployment_on_streaming_with_the_log_mounted` and `test_the_acquisition_sets_the_label_the_traefik_parser_filters_on` with these three, and update `test_the_collection_that_supplies_the_parser_is_installed` and `test_auto_registration_is_open_to_the_agents_node_subnet_only` in place:

```python
    def test_the_agent_runs_on_the_two_nodes_that_write_the_logs(self):
        agent = self.crowdsec["agent"]
        self.assertFalse(agent["isDeployment"])
        terms = agent["affinity"]["nodeAffinity"][
            "requiredDuringSchedulingIgnoredDuringExecution"
        ]["nodeSelectorTerms"]
        hosts = terms[0]["matchExpressions"][0]
        self.assertEqual(hosts["key"], "kubernetes.io/hostname")
        self.assertEqual(set(hosts["values"]), {"streaming", "nuc0"})
        # Placement is an affinity, not a nodeSelector: a selector can only name
        # one hostname, and this workload has to run on two.
        self.assertNotIn("nodeSelector", agent)

    def test_the_two_host_mounts_are_narrow_and_read_only(self):
        agent = self.crowdsec["agent"]
        volumes = {v["name"]: v for v in agent["extraVolumes"]}
        self.assertEqual(volumes["traefik-logs"]["hostPath"]["path"], "/var/log/traefik")
        # `DirectoryOrCreate` because /var/log/traefik exists on `streaming`
        # only; on `nuc0` it is an empty directory nothing writes to.
        self.assertEqual(volumes["traefik-logs"]["hostPath"]["type"], "DirectoryOrCreate")
        self.assertEqual(volumes["pod-logs"]["hostPath"]["path"], "/var/log/pods")
        mounts = {m["name"]: m for m in agent["extraVolumeMounts"]}
        self.assertEqual(set(mounts), {"traefik-logs", "pod-logs"})
        self.assertTrue(all(m["readOnly"] for m in mounts.values()))
        # Two files, not the machine: the image's own /var/log mount is off.
        self.assertFalse(agent["hostVarLog"])

    def test_the_acquisitions_name_the_files_and_the_parsers(self):
        acquisition = {a["labels"]["program"]: a for a in self.crowdsec["agent"]["additionalAcquisition"]}
        self.assertEqual(
            acquisition["traefik"]["filenames"], ["/var/log/traefik/access.log"]
        )
        self.assertEqual(acquisition["traefik"]["labels"]["type"], "traefik")
        authentik = acquisition["authentik-server"]
        # The CRI envelope is unpacked by `crowdsecurity/cri-logs`, which the
        # image installs itself and which filters on `type: containerd`.
        self.assertEqual(authentik["labels"]["type"], "containerd")
        self.assertEqual(
            authentik["filenames"], ["/var/log/pods/authentik_*/*/*.log"]
        )
```

```python
    def test_the_collections_that_supply_the_parsers_are_installed(self):
        env = {e["name"]: e.get("value") for e in self.crowdsec["agent"]["env"]}
        self.assertEqual(
            set(env["COLLECTIONS"].split()), {"crowdsecurity/traefik", "firix/authentik"}
        )
```

```python
    def test_auto_registration_is_open_to_the_agents_node_subnets_only(self):
        config = yaml.safe_load(self.crowdsec["config"]["config.yaml.local"])
        ranges = config["api"]["server"]["auto_registration"]["allowed_ranges"]
        self.assertEqual(set(ranges), {"10.42.3.0/24", "10.42.2.0/24"})
        for wide in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "127.0.0.1/32", "10.42.0.0/16"):
            self.assertNotIn(wide, ranges)
```

- [ ] **Step 2: Run the tests and watch them fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py`
Expected: FAIL on the four new assertions — `isDeployment` is still `true`, the second acquisition and the `pod-logs` volume do not exist, and `allowed_ranges` holds one subnet.

- [ ] **Step 3: Change the agent block in `cluster/helm/security/crowdsec/values.yaml`**

- `isDeployment: false`; delete `replicas` and the Deployment-only `strategy`; delete `nodeSelector`; add the nodeAffinity above with the two hostnames under `requiredDuringSchedulingIgnoredDuringExecution`.
- `extraVolumes`: `traefik-logs` (`/var/log/traefik`, `DirectoryOrCreate`) and `pod-logs` (`/var/log/pods`, `Directory`); both mounted `readOnly: true`.
- `additionalAcquisition`: keep the `traefik` entry unchanged; add the `authentik-server` entry (`type: containerd`, the glob above).
- `COLLECTIONS`: `crowdsecurity/traefik firix/authentik`.
- `config["config.yaml.local"]`: add `10.42.2.0/24` to `allowed_ranges` and rewrite the comment beside it — it now names two node CIDRs because two agent pods register, and it still names nothing else.
- Rewrite the header comment on `isDeployment` and on `hostVarLog`: the agent reads two files on two nodes, and the two mounts are the whole of what it may read.

- [ ] **Step 4: Run the tests again, and render the chart**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py`
Expected: PASS.
Run: `hack/check-charts.sh --only security`
Expected: exit 0, and `helm template` shows one `DaemonSet crowdsec-agent` and no agent `Deployment`.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/security/crowdsec/values.yaml hack/tests/test_crowdsec_chart.py
git commit -m "🚀 feat(crowdsec): run the agent on both nodes that write the logs"
```

---

### Task 2: authentik's server logs at info, its worker stays at warning

**Files:**
- Modify: `cluster/helm/authentik/values.yaml`
- Test: `hack/tests/test_crowdsec_chart.py`

**Interfaces:**
- Consumes: the authentik wrapper's `values.yaml` — its `authentik.global.env` is a list of `{name, value}` applied to both workloads, and `authentik.server.env` / `authentik.worker.env` are appended to it by the upstream chart (`templates/server/deployment.yaml:77`). The generated Secret also carries `AUTHENTIK_LOG_LEVEL` from `authentik.log_level`, and an explicit `env` entry wins over `envFrom`.
- Produces: no code. The parser reads the server's `Created Event` line only because the process now logs at `INFO`.

- [ ] **Step 1: Write the failing test**

Add a second `TestCase` to `hack/tests/test_crowdsec_chart.py`:

```python
class AuthentikLogLevelTests(unittest.TestCase):
    """The level is the other half of the detector: `Created Event` is INFO.

    It lives beside the CrowdSec tests because the parser is what needs it. The
    worker keeps `warning`: its info lines are task logs nobody reads, and
    `docs/authentik-worker-deadlocks.md` depends on the quiet.
    """

    def setUp(self):
        path = ROOT / "cluster/helm/authentik/values.yaml"
        self.authentik = yaml.safe_load(path.read_text())["authentik"]

    def _level(self, block):
        env = block.get("env") or []
        levels = [e.get("value") for e in env if e.get("name") == "AUTHENTIK_LOG_LEVEL"]
        self.assertLessEqual(len(levels), 1, "one entry per workload, or the name repeats")
        return levels[0] if levels else None

    def test_the_server_logs_the_event_the_parser_reads(self):
        self.assertEqual(self._level(self.authentik["server"]), "info")

    def test_the_worker_stays_quiet(self):
        self.assertEqual(self._level(self.authentik["worker"]), "warning")

    def test_the_level_appears_once_per_workload(self):
        global_env = self.authentik["global"]["env"]
        self.assertNotIn("AUTHENTIK_LOG_LEVEL", {e["name"] for e in global_env})
```

- [ ] **Step 2: Run it and watch it fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py -k Authentik`
Expected: FAIL — `None != 'info'`, and `AUTHENTIK_LOG_LEVEL` is still in `global.env`.

- [ ] **Step 3: Change `cluster/helm/authentik/values.yaml`**

- Remove the `AUTHENTIK_LOG_LEVEL` entry from `authentik.global.env`; leave `AUTHENTIK_WEB__BASE_URL` there.
- Add `env` under `authentik.server` with `AUTHENTIK_LOG_LEVEL: info`, and a comment: the CrowdSec parser `firix/authentik-logs` reads `action: login_failed` off the `Created Event` line, which authentik writes at `INFO`; the measured cost is 16.3 MB a day, 14 % of the Loki budget, and the runbook is the remedy if it hurts.
- Add `AUTHENTIK_LOG_LEVEL: warning` to the existing `authentik.worker.env` list, with a comment saying its quiet is what the deadlock runbook relies on.
- Rewrite the comment that currently explains the `warning` level: it described a decision that workstream B reverses for the server, and the reason for the split.

- [ ] **Step 4: Run it, and render the chart**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py -k Authentik`
Expected: PASS.
Run: `hack/check-charts.sh --only authentik`, then
`helm template authentik cluster/helm/authentik 2>/dev/null | grep -c 'name: AUTHENTIK_LOG_LEVEL'`
Expected: exit 0; the grep counts one entry per workload — `2` across both Deployments.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/authentik/values.yaml hack/tests/test_crowdsec_chart.py
git commit -m "🚀 feat(authentik): log sign-in failures at info for the brute-force parser"
```

---

### Task 3: The runbook gains the authentik case, and the pages that name the agent follow

**Files:**
- Modify: `docs/runbooks/crowdsec.md`
- Modify: `docs/how-it-works/applications.md` (the `crowdsec` row)
- Modify: `docs/reference/log-budget.md` (the `authentik/server` row and the `info` paragraph)
- Modify: `docs/superpowers/specs/2026-11-27-crowdsec-coverage-design.md` (the status line)

**Interfaces:**
- Consumes: the names Task 1 and Task 2 produce — the DaemonSet on two nodes, the `AuthentikSignInFailures` alert that already exists, and `firix/authentik-bf`.
- Produces: the procedure the operator runs to prove §5.6, under the same dated-line convention as proofs 1–5.

- [ ] **Step 1: Update the runbook's "What is where" table**

The Agent row becomes the DaemonSet on `streaming` and `nuc0`, with `kubectl -n security logs ds/crowdsec-agent`. Add the second file it reads and which node writes it: `/var/log/traefik/access.log` on `streaming`, `/var/log/pods/authentik_*/*/*.log` on `nuc0`.

- [ ] **Step 2: Add proof 6, and a case section**

Under the proofs, add **proof 6 — a failed sign-in becomes a decision**: five wrong passwords at `https://authentik.kub.home.ashudev.com` from a mobile-data phone, then `cscli metrics` on the agent for a `firix/authentik-logs` hit, `cscli decisions list` for the address with `firix/authentik-bf`, and `nft list set ip crowdsec crowdsec-blacklists` for it. State that the two measured facts are the log level and the node: without either the scenario is silent, and the sign-in form still answers `200` on failure, so nothing in the access log shows the attempt.

Add a section **"A sign-in failure is not a ban"** beside "Undo a ban": authentik's own reputation policy blocks inside the app and lives in the database, while a CrowdSec ban is the firewall's; a person who mistyped twice is under the threshold (five failures in about a hundred seconds), and every LAN source is whitelisted, so a ban can only land on a public address.

Update the page's banner **Verified** field and **Status:** line only as far as the truth allows: proofs 1–4 and 6 are still unrun, so the status stays pending and the line names 6 as not run.

- [ ] **Step 3: Correct the three pages that now state something false**

- `docs/how-it-works/applications.md`: the `crowdsec` row says it "reads the router's access log on `streaming`" — it now reads that and authentik's log on `nuc0`.
- `docs/reference/log-budget.md`: the `authentik/server` row says "at the default `info`", and the "A level left at `info`" paragraph lists authentik as fixed. State the 2026-12-02 decision: the server is back at `info` because the detector needs it, +16.3 MB a day, and the worker stays at `warning`.
- `docs/superpowers/specs/2026-11-27-crowdsec-coverage-design.md`: the status line says "B and C not planned" — B is this branch, its proof outstanding.

- [ ] **Step 4: Run the documentation gate**

Run: `hack/check-docs.sh --base origin/develop`
Expected: exit 0 — generated pages match, every relative link resolves, every cited `docs/` path exists, every touched page carries its banner, no secret-shaped value.

- [ ] **Step 5: Commit**

```bash
git add docs/runbooks/crowdsec.md docs/how-it-works/applications.md docs/reference/log-budget.md docs/superpowers/specs/2026-11-27-crowdsec-coverage-design.md docs/superpowers/plans/2026-12-02-crowdsec-authentik-brute-force.md
git commit -m "📝 docs(crowdsec): the authentik sign-in case, and the pages that named the old agent"
```

---

## Verification before handover

- `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests` — zero failures.
- `hack/check-charts.sh --only security`, `--only authentik` — both exit 0.
- `hack/check-docs.sh --base origin/develop` and `hack/check-exposure.sh` — exit 0. Exposure is unchanged by this branch, and the gate is run because the chart is.
- The cluster half of §5.6 needs a sync and a phone: the agent pods on both nodes Ready, `cscli metrics` showing the parser, then proof 6 from an address outside the LAN. It runs after the merge, and the card's Verification line says so.
