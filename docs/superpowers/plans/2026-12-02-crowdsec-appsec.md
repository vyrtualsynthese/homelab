# CrowdSec AppSec, out-of-band, on the authentik route — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add CrowdSec's AppSec (WAF) component to the existing `crowdsec` release, expose it only through a Traefik plugin middleware on the authentik sign-in route, and prove that a benign sign-in is unchanged while a CRS probe alerts without blocking.

**Architecture:** One extra workload in the existing upstream `crowdsec` chart (`appsec.enabled`), pinned to `nas` beside the LAPI, with `crowdsecurity/appsec-crs` installed out-of-band. A new bouncer key is registered on the LAPI from a hand-made Secret; the same value is mounted into the Traefik pod from a `kube-system` Secret, and a `Middleware` in the `traefik-gate` chart points the `crowdsec` plugin (`v1.8.2`) at `crowdsec-appsec-service.security:7422` in mode `appsec`, fail-open on every error path. The authentik `websecure` route attaches that middleware and nothing else does.

**Tech Stack:** Helm 3 chart `crowdsec` 0.24.3 (CrowdSec v1.8.2), Traefik chart 42.4.1 (Traefik v3.8.0), the `maxlerebourg/crowdsec-bouncer-traefik-plugin` v1.8.2, Traefik CRDs `traefik.io/v1alpha1`, Python `unittest` chart tests.

**Spec:** `docs/superpowers/specs/2026-11-27-crowdsec-coverage-design.md` §6.1–§6.6

## Global Constraints

- Chart versions are pinned exactly: `crowdsec` 0.24.3 / image `v1.8.2`; plugin `v1.8.2`; Traefik chart 42.4.1 / image `v3.8.0`.
- AppSec runs on `nas` (`nodeSelector: kubernetes.io/hostname: nas`), one replica, `strategy: Recreate`.
- AppSec requests `100m` CPU / `192Mi` memory and limits `768Mi`; no CPU limit.
- The acquisition listens on `0.0.0.0:7422`; the AppSec config is `crowdsecurity/crs`; only `crowdsecurity/appsec-crs` is installed (out-of-band). No virtual-patching or generic in-band rules.
- Plugin mode is `appsec`; `crowdsecAppsecFailureBlock`, `crowdsecAppsecUnreachableBlock` and `crowdsecAppsecUnreadableBodyBlock` are all `false`; the body limit stays at the 10 MB default.
- The middleware is on the authentik host only. FileBrowser and every other route keep their current middleware list.
- No secret value goes in git. The bouncer key is `traefik` in `security/crowdsec-bouncer-key` and in a `kube-system` copy; the LAPI registers it from `BOUNCER_KEY_traefik`.
- Traefik keeps `experimental.abortOnPluginFailure: false`: a plugin fetch failure must not take the router down.
- All `cluster/argocd/**` files keep CRLF; the files touched here are under `cluster/helm`, which use LF.
- Run `hack/check-charts.sh`, `hack/check-exposure.sh` and `hack/check-docs.sh --base origin/develop` before the handover.

## Review Focus

- A sign-in POST with a body larger than 10 MB is truncated for inspection, not rejected: the body limit is the default and neither failure knob may block.
- AppSec unreachable (pod gone, port wrong, service renamed) must fail open and leave the sign-in page answering; the acceptance is a 200 with the form body, not a 403 or a 500.
- The plugin is a new dependency of the router itself: if `experimental.plugins` is malformed or the module cannot download, the authentik route may fail to build. The chart must keep `abortOnPluginFailure: false`, and the runbook must name removing the middleware as the recovery.
- The same bouncer key must exist in both namespaces before the sync; a missing `kube-system` Secret leaves the Traefik pod stuck at container-create, and a missing `security` key leaves the LAPI registering no `traefik` bouncer while AppSec answers 401 to every request.
- The route change must not widen exposure: the authentik host stays public and must not gain `lan-only`; only the WAF middleware is added.

---

### Task 1: The AppSec component in the CrowdSec release

**Files:**
- Modify: `cluster/helm/security/crowdsec/values.yaml`
- Test: `hack/tests/test_crowdsec_chart.py`

**Interfaces:**
- Produces: a rendered `Deployment`/`Service` pair named `crowdsec-appsec` / `crowdsec-appsec-service` in `security`, the `cs_features{feature="waf"}` series scraped from the pod on `6060`, and the LAPI env `BOUNCER_KEY_traefik` read from Secret `crowdsec-bouncer-key` key `traefik`.

- [ ] **Step 1: Write the failing tests**

Append to `ChartTests` in `hack/tests/test_crowdsec_chart.py`:

```python
    def test_appsec_is_enabled_on_nas_with_the_designed_size(self):
        appsec = self.crowdsec["appsec"]
        self.assertTrue(appsec["enabled"])
        self.assertEqual(appsec["nodeSelector"], {"kubernetes.io/hostname": "nas"})
        self.assertEqual(appsec["replicas"], 1)
        self.assertEqual(appsec["strategy"]["type"], "Recreate")
        self.assertEqual(appsec["resources"]["requests"]["cpu"], "100m")
        self.assertEqual(appsec["resources"]["requests"]["memory"], "192Mi")
        self.assertEqual(appsec["resources"]["limits"], {"memory": "768Mi"})

    def test_appsec_listens_on_7422_with_the_crs_config(self):
        acquisitions = self.crowdsec["appsec"]["acquisitions"]
        self.assertEqual(len(acquisitions), 1)
        acquisition = acquisitions[0]
        self.assertEqual(acquisition["source"], "appsec")
        self.assertEqual(acquisition["listen_addr"], "0.0.0.0:7422")
        self.assertEqual(acquisition["appsec_config"], "crowdsecurity/crs")

    def test_only_the_out_of_band_crs_collection_is_installed(self):
        env = {e["name"]: e.get("value") for e in self.crowdsec["appsec"]["env"]}
        self.assertEqual(env["COLLECTIONS"], "crowdsecurity/appsec-crs")

    def test_appsec_metrics_are_scraped_by_annotation(self):
        annotations = self.crowdsec["appsec"]["podAnnotations"]
        self.assertEqual(annotations["prometheus.io/scrape"], "true")
        self.assertEqual(annotations["prometheus.io/port"], "6060")

    def test_the_traefik_bouncer_key_is_a_secret_key_not_a_value(self):
        env = {e["name"]: e for e in self.crowdsec["lapi"]["env"]}
        ref = env["BOUNCER_KEY_traefik"]["valueFrom"]["secretKeyRef"]
        self.assertEqual((ref["name"], ref["key"]), ("crowdsec-bouncer-key", "traefik"))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest -q hack/tests/test_crowdsec_chart.py`
Expected: the five new tests fail (KeyError `appsec`, or missing `BOUNCER_KEY_traefik`).

- [ ] **Step 3: Add the `appsec` block to `cluster/helm/security/crowdsec/values.yaml`**

Immediately after the `lapi:` block and before `agent:`, add:

```yaml
  # The WAF component, in the same release and on the same node as the LAPI. It
  # is stateless (its state is the LAPI's decision list), so it needs no claim.
  # The body of a request is buffered in Traefik and sent here for inspection;
  # the LAPI is local, so the AppSec component's own authentication call never
  # leaves the node.
  appsec:
    enabled: true
    replicas: 1
    nodeSelector:
      kubernetes.io/hostname: nas
    strategy:
      type: Recreate
    # Upstream asks 500m / 250Mi. This is the design's starting point, to be
    # replaced by the first night's measurement.
    resources:
      requests:
        cpu: 100m
        memory: 192Mi
      limits:
        memory: 768Mi
    # Phase one: the out-of-band OWASP CRS only. The collection installs the
    # `crowdsecurity/crs` appsec config and the `crowdsec-appsec-outofband`
    # scenario; every CRS rule is evaluated and raises an alert, and none
    # blocks. In-band virtual-patching and generic rules are a later decision
    # after a week with zero false positives (design §6.3).
    env:
      - name: COLLECTIONS
        value: crowdsecurity/appsec-crs
    acquisitions:
      # The listener the Traefik plugin calls. `path: /` is the plugin's default
      # and matches `crowdsecAppsecPath` in the middleware.
      - source: appsec
        listen_addr: "0.0.0.0:7422"
        path: /
        appsec_config: crowdsecurity/crs
        labels:
          type: appsec
    # Prometheus scrapes pods by annotation. This pod's `/metrics` is where
    # `cs_features{feature="waf"}` is published; the LAPI reports `lapi` and
    # `capi`, never `waf`.
    podAnnotations:
      prometheus.io/scrape: "true"
      prometheus.io/port: "6060"
```

Add the second LAPI env entry beside `BOUNCER_KEY_firewall`:

```yaml
      # The bouncer key the Traefik plugin presents to AppSec. AppSec validates
      # it against the LAPI, so the LAPI has to know it under the bouncer name
      # `traefik`; the image's entrypoint registers every `BOUNCER_KEY_<name>`
      # from its environment. The value is the `traefik` key of the same
      # hand-made Secret as the firewall key, and a copy lives in `kube-system`
      # because a Secret does not cross namespaces (docs/secrets.md).
      - name: BOUNCER_KEY_traefik
        valueFrom:
          secretKeyRef:
            name: crowdsec-bouncer-key
            key: traefik
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest -q hack/tests/test_crowdsec_chart.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/security/crowdsec/values.yaml hack/tests/test_crowdsec_chart.py
git commit -m "🚀 feat(crowdsec): run AppSec on nas with the out-of-band CRS rules"
```

---

### Task 2: The plugin and the mounted bouncer key in the Traefik release

**Files:**
- Modify: `cluster/helm/platform/traefik/values.yaml`
- Test: `hack/tests/test_traefik_crowdsec_plugin.py` (create)

**Interfaces:**
- Produces: a static-config plugin entry named `crowdsec` (`github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin`, `v1.8.2`) and the file `/etc/crowdsec/traefik-bouncer-key` inside the Traefik pod, sourced from Secret `kube-system/crowdsec-bouncer-key` key `traefik`.

- [ ] **Step 1: Write the failing test**

Create `hack/tests/test_traefik_crowdsec_plugin.py`:

```python
"""The Traefik side of the AppSec call: the plugin declaration and the key file.

The middleware in `traefik-gate` reads the key from a path the Traefik pod must
already have mounted; a typo in either file leaves the plugin failing at start-up.
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
VALUES = ROOT / "cluster/helm/platform/traefik/values.yaml"


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.traefik = yaml.safe_load(VALUES.read_text())["traefik"]

    def test_the_plugin_is_pinned_to_the_release_tag(self):
        plugin = self.traefik["experimental"]["plugins"]["crowdsec"]
        self.assertEqual(
            plugin["moduleName"],
            "github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin",
        )
        self.assertEqual(plugin["version"], "v1.8.2")

    def test_a_plugin_failure_does_not_stop_the_router(self):
        # The router is the house's front door; a plugin that cannot be fetched
        # must cost the WAF, not the whole cluster's ingress.
        self.assertFalse(self.traefik["experimental"]["abortOnPluginFailure"])

    def test_the_bouncer_key_is_mounted_from_a_kube_system_secret(self):
        volumes = {v["name"]: v for v in self.traefik["deployment"]["additionalVolumes"]}
        secret = volumes["crowdsec-appsec-key"]["secret"]
        self.assertEqual(secret["secretName"], "crowdsec-bouncer-key")
        self.assertEqual(secret["items"], [{"key": "traefik", "path": "traefik-bouncer-key"}])
        mounts = {m["name"]: m for m in self.traefik["additionalVolumeMounts"]}
        self.assertEqual(mounts["crowdsec-appsec-key"]["mountPath"], "/etc/crowdsec")
        self.assertTrue(mounts["crowdsec-appsec-key"]["readOnly"])
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest -q hack/tests/test_traefik_crowdsec_plugin.py`
Expected: FAIL with `KeyError: 'experimental'`.

- [ ] **Step 3: Add the plugin and the volume to `cluster/helm/platform/traefik/values.yaml`**

Under `traefik:`, beside `global:`, add:

```yaml
  # The AppSec bouncer. It is a Go plugin loaded by Traefik's Yaegi runtime, not
  # a separately built image, so the official image is enough. `abortOnPluginFailure`
  # stays false: the router is the house's front door, and a plugin that cannot be
  # fetched must cost the WAF, not every route.
  experimental:
    abortOnPluginFailure: false
    plugins:
      crowdsec:
        moduleName: github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin
        version: v1.8.2
```

Add the volume under `traefik.deployment.additionalVolumes`:

```yaml
      # The bouncer key the `crowdsec` plugin presents to AppSec. A Secret cannot
      # cross namespaces, so this is a copy of `security/crowdsec-bouncer-key`
      # key `traefik` in `kube-system` (docs/secrets.md). `items` mounts the one
      # key, named for the file the middleware's `crowdsecLapiKeyFile` reads.
      - name: crowdsec-appsec-key
        secret:
          secretName: crowdsec-bouncer-key
          items:
            - key: traefik
              path: traefik-bouncer-key
```

Add the mount under `traefik.additionalVolumeMounts`:

```yaml
    - name: crowdsec-appsec-key
      mountPath: /etc/crowdsec
      readOnly: true
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python3 -m pytest -q hack/tests/test_traefik_crowdsec_plugin.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/platform/traefik/values.yaml hack/tests/test_traefik_crowdsec_plugin.py
git commit -m "🚀 feat(traefik): load the CrowdSec AppSec plugin and mount its key"
```

---

### Task 3: The AppSec middleware in `traefik-gate`

**Files:**
- Create: `cluster/helm/platform/traefik-gate/templates/appsec.yaml`
- Modify: `cluster/helm/platform/traefik-gate/values.yaml`
- Modify: `cluster/helm/platform/traefik-gate/README.md`
- Test: `hack/tests/test_traefik_gate_appsec.py` (create)

**Interfaces:**
- Produces: `kube-system/Middleware crowdsec-appsec`, whose `spec.plugin.crowdsec` is the fail-open AppSec configuration; routes reference it as `kube-system-crowdsec-appsec@kubernetescrd`.

- [ ] **Step 1: Write the failing test**

Create `hack/tests/test_traefik_gate_appsec.py`:

```python
"""The AppSec middleware, rendered: the one object the authentik route attaches."""

import pathlib
import subprocess
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/platform/traefik-gate"


def render():
    out = subprocess.run(
        ["helm", "template", "test", str(CHART), "-f", str(CHART / "values.yaml")],
        check=True, capture_output=True, text=True,
    )
    return [d for d in yaml.safe_load_all(out.stdout) if d]


class AppSecMiddlewareTests(unittest.TestCase):
    def setUp(self):
        docs = render()
        self.middlewares = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Middleware"}
        self.middleware = self.middlewares["crowdsec-appsec"]
        self.plugin = self.middleware["spec"]["plugin"]["crowdsec"]

    def test_it_calls_the_appsec_service_in_appsec_mode(self):
        self.assertIs(self.plugin["enabled"], True)
        self.assertEqual(self.plugin["crowdsecMode"], "appsec")
        self.assertIs(self.plugin["crowdsecAppsecEnabled"], True)
        self.assertEqual(
            self.plugin["crowdsecAppsecHost"], "crowdsec-appsec-service.security:7422"
        )

    def test_every_failure_path_lets_the_sign_in_through(self):
        self.assertIs(self.plugin["crowdsecAppsecFailureBlock"], False)
        self.assertIs(self.plugin["crowdsecAppsecUnreachableBlock"], False)
        self.assertIs(self.plugin["crowdsecAppsecUnreadableBodyBlock"], False)
        # The 10 MB default is the design's choice; an explicit value here would
        # silently change what is inspected.
        self.assertNotIn("crowdsecAppsecBodyLimit", self.plugin)

    def test_the_key_comes_from_the_mounted_file(self):
        self.assertEqual(
            self.plugin["crowdsecLapiKeyFile"], "/etc/crowdsec/traefik-bouncer-key"
        )
        self.assertNotIn("crowdsecLapiKey", self.plugin)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest -q hack/tests/test_traefik_gate_appsec.py`
Expected: FAIL with `KeyError: 'crowdsec-appsec'`.

- [ ] **Step 3: Add the values block**

In `cluster/helm/platform/traefik-gate/values.yaml`:

```yaml
appsec:
  # The route this is attached to is the public authentik sign-in page, so the
  # middleware is fail-open on every error path: an AppSec outage must cost the
  # WAF, never the identity provider.
  enabled: true
  host: crowdsec-appsec-service.security:7422
  # Mounted into the Traefik pod from `kube-system/crowdsec-bouncer-key`
  # (cluster/helm/platform/traefik/values.yaml). The plugin reads this file
  # itself and never holds the value in a CRD.
  keyFile: /etc/crowdsec/traefik-bouncer-key
```

- [ ] **Step 4: Create `cluster/helm/platform/traefik-gate/templates/appsec.yaml`**

```yaml
{{- if .Values.appsec.enabled }}
{{- $appsec := required "appsec.host must name the AppSec Service" .Values.appsec.host }}
{{- $key := required "appsec.keyFile must name the mounted bouncer key" .Values.appsec.keyFile }}
apiVersion: {{ .Values.traefik.apiVersion }}
kind: Middleware
metadata:
  name: crowdsec-appsec
  namespace: kube-system
  labels:
    app.kubernetes.io/name: traefik-gate
    app.kubernetes.io/instance: {{ .Release.Name }}
spec:
  plugin:
    crowdsec:
      enabled: true
      # `appsec`, not `live`: the nftables bouncer already drops a banned
      # address on every port, including the ones Traefik never sees. One
      # enforcement point, not two.
      crowdsecMode: appsec
      crowdsecAppsecEnabled: true
      crowdsecAppsecHost: {{ $appsec | quote }}
      crowdsecAppsecPath: "/"
      # All three false: a WAF that takes the sign-in page down with it is worse
      # than no WAF. The trade is silent protection loss, which the AppSec
      # metrics endpoint is where to see.
      crowdsecAppsecFailureBlock: false
      crowdsecAppsecUnreachableBlock: false
      crowdsecAppsecUnreadableBodyBlock: false
      crowdsecLapiKeyFile: {{ $key | quote }}
{{- end }}
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `python3 -m pytest -q hack/tests/test_traefik_gate_appsec.py`
Expected: PASS.

- [ ] **Step 6: Update the chart README**

Add a paragraph explaining `crowdsec-appsec` is not a gate: it inspects the request through AppSec, only the authentik route references it, and every failure knob is false. Commit with the rest of this task.

- [ ] **Step 7: Commit**

```bash
git add cluster/helm/platform/traefik-gate/values.yaml \
        cluster/helm/platform/traefik-gate/templates/appsec.yaml \
        cluster/helm/platform/traefik-gate/README.md \
        hack/tests/test_traefik_gate_appsec.py
git commit -m "🚀 feat(traefik-gate): add the fail-open CrowdSec AppSec middleware"
```

---

### Task 4: Attach it to the authentik route only

**Files:**
- Modify: `cluster/helm/authentik/templates/ingressroute.yaml`
- Test: `hack/tests/test_authentik_appsec_route.py` (create)

**Interfaces:**
- Consumes: `kube-system-crowdsec-appsec@kubernetescrd` from Task 3.
- Produces: the authentik `websecure` route lists `crowdsec-appsec` before `security`; no other route changes.

- [ ] **Step 1: Write the failing test**

Create `hack/tests/test_authentik_appsec_route.py`:

```python
"""The first and only route the WAF inspects, read from the template itself.

The authentik chart depends on the upstream chart, so this test reads the local
template rather than building the dependency tree: the route is this repo's
object and the middleware names are the interface.
"""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ROUTE = ROOT / "cluster/helm/authentik/templates/ingressroute.yaml"


class AppSecRouteTests(unittest.TestCase):
    def setUp(self):
        self.text = ROUTE.read_text()

    def test_the_websecure_route_attaches_the_waf(self):
        self.assertIn("name: kube-system-crowdsec-appsec@kubernetescrd", self.text)

    def test_the_redirect_router_does_not(self):
        # The `web` router only answers a 301; buffering a body to inspect it
        # there is work for no decision, and it is not the route the design
        # measured.
        redirect = self.text.split("authentik-kub-home-redirect", 1)[1]
        self.assertNotIn("crowdsec-appsec", redirect)

    def test_the_public_route_does_not_gain_the_lan_gate(self):
        self.assertNotIn("lan-only", self.text)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python3 -m pytest -q hack/tests/test_authentik_appsec_route.py`
Expected: FAIL on the first assertion.

- [ ] **Step 3: Add the reference**

In the `websecure` route's `middlewares` list, add the WAF before `security`:

```yaml
      middlewares:
        - name: kube-system-crowdsec-appsec@kubernetescrd
        - name: kube-system-security@kubernetescrd
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `python3 -m pytest -q hack/tests/test_authentik_appsec_route.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/authentik/templates/ingressroute.yaml hack/tests/test_authentik_appsec_route.py
git commit -m "🚀 feat(authentik): inspect the sign-in route through AppSec"
```

---

### Task 5: The pages, regenerated routes, and the operator steps

**Files:**
- Modify: `docs/secrets.md`
- Modify: `docs/runbooks/crowdsec.md`
- Modify (generated): `docs/reference/routes.md`

**Interfaces:**
- Consumes: the secret key names from Task 1, the middleware from Task 3, the route from Task 4.

- [ ] **Step 1: Update `docs/secrets.md`**

Change the `crowdsec-bouncer-key` row to name both namespaces and both keys:

> `crowdsec-bouncer-key` | `security`, `kube-system` | `api-key` → `BOUNCER_KEY_firewall` …; `traefik` → `BOUNCER_KEY_traefik` on the LAPI and the same value in the `kube-system` copy, which the Traefik pod mounts as `/etc/crowdsec/traefik-bouncer-key` for the `crowdsec` plugin. Made by hand and identical in both namespaces, because a Secret does not cross namespaces.

Add the operator steps beside the `crowdsec-lapi-secrets` block: generate one value, patch the `security` Secret with the `traefik` key, create the `kube-system` copy, and note that rotating it needs `cscli bouncers delete traefik` before the LAPI restart, because the start script skips a bouncer name that already exists.

- [ ] **Step 2: Update `docs/runbooks/crowdsec.md`**

Add:
- an **AppSec** row to *What is where* (`Deployment crowdsec-appsec` on `nas`, `crowdsec-appsec-service:7422`, `cs_features{feature="waf"}` from the pod's `6060`);
- a short *The WAF* section: mode `appsec`, the plugin, the route, out-of-band CRS, fail-open;
- a **proof 7**: a benign sign-in keeps its status and body and appears in the AppSec access metrics; a path-traversal probe raises an alert and does not block; the browser sign-in and its failure path still render (this one is the operator's, because it needs a browser);
- the recovery when the plugin fails to load: remove the middleware reference from the authentik route and re-sync, which restores the page without the WAF.

- [ ] **Step 3: Regenerate the routes page**

Run: `python3 hack/gen_docs.py --write --only routes`
Expected: the `authentik.kub.home.ashudev.com` row's Gate becomes `crowdsec-appsec`, `security`, `redirect-https`; nothing else moves.

- [ ] **Step 4: Commit**

```bash
git add docs/secrets.md docs/runbooks/crowdsec.md docs/reference/routes.md
git commit -m "📝 docs(crowdsec): the AppSec key, the route and the proof"
```

---

### Task 6: Verify, then hand over

- [ ] **Step 1: Chart checks**

```bash
hack/check-charts.sh --only security
hack/check-charts.sh --only platform
hack/check-charts.sh --only authentik
```
Expected: all OK.

- [ ] **Step 2: Exposure and docs**

```bash
hack/check-exposure.sh
hack/check-docs.sh --base origin/develop
```
Expected: exit 0. `docs/reference/routes.md` must match the regeneration.

- [ ] **Step 3: Full suite**

```bash
umask 022 && uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
```
Expected: zero failures (the two known `umask 077` failures stay on `origin/develop`; run under `umask 022`).

- [ ] **Step 4: Render proof**

```bash
helm template test cluster/helm/security/crowdsec -f cluster/helm/security/crowdsec/values.yaml | grep -E 'crowdsec-appsec|BOUNCER_KEY_traefik|7422'
helm template test cluster/helm/platform/traefik-gate -f cluster/helm/platform/traefik-gate/values.yaml | grep -E 'crowdsec-appsec|crowdsecAppsec'
```
Expected: one AppSec Deployment/Service, the env from the Secret, the acquisition on 7422, and the middleware with mode `appsec`.

- [ ] **Step 5: Security pass and handover**

Send the diff to `auditor` for one reading (trust boundary: a public sign-in route, request bodies, a bouncer key). Then the standard handover: `Security:`, `Observability:`, `Memory:`, `PR:`, `Cards:`, `Verification:` lines, the audit, and `vk move homelab 1228 Validation`.

- [ ] **Step 6: Live proof (operator, after secrets and sync)**

The two Secrets and the sync are the operator's: the session cannot create Secrets. The live proof is marked unrun in the handover, exactly as #1227 left its proof 6.
