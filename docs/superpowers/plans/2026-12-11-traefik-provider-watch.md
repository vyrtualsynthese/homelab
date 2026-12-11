# Traefik provider watch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a stalled Traefik Kubernetes provider visible, with a synthetic reload canary and one alert rule that stays silent on an idle router and on a broken probe.

**Architecture:** The router's own wrapper chart gains a dummy `Middleware` whose header a CronJob rewrites every 10 minutes; every applied configuration advances `traefik_config_last_reload_success`. One Grafana rule in `homelab-core` fires when that timestamp is older than 30 minutes while the canary succeeded within the last 30 minutes. The rule lives in Grafana's database; the two export files and `docs/reference/alerts.md` record it.

**Tech Stack:** Helm (wrapper chart over traefik 43.1.0), Kubernetes CronJob/RBAC/Middleware CRD, Grafana provisioning API, Prometheus (`traefik_config_last_reload_success`, `kube_cronjob_status_last_successful_time`).

**Spec:** `docs/superpowers/specs/2026-12-11-traefik-provider-watch-design.md`

## Global Constraints

- YAML: 2 spaces, lowercase keys. Every file under `cluster/argocd/**` keeps CRLF (none is touched by this plan).
- Every container sets memory requests and limits; CPU requests are small (1m–100m). Every workload is pinned with `nodeSelector: kubernetes.io/hostname: <node>`; this plan pins the canary to `nuc0`.
- No file outside the session's worktree; no direct `kubectl` writes from the session.
- The rule goes in folder `homelab`, group `homelab-core`, `for: 10m`, labels `severity: warning` and `board: card`, `noDataState: OK`.
- Names, verbatim: `traefik-provider-canary` for the Middleware, ServiceAccount, Role, RoleBinding and CronJob; image `registry.k8s.io/kubectl:v1.37.4`; header `X-Provider-Canary`; schedule `*/10 * * * *`; rule title `TraefikProviderNotDelivering`.

## Review Focus

- **A rename on one side only.** The CronJob patches `middleware.traefik.io/traefik-provider-canary` by name, and the Role's `resourceNames` names the same object; a rename in one place leaves the other pointing at nothing, and the failure is a Job that fails (or a 403) rather than a broken render. Task 1 asserts the three names come from one rendered truth.
- **The grant drifting wider.** `resources: [middlewares]` with a wildcard or a `*` verb would let the canary pod rewrite any routing object. Task 1 asserts the exact verbs and resource names.
- **A canary that fires nothing.** If the patched field is not part of the built configuration, Traefik's `reflect.DeepEqual` dedupe drops the message and no reload happens; the probe would never work while looking healthy. Task 1 asserts the CronJob's payload touches the same header key the Middleware renders; the live check in Task 4 confirms a reload.
- **A rule that pages on idleness or on a dead probe.** The `and on()` guard is the whole reason the rule is trustworthy; Task 2 evaluates the stored expression and Task 4 proves the healthy state evaluates without firing.
- **The documented counts drifting from the database.** `docs/reference/alerts.md` states rule totals and the `board: card` list; every add or removal is counted. Task 3 updates the six numbers the change moves.

---

### Task 1: The canary, its grant, and the test

**Files:**
- Create: `cluster/helm/platform/traefik/templates/provider-canary.yaml`
- Create: `hack/tests/test_traefik_provider_canary.py`
- Modify: `cluster/helm/platform/traefik/README.md`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: a rendered Middleware `traefik-provider-canary` with
  `spec.headers.customResponseHeaders.X-Provider-Canary`, and a CronJob that rewrites that key.
  Task 4 names them when it reads the live cluster.

- [ ] **Step 1: Write the failing test**

`hack/tests/test_traefik_provider_canary.py`, following `hack/tests/test_argocd_chart.py`'s
`_render()` (copy the chart to a temporary directory, unlink `Chart.lock`, `helm dependency build`,
then `helm template traefik <work> -n kube-system -f <work>/values.yaml`):

```python
"""The synthetic reload canary: one object patched, one grant, one name across all of them."""

import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/platform/traefik"
NAME = "traefik-provider-canary"
HEADER = "X-Provider-Canary"

_RENDER = None


def render():
    global _RENDER
    if _RENDER is None:
        _RENDER = _render()
    return _RENDER


def _render():
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp) / "traefik"
        shutil.copytree(CHART, work)
        lock = work / "Chart.lock"
        if lock.exists():
            lock.unlink()
        subprocess.run(
            ["helm", "dependency", "build", str(work)],
            check=True, capture_output=True, text=True,
        )
        out = subprocess.run(
            ["helm", "template", "traefik", str(work),
             "-n", "kube-system", "-f", str(work / "values.yaml")],
            check=True, capture_output=True, text=True,
        ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def by_kind(kind):
    return [doc for doc in render() if doc["kind"] == kind]


class ProviderCanaryTests(unittest.TestCase):
    def setUp(self):
        self.middleware = {d["metadata"]["name"]: d for d in by_kind("Middleware")}[NAME]
        self.cronjob = {d["metadata"]["name"]: d for d in by_kind("CronJob")}[NAME]
        self.job = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.container = self.job["containers"][0]
        self.role = {d["metadata"]["name"]: d for d in by_kind("Role")}[NAME]

    def test_the_middleware_carries_the_header_the_job_rewrites(self):
        headers = self.middleware["spec"]["headers"]["customResponseHeaders"]
        self.assertIn(HEADER, headers)
        command = " ".join(self.container["command"] + self.container["args"])
        self.assertIn(HEADER, command)
        self.assertIn(f"middleware.traefik.io/{NAME}", command)

    def test_the_grant_names_one_object_and_two_verbs(self):
        rule = self.role["rules"][0]
        self.assertEqual(rule["apiGroups"], ["traefik.io"])
        self.assertEqual(rule["resources"], ["middlewares"])
        self.assertEqual(rule["resourceNames"], [NAME])
        self.assertEqual(sorted(rule["verbs"]), ["get", "patch"])

    def test_the_job_runs_every_ten_minutes_and_never_overlaps(self):
        self.assertEqual(self.cronjob["spec"]["schedule"], "*/10 * * * *")
        self.assertEqual(self.cronjob["spec"]["concurrencyPolicy"], "Forbid")
        self.assertEqual(self.job["serviceAccountName"], NAME)
        self.assertEqual(self.job["restartPolicy"], "Never")

    def test_the_container_is_bounded_and_pinned(self):
        self.assertEqual(self.container["image"], "registry.k8s.io/kubectl:v1.37.4")
        self.assertIn("requests", self.container["resources"])
        self.assertIn("limits", self.container["resources"])
        self.assertEqual(
            self.job["nodeSelector"], {"kubernetes.io/hostname": "nuc0"}
        )
        self.assertIs(self.container["securityContext"]["allowPrivilegeEscalation"], False)
```

- [ ] **Step 2: Run the test and watch it fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_traefik_provider_canary.py`
Expected: FAIL — `KeyError: 'traefik-provider-canary'` (no such object exists yet).

- [ ] **Step 3: Create `cluster/helm/platform/traefik/templates/provider-canary.yaml`**

One file, five documents, every name from `traefik-provider-canary`, labels
`app.kubernetes.io/name: traefik`, `app.kubernetes.io/part-of: traefik`,
`app.kubernetes.io/managed-by: {{ .Release.Service }}`, namespace `{{ .Release.Namespace }}`:

```yaml
{{- /* Why it exists, in four lines, above the objects: a provider that stops
delivering leaves the router on its last good configuration; Traefik v3 has no
failure counter, and an idle router reloads nothing. The CronJob rewrites a
header the CRD provider builds into the configuration, so every ten minutes is a
reload the rule can require. */}}
apiVersion: traefik.io/v1alpha1
kind: Middleware
metadata:
  name: traefik-provider-canary
  namespace: {{ .Release.Namespace }}
  labels: {…}
spec:
  headers:
    customResponseHeaders:
      X-Provider-Canary: "0"
---
apiVersion: v1
kind: ServiceAccount
metadata: {name: traefik-provider-canary, …}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata: {name: traefik-provider-canary, …}
rules:
  - apiGroups: ["traefik.io"]
    resources: ["middlewares"]
    resourceNames: ["traefik-provider-canary"]
    verbs: ["get", "patch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata: {name: traefik-provider-canary, …}
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: Role, name: traefik-provider-canary}
subjects: [{kind: ServiceAccount, name: traefik-provider-canary, namespace: {{ .Release.Namespace }}}]
---
apiVersion: batch/v1
kind: CronJob
metadata: {name: traefik-provider-canary, …}
spec:
  schedule: "*/10 * * * *"
  concurrencyPolicy: Forbid
  startingDeadlineSeconds: 300
  successfulJobsHistoryLimit: 1
  failedJobsHistoryLimit: 3
  jobTemplate:
    spec:
      backoffLimit: 0
      template:
        spec:
          serviceAccountName: traefik-provider-canary
          restartPolicy: Never
          nodeSelector:
            kubernetes.io/hostname: nuc0
          containers:
            - name: kubectl
              image: registry.k8s.io/kubectl:v1.37.4
              command: ["sh", "-c"]
              args:
                - >-
                  kubectl -n {{ .Release.Namespace }} patch
                  middleware.traefik.io/traefik-provider-canary --type=merge
                  -p "{\"spec\":{\"headers\":{\"customResponseHeaders\":{\"X-Provider-Canary\":\"$(date +%s)\"}}}}"
              env:
                - {name: HOME, value: /tmp}
              volumeMounts: [{name: tmp, mountPath: /tmp}]
              securityContext:
                allowPrivilegeEscalation: false
                readOnlyRootFilesystem: true
                runAsNonRoot: true
                runAsUser: 65532
                capabilities: {drop: [ALL]}
              resources:
                requests: {cpu: 1m, memory: 16Mi}
                limits: {memory: 32Mi}
          volumes:
            - name: tmp
              emptyDir: {}
```

The quoted `-p` argument must stay a single shell string; the JSON's `\"` becomes `"` inside the
double-quoted shell word, which is what `kubectl` reads. If the render shows the JSON split, use
single quotes around the payload and no inner escaping.

- [ ] **Step 4: Run the test and watch it pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_traefik_provider_canary.py`
Expected: 4 passed.

- [ ] **Step 5: Lint and render the chart with the repo's gate**

Run: `hack/check-charts.sh --only platform/traefik`
Expected: `checked: 1 charts`, exit 0.

- [ ] **Step 6: Document the canary in the chart README**

In `cluster/helm/platform/traefik/README.md`, under "What is fixed, and why", add one bullet after
the CrowdSec ConfigMap paragraph: the chart also carries the provider canary — a Middleware whose
header a CronJob rewrites every ten minutes, the ServiceAccount and Role limited to that one object,
and why (a stalled provider leaves the router on its last configuration and Traefik has no failure
counter). Name the alert rule `TraefikProviderNotDelivering` and point at
`docs/reference/alerts.md`.

- [ ] **Step 7: Commit**

```bash
git add cluster/helm/platform/traefik/templates/provider-canary.yaml \
  cluster/helm/platform/traefik/README.md \
  hack/tests/test_traefik_provider_canary.py
git commit -F - <<'MSG'
🚀 feat(traefik): probe the provider with a ten-minute reload canary

A provider that stops delivering leaves the router on its last good
configuration; Traefik v3 has no failure counter and an idle router
reloads nothing, so nothing in Prometheus could show it. A CronJob
rewrites a header on a dummy Middleware, which the CRD provider builds
into every configuration, so a reload is guaranteed every ten minutes.
The Role names that one object and two verbs.
MSG
```

---

### Task 2: The alert rule in Grafana and its export

**Files:**
- Modify: `cluster/helm/monitoring/grafana/export/traefik/rules.json`
- Modify: `cluster/helm/monitoring/grafana/export/traefik/README.md`

**Interfaces:**
- Consumes: Task 1's CronJob name `traefik-provider-canary` and namespace `kube-system`.
- Produces: a live rule titled `TraefikProviderNotDelivering`; Task 3 names it and Task 4 reads it
  back from `/api/v1/provisioning/alert-rules`.

- [ ] **Step 1: Create the rule through the provisioning API**

Read `TraefikConfigReloadFailing` (`GET /api/v1/provisioning/alert-rules/cg4zwo7xexiwwe`) as the
template for the object's shape, then `POST /api/v1/provisioning/alert-rules` with:

- `title`: `TraefikProviderNotDelivering`, `folderUID`: `homelab`, `ruleGroup`: `homelab-core`,
  `condition`: `C`, `for`: `10m`, `noDataState`: `OK`, `execErrState`: `OK`, `orgID`: 1,
  `labels`: `severity: warning`, `board: card`
- `data[0]`: instant Prometheus query, datasourceUid `P8E80F9AEF21F6940`, expr one line:

```promql
(time() - traefik_config_last_reload_success > 1800) and on() (time() - kube_cronjob_status_last_successful_time{namespace="kube-system", cronjob="traefik-provider-canary"} < 1800)
```

- `data[1]`: `__expr__` reduce `A` → `B`, reducer `last`
- `data[2]`: `__expr__` threshold on `B`, `gt 0` → `C`
- `annotations.summary`: `Traefik stopped applying configurations`
- `annotations.description`: what a stalled provider means (last good configuration kept, new
  routes never appear, old ones never leave), that the canary's write is the evidence, that the
  `and on()` guard keeps a broken canary from paging, and the first read to do: the CronJob's last
  Job and `kubectl -n kube-system get middleware traefik-provider-canary -o yaml`.

Use `GRAFANA_TOKEN` from `~/.config/secrets/homelab.env`. A `409` on the title means the rule already
exists: read it by title and `PUT` it instead.

- [ ] **Step 2: Read it back and evaluate it**

`GET /api/v1/provisioning/alert-rules` and confirm the title, group, `for`, labels and expression.
Then `POST /api/v1/eval` with `{"condition": <the rule's condition>, "data": <the rule's data>}` from
its own object; expect HTTP 200 and no evaluation error. The healthy state today must not fire.

- [ ] **Step 3: Re-export the rule file**

`GET /api/v1/provisioning/alert-rules` filtered to the five rules whose `ruleGroup` is
`homelab-core` and whose `folderUID` is `homelab` **and that belong to the Traefik export** — read
the existing array's uids first and add the new rule beside them, keeping the file's order and
format (`jq` with 2-space indent, trailing newline). Never regenerate the file from the whole
database: it holds four rules today and must hold five.

- [ ] **Step 4: Update the export README**

In `cluster/helm/monitoring/grafana/export/traefik/README.md`: "four alert rules" → "five", the
`rules.json` table row lists the fifth rule and its `board: card` label, and one sentence after the
2026-12-10 paragraph records 2026-12-11: the canary and what the rule requires.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/monitoring/grafana/export/traefik/rules.json \
  cluster/helm/monitoring/grafana/export/traefik/README.md
git commit -F - <<'MSG'
🚀 feat(grafana): alert when the Traefik provider stops delivering

One rule over the canary: a reload older than thirty minutes while the
canary itself succeeded within thirty minutes. The guard keeps an idle
router and a broken probe from paging; the router keeps answering, so
the rule carries board: card.
MSG
```

---

### Task 3: The alerts page

**Files:**
- Modify: `docs/reference/alerts.md`

**Interfaces:**
- Consumes: Task 2's rule title, expression, group and labels.
- Produces: nothing later tasks read.

- [ ] **Step 1: Add the rule's row to the rule table**

In the table around line 175 (the four Traefik rows), add after `TraefikPluginDisabled`:

`| `TraefikProviderNotDelivering` | reload age above 30 min, with the canary successful in the last 30 min | 10m | warning, `board: card` | inactive |`

- [ ] **Step 2: Write the paragraph beside the Traefik rules**

After the `TraefikPluginDisabled` bullet, before the "None of the four carries a `TraefikDown` twin"
sentence: explain the canary — the dummy Middleware, the CronJob's ten-minute write, why an
annotation on an unchanging object would not work (Traefik drops an identical configuration:
`reflect.DeepEqual`), why the `and on()` guard exists, and that a canary which never starts is the
rule's blind spot while `JobFailed` covers a run that fails.

- [ ] **Step 3: Remove the Known-gaps entry**

Delete the bullet beginning **"A Traefik provider that stops delivering is not watched."** and
replace it with nothing; the five lines it holds move into Step 2's paragraph. Check nothing else
links to it.

- [ ] **Step 4: Correct every count the change moves**

- line 21–22: `homelab-core` 42 → **43 rules**; total 75 → **76 rules**
- line 36–39: the evaluation arithmetic becomes **41.6 evaluations a minute** — 33 every 60 s plus
  43 every 300 s
- line 82: "Twelve rules carry `board: card`" → **Thirteen**, and add `TraefikProviderNotDelivering`
  to the list
- the `**75 rules**` sentence also appears in the front matter's one-liner? Read the file and fix
  every other occurrence the change moves; `grep -n "42 rules\|75 rules\|Twelve rules\|41.4" docs/reference/alerts.md`.
- bump `**Verified**` to 2026-12-11 and add the date to the Sources line.

- [ ] **Step 5: Run the documentation checks**

Run: `hack/check-docs.sh --base origin/develop`
Expected: exit 0, the staleness report printed and not failing. Then `hack/check-docs.sh` alone if
the base ref is unavailable.

- [ ] **Step 6: Commit**

```bash
git add docs/reference/alerts.md
git commit -F - <<'MSG'
📝 docs(alerts): record the Traefik provider canary and its rule

The gap note is gone: a canary makes the reload timestamp mean
something, and the rule requires the canary to be healthy before it
reads the age. Counts move to 43 rules in homelab-core and 76 overall.
MSG
```

---

### Task 4: Verify the live behaviour

**Files:** none.

**Interfaces:**
- Consumes: Task 1's objects (after the merge reaches the cluster) and Task 2's rule.
- Produces: the Verification and Observability lines of the handover.

- [ ] **Step 1: Read the live objects after ArgoCD syncs**

Through the read-only Kubernetes MCP: `CronJob/traefik-provider-canary` exists in `kube-system`,
its last successful schedule is non-zero, and the Middleware's `X-Provider-Canary` value equals an
epoch within the last ten minutes.

- [ ] **Step 2: Prove the reload advances**

Query `traefik_config_last_reload_success` and `time() - traefik_config_last_reload_success` twice,
ten minutes apart, through the Prometheus datasource. Expected: the age stays under 600 s and the
timestamp advances after each canary run. Record both readings.

- [ ] **Step 3: Prove the rule is evaluated and quiet**

`GET /api/v1/provisioning/alert-rules/<uid>/status` (or the rule's state on `/alerting/list`):
the rule is `Normal` — evaluated against data, not `NoData` — and not firing. Record it.

- [ ] **Step 4: No commit** — this task produces readings for the handover, not files.

---

## Execution notes

- This plan is written for the merge-then-observe order the cluster forces: Tasks 1–3 land on a
  branch, and Task 4 reads the live cluster once ArgoCD has synced the merged commit. The handover
  therefore states that Task 4's readings are post-merge, or is completed by a follow-up session if
  the merge is later than the session.
