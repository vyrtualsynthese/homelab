# CrowdSec Hub Data Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Download and keep the official CrowdSec hub data files on the LAPI data claim and on both agent pods, then update the runbook's accepted-gap section.

**Architecture:** The LAPI gets a non-blocking init container using the same CrowdSec image that runs `cscli hub update` / `cscli hub upgrade` against its config and data claims; the agents get an emptyDir at `/var/lib/crowdsec/data` so the image's own entrypoint runs `cscli hub upgrade || true` at start.

**Tech Stack:** Helm wrapper chart `cluster/helm/security/crowdsec` (dependency `crowdsec` 0.24.3), Python unittest render tests in `hack/tests/test_crowdsec_chart.py`, Markdown runbook.

**Spec:** `docs/superpowers/specs/2026-12-15-crowdsec-hub-data-design.md`

## Global Constraints

- Image stay `crowdsecurity/crowdsec:v1.8.3` (chart `0.24.3`); every container sets memory requests and limits.
- Existing limits stay 512Mi for LAPI and agents until the live measurement says otherwise.
- The LAPI refresh failure path must never block startup: every hub command ends `|| true` and has a timeout.
- No hostPath writes for agent data; agents use an emptyDir at `/var/lib/crowdsec/data`.
- Runbook updates state only what the source does; no measured memory number before it is measured.

## Review Focus

- A hub network outage during LAPI start: expect the pod still starts and serves.
- A missing or partially populated `/var/lib/crowdsec/data` on an agent: expect the entrypoint downloads before crowdsec starts and does not fail the pod.
- A brand-new LAPI config claim: expect the init container seeds `/etc/crowdsec` from staging before running `cscli`.
- Existing host log mounts stay read-only and the new agent data mount does not inherit read-only.
- `cs_features{feature="bot_detection"}` stays 0 on LAPI/agents in v1.8.3; tests/docs do not claim otherwise.

---

### Task 1: Chart values and pinning tests

**Files:**
- Modify: `cluster/helm/security/crowdsec/values.yaml`
- Test: `hack/tests/test_crowdsec_chart.py`

**Interfaces:**
- Consumes: the upstream chart keys `lapi.extraInitContainers`, `agent.extraVolumes`, `agent.extraVolumeMounts` (verified in chart 0.24.3 templates).
- Produces: rendered LAPI init container `hub-data` mounting `crowdsec-config` at `/etc/crowdsec` and `crowdsec-db` at `/var/lib/crowdsec/data`; agent volume `crowdsec-data` emptyDir mounted at `/var/lib/crowdsec/data`.

- [ ] **Step 1: Write the failing tests in `hack/tests/test_crowdsec_chart.py`**

Update `test_the_two_host_mounts_are_narrow_and_read_only` so it checks the host mounts by name (`traefik-logs` and `pod-logs` remain read-only) and allows the new `crowdsec-data` mount to be writable. Add:

```python
    def test_the_lapi_init_container_downloads_hub_data_without_blocking_startup(self):
        inits = self.crowdsec["lapi"]["extraInitContainers"]
        self.assertEqual([c["name"] for c in inits], ["hub-data"])
        init = inits[0]
        self.assertEqual(
            init["image"],
            f"{self.crowdsec['image']['repository']}:{self.crowdsec['image']['tag']}",
        )
        mounts = {m["name"]: m["mountPath"] for m in init["volumeMounts"]}
        self.assertEqual(mounts, {"crowdsec-config": "/etc/crowdsec", "crowdsec-db": "/var/lib/crowdsec/data"})
        script = " ".join(init["command"] + init.get("args", []))
        self.assertIn("cscli hub update", script)
        self.assertIn("cscli hub upgrade", script)
        self.assertIn("|| true", script)
        self.assertIn("timeout", script)
        self.assertIn("memory", init["resources"]["requests"])
        self.assertIn("memory", init["resources"]["limits"])

    def test_the_agent_mounts_a_writable_data_volume(self):
        agent = self.crowdsec["agent"]
        volumes = {v["name"]: v for v in agent["extraVolumes"]}
        self.assertEqual(volumes["crowdsec-data"], {"name": "crowdsec-data", "emptyDir": {}})
        mounts = {m["name"]: m for m in agent["extraVolumeMounts"]}
        self.assertEqual(mounts["crowdsec-data"]["mountPath"], "/var/lib/crowdsec/data")
        self.assertFalse(mounts["crowdsec-data"].get("readOnly", False))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py -k "hub_data or data_volume or two_host"`  
Expected: FAIL (missing `extraInitContainers`, missing `crowdsec-data`).

- [ ] **Step 3: Implement in `cluster/helm/security/crowdsec/values.yaml`**

Under `crowdsec.lapi`, after `persistentVolume`, add `extraInitContainers` with the `hub-data` container, image `crowdsecurity/crowdsec:v1.8.3`, `imagePullPolicy: IfNotPresent`, command `["sh", "-c"]`, args one shell script:

```sh
cp -nR /staging/etc/crowdsec/* /etc/crowdsec/ 2>/dev/null || true
timeout 120 cscli hub update --with-content || true
timeout 120 cscli hub upgrade || true
```

with volumes mounted as above and resources requests `{cpu: 10m, memory: 64Mi}`, limits `{memory: 256Mi}`. Add comments explaining the official hub mechanism, persistence on the data claim, and the non-blocking failure path.

Under `crowdsec.agent.extraVolumes` add `{name: crowdsec-data, emptyDir: {}}`; under `extraVolumeMounts` add `{name: crowdsec-data, mountPath: /var/lib/crowdsec/data}` with a comment that the image's `docker_start.sh` runs `cscli hub upgrade` when the data dir is mounted.

- [ ] **Step 4: Run the chart tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_crowdsec_chart.py`  
Expected: PASS, including existing tests.

- [ ] **Step 5: Render the chart and commit**

Run: `helm template test cluster/helm/security/crowdsec -f cluster/helm/security/crowdsec/values.yaml` only after `helm dependency build` in a temp copy (or rely on test render). Confirm the rendered LAPI Deployment has the `hub-data` init container and the agent DaemonSet has the data volume.

```bash
git add cluster/helm/security/crowdsec/values.yaml hack/tests/test_crowdsec_chart.py
git commit -m "🚀 feat(crowdsec): fetch and persist hub data on LAPI and agents"
```

---

### Task 2: Runbook accepted-gap section

**Files:**
- Modify: `docs/runbooks/crowdsec.md`

**Interfaces:**
- Consumes: the chart behaviour from Task 1.
- Produces: a runbook section describing the hub data path, refresh, failure path and verification.

- [ ] **Step 1: Rewrite the section `## GeoIP enrichment and bot detection are off`**

Replace the heading and body with the current behaviour: the LAPI's `hub-data` init container runs `cscli hub update --with-content` and `cscli hub upgrade` against `crowdsec-config` and `crowdsec-db` at every start with a timeout and `|| true`, so the files persist on the 1Gi data claim and a hub outage does not block startup; each agent mounts an emptyDir at `/var/lib/crowdsec/data`, so the image entrypoint's `cscli hub upgrade || true` populates it at start. List the files (`GeoLite2-City.mmdb`, `GeoLite2-ASN.mmdb`, `cloudflare_ips.txt`/`cloudflare_ip6s.txt`, `google_special_crawlers_ipv4/6.txt`, `rdns_seo_bots.txt/regex`, `ip_seo_bots.txt`). State that the start log naming no missing GeoLite2/crawler/CDN file and GeoIP fields in `cscli alerts list -o json` are the evidence; state that `cs_features{feature="bot_detection"}` in v1.8.3 is an AppSec challenge-runtime flag, not a data-file flag, so it stays 0 on LAPI and agents even with data present. Keep the LAN/allowlist independence sentence and note the at-start download can repeat after a pod recreate (agents' emptyDir).

- [ ] **Step 2: Run the documentation check**

Run: `hack/check-docs.sh`  
Expected: PASS (or its documented report-only staleness output), no broken links.

- [ ] **Step 3: Commit**

```bash
git add docs/runbooks/crowdsec.md
git commit -m "📝 docs(crowdsec): hub data now installs at start"
```

---

### Task 3: Full local gate and handover

**Files:**
- No code files; run checks and hand over.

- [ ] **Step 1: Run the repository gate**

Run: `hack/check-all.sh`  
Expected: exit 0, every step passes.

- [ ] **Step 2: Run the test suite**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`  
Expected: zero failures.

- [ ] **Step 3: Open the pull request and hand the card over**

Follow the repo git workflow: rebase onto `origin/develop`, push `feature/crowdsec-hub-data`, open the PR against `develop`, write the handover comment with PR/Cards/Memory/Verification/Security/Observability lines, move card #1674 to Validation at percent_done 1.0, and write the session memory summary. Record that the `bot_detection` metric claim in the card description was corrected to the v1.8.3 code truth.
