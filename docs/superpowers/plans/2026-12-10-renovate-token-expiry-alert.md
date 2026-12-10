# Renovate token expiry alert — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Grafana rule warns a month before the fine-grained GitHub token behind Renovate expires, so the nightly dependency pull requests never stop on a 401.

**Architecture:** A daily CronJob in the `renovate` chart calls `GET /user` with the token the chart already mounts, reads GitHub's `github-authentication-token-expiration` response header, and writes it as `renovate_token_expiry_timestamp_seconds` into `/var/lib/node-exporter/textfile/renovate_token.prom` on `nas`. The `snapraid-exporter` Deployment already serves that directory through node-exporter's textfile collector, so the series arrives without a new exporter. A rule in Grafana's `homelab-core` group subtracts the timestamp from `time()` and compares the remainder with 30 days in its threshold.

**Tech Stack:** Helm 3, `curlimages/curl` (Alpine: busybox `date`, `awk`), node-exporter 1.13.1 textfile collector, Grafana unified alerting (provisioning API v1).

**Spec:** the card's body, [homelab#594](https://vikunja.kub.internal/tasks/849); the house facts it builds on are in `docs/observability-conventions.md` and `docs/reference/alerts.md`.

## Global Constraints

- Metric name exactly `renovate_token_expiry_timestamp_seconds`, no labels, value is Unix seconds of the **expiry**, never a countdown.
- Marker path on the host: `/var/lib/node-exporter/textfile/renovate_token.prom`, mode `0644`. The directory is created by `ansible/roles/snapraid` as `0755 root:root` and is **not** touched by this change.
- The writer runs as UID 0: the directory is root-owned `0755`, so a non-root UID cannot create the file, and `fsGroup` does not apply to `hostPath`.
- The job tolerates a failed write and a failed fetch by exiting non-zero **before** replacing the marker, so a live marker is never truncated. `JobFailed` (namespace-wide, `board=card`) is the notice for that.
- Rule `RenovateTokenExpiring`, group `homelab-core` (300 s), `for: 1h`, `noDataState: Alerting`, `execErrState: OK`, labels `severity: warning` and `board: card`.
- Rules are never committed: created through `POST /api/v1/provisioning/alert-rules` after the merge, recorded in `docs/reference/alerts.md`.
- `cluster/argocd/**` files use **CRLF**; everything else LF. 2-space YAML, no tabs.
- The chart's `appVersion` must stay the version of the first `image.tag` in `values.yaml` (`hack/check-app-version.sh`); the curl image is pinned **after** it.
- Gitmoji commit prefixes (`🚀 feat:`, `📝 docs:`, `🐛 fix:`).

## Review Focus

- A classic (non-fine-grained) token or a renamed header answers no expiry line: the job must fail loudly, not write `0` — a marker holding `0` would fire the alert forever and teach the reader to ignore it.
- A GitHub outage at 04:00 must leave the previous marker in place: the timestamp is monotonic, so the old value still names the right expiry.
- A half-written marker would make node-exporter reject the **whole** directory on `snapraid-exporter`, taking `SnapraidParityStale` down with it: the write is a temp file plus `rename(2)` inside one directory.
- The job must not be able to write anywhere but that directory: no claim, no service-account token, root filesystem read-only, every capability dropped.
- The pod cannot create the file if it runs as anyone but root: a permission failure must show as a failed Job, not as a marker that silently stays absent.

---

### Task 1: The daily job that reads the header

**Files:**
- Create: `cluster/helm/renovate/templates/_helpers.tpl`
- Create: `cluster/helm/renovate/templates/cronjob-token-expiry.yaml`
- Modify: `cluster/helm/renovate/values.yaml`
- Modify: `cluster/helm/renovate/README.md` (the object count and a section on the marker)

**Interfaces:**
- Produces: CronJob `renovate/renovate-token-expiry`, writing
  `/var/lib/node-exporter/textfile/renovate_token.prom` on `nas` with `renovate_token_expiry_timestamp_seconds <epoch>`, once a day at 04:00 Europe/Paris.
- Consumes: Secret `renovate`, key `RENOVATE_TOKEN` (the same Secret the upstream CronJob mounts), and the host directory `snapraid-exporter` already serves.

- [ ] **Step 1: Copy the five name helpers**

Copy `app.name`, `app.fullname`, `app.chart`, `app.labels` and `app.selectorLabels` verbatim from
`cluster/helm/monitoring/snapraid-exporter/templates/_helpers.tpl` (it is the
`cluster/helm/media-stack/autobrr` set, minus the claim and service-account helpers). Change nothing
in them.

- [ ] **Step 2: Pin the image and the job's knobs in `values.yaml`**

Append after the `renovate:` block. The `# renovate:` annotation is what lets the tooling that reads
this repo update the pin; the tag must be a published `curlimages/curl` release, and `8.23.0` is the
one Grafana's chart already pins in `cluster/helm/monitoring/grafana/values.yaml`.

```yaml
  # The expiry reader. `curlimages/curl` is Alpine, so its `date` and `awk` are
  # busybox's: the header is parsed with `date -u -d "<value without ' UTC'>"`.
  # It is pinned here, after the renovate image, because requirement 1 of
  # docs/charts/README.md reads the FIRST tag in this file as the appVersion.
  tokenExpiry:
    # -- A second object in this chart, so it is named for what it is rather
    # than for the release; `app.fullname` takes it from fullnameOverride.
    fullnameOverride: renovate-token-expiry
    image:
      repository: curlimages/curl
      # renovate: datasource=docker depName=curlimages/curl
      tag: "8.23.0"
      pullPolicy: IfNotPresent
    schedule: "0 4 * * *"
    timeZone: Europe/Paris
    # -- The directory node-exporter's textfile collector reads on nas, served by
    # snapraid-exporter. Created by ansible/roles/snapraid as 0755 root:root, so
    # the pod runs as root: a non-root UID cannot create the file in it, and
    # fsGroup does not apply to a hostPath.
    textfileDirectory: /var/lib/node-exporter/textfile
    nodeSelector:
      kubernetes.io/hostname: nas
    resources:
      requests:
        cpu: 5m
        memory: 16Mi
      limits:
        memory: 32Mi
```

At the top of the file, under the header comment, add:

```yaml
# fullnameOverride names the token-expiry CronJob. The upstream chart names its
# own objects under its own values, so this key does not reach them.
fullnameOverride: renovate-token-expiry
```

- [ ] **Step 3: Write the job**

Create `templates/cronjob-token-expiry.yaml`. The script is exact: it must not write a marker
holding anything but a positive epoch.

```yaml
{{- $v := .Values.tokenExpiry }}
apiVersion: batch/v1
kind: CronJob
metadata:
  name: {{ $v.fullnameOverride }}
  labels:
    {{- include "app.labels" . | nindent 4 }}
spec:
  schedule: {{ $v.schedule | quote }}
  timeZone: {{ $v.timeZone | quote }}
  concurrencyPolicy: Forbid
  startingDeadlineSeconds: 600
  successfulJobsHistoryLimit: 1
  failedJobsHistoryLimit: 1
  jobTemplate:
    spec:
      backoffLimit: 1
      activeDeadlineSeconds: 120
      ttlSecondsAfterFinished: 259200
      template:
        metadata:
          labels:
            {{- include "app.selectorLabels" . | nindent 8 }}
        spec:
          restartPolicy: OnFailure
          automountServiceAccountToken: false
          nodeSelector:
            {{- toYaml $v.nodeSelector | nindent 12 }}
          securityContext:
            runAsUser: 0
            runAsGroup: 0
            runAsNonRoot: false
            seccompProfile:
              type: RuntimeDefault
          containers:
            - name: token-expiry
              image: "{{ $v.image.repository }}:{{ $v.image.tag }}"
              imagePullPolicy: {{ $v.image.pullPolicy }}
              command: ["/bin/sh", "-c"]
              args:
                - |
                  set -eu
                  header=$(curl -fsS -D - -o /dev/null \
                    -H "Authorization: Bearer $RENOVATE_TOKEN" \
                    https://api.github.com/user \
                    | tr -d '\r' \
                    | awk -F': ' 'tolower($1) == "github-authentication-token-expiration" { print $2 }')
                  if [ -z "$header" ]; then
                    echo "no github-authentication-token-expiration header: a classic token, or GitHub changed the API" >&2
                    exit 1
                  fi
                  epoch=$(date -u -d "${header% UTC}" +%s)
                  case "$epoch" in
                    ''|*[!0-9]*) echo "cannot read the expiry '$header' as a time" >&2; exit 1 ;;
                  esac
                  tmp="/textfile/.renovate_token.prom.$$"
                  {
                    printf '# HELP renovate_token_expiry_timestamp_seconds Unix time the Renovate GitHub token expires, read from GitHub by renovate-token-expiry.\n'
                    printf '# TYPE renovate_token_expiry_timestamp_seconds gauge\n'
                    printf 'renovate_token_expiry_timestamp_seconds %s\n' "$epoch"
                  } > "$tmp"
                  chmod 0644 "$tmp"
                  mv "$tmp" /textfile/renovate_token.prom
                  echo "renovate token expires $header"
              env:
                - name: RENOVATE_TOKEN
                  valueFrom:
                    secretKeyRef:
                      name: renovate
                      key: RENOVATE_TOKEN
              securityContext:
                allowPrivilegeEscalation: false
                readOnlyRootFilesystem: true
                capabilities:
                  drop:
                    - ALL
              resources:
                {{- toYaml $v.resources | nindent 16 }}
              volumeMounts:
                - name: textfile
                  mountPath: /textfile
          volumes:
            - name: textfile
              hostPath:
                path: {{ $v.textfileDirectory }}
                type: Directory
```

- [ ] **Step 4: Prove the script against a stub, and prove the render**

Run the job's `args` body with a stubbed `curl` in the same image the job uses:

```bash
docker run --rm --entrypoint /bin/sh -v "$PWD/hack:/mnt:ro" curlimages/curl:8.23.0 -c '
  mkdir -p /tmp/t
  curl() { printf "HTTP/2 200\r\ngithub-authentication-token-expiration: 2027-11-25 23:00:00 UTC\r\n\r\n"; }
  echo "stub run"'
```

Expected: `1827183600` from `date -u -d "2027-11-25 23:00:00" +%s` (measured 2026-12-10 in
`curlimages/curl:8.23.0`). Then run a second stand-in proving the no-header branch exits `1` — the
empty `header` reaches the `if` and the script stops before `mv`.

Then build the dependency once and render:

```bash
helm dependency build cluster/helm/renovate
helm lint cluster/helm/renovate
helm template renovate cluster/helm/renovate -n renovate \
  | grep -E 'kind: CronJob|name: renovate-token-expiry|2027|textfile|runAsUser|replicas|skip' -n
```

Expected: `helm lint` 0 failures; two CronJobs render (the upstream `renovate` and
`renovate-token-expiry`); the expiry job carries `runAsUser: 0`, the Secret reference, and
`path: /var/lib/node-exporter/textfile`.

- [ ] **Step 5: Run the chart gates**

```bash
hack/check-charts.sh --only renovate
hack/check-app-version.sh --only renovate
```

Expected: both exit 0; the second still reads `appVersion 45.23.2` from the renovate image, not from
the curl image.

- [ ] **Step 6: Commit**

```bash
git add cluster/helm/renovate
git commit -m "🚀 feat(renovate): write the token's expiry as a textfile metric"
```

---

### Task 2: The written record

**Files:**
- Modify: `docs/reference/alerts.md`
- Modify: `docs/reference/metrics.md`
- Modify: `docs/observability-conventions.md`
- Modify: `docs/runbooks/renovate.md`

**Interfaces:**
- Consumes: the metric name and path from Task 1, and the rule body created in Task 4.

- [ ] **Step 1: Record the rule in `docs/reference/alerts.md`**

- Header counts move by one: `homelab-core` **42 → 43** rules, total **75 → 76**, and the
  evaluation load line from **41.4** to **41.6 a minute** (33 × 60 s + 43 × 300 s = 41.6). Re-read the
  header first: the numbers there are the authority, and a rule added since 2026-12-10 moves them.
- One table row after the `GrafanaRelayDeliveryFailing` row:
  `| `RenovateTokenExpiring` | the fine-grained GitHub token behind Renovate expires in under 30 days | 1h | warning (board card) | inactive |`
- One prose paragraph after the certificate rules, saying: the job `renovate-token-expiry` calls
  `GET /user` daily, GitHub answers the expiry in the `github-authentication-token-expiration` header,
  the epoch lands in `/var/lib/node-exporter/textfile/renovate_token.prom`, `snapraid-exporter` serves
  that directory, and the threshold is 30 days because the token's recorded renewal date
  (2027-10-26) is exactly one month before its expiry (2027-11-25 23:00 UTC).
- The no-data sentence: `noDataState` is `Alerting` for this rule too — a missing marker is the file
  lost or the job never having run, and the reader must not mistake it for a healthy token. Keep
  `execErrState: OK`.
- A known-gap bullet only if true after the work: the alert reads an expiry, so it cannot notice that
  Renovate's **permissions** were narrowed — GitHub publishes nothing about them.

- [ ] **Step 2: Add the metric to `docs/reference/metrics.md`**

Extend the SnapRAID entry (the paragraph that begins "**SnapRAID** (`snapraid-exporter` on `nas`, one
metric)") rather than adding a second section: it is the same directory and the same exporter. State
that `renovate-token-expiry` writes `renovate_token_expiry_timestamp_seconds` there, that the value is
read from GitHub's response header, not measured, and that `node_scrape_collector_success` answering
`0` now means one of two files was rejected.

- [ ] **Step 3: Update the exporter's description in `docs/observability-conventions.md`**

- The sentence that says `snapraid-exporter` serves "the one file the snapraid runner writes" becomes
  the two files it serves, and names the second writer.
- No other change: the exporter, its placement and its scrape stay as they are.

- [ ] **Step 4: Record the watch in `docs/runbooks/renovate.md`**

Under **The token**, after the table: one paragraph saying the expiry is no longer only a hand-written
table — the `renovate-token-expiry` CronJob reads the same header daily, and `RenovateTokenExpiring`
files a card and a Discord message 30 days before it, which is the recorded renewal date. Then a line
in the runbook's troubleshooting table: an alert saying the token expires → renew it at the provider,
patch Secret `renovate`, and let the next 04:00 run rewrite the marker (no cluster action needed).

- [ ] **Step 5: Check the docs**

```bash
hack/check-docs.sh
grep -rn "RenovateTokenExpiring\|renovate_token_expiry_timestamp_seconds" docs/ | wc -l
grep -n "renovate-token-expiry" docs/runbooks/renovate.md
```

Expected: `check-docs.sh` passes (every cited path exists, every touched page carries its banner,
no page holds a secret-shaped value); both names appear in the docs.

- [ ] **Step 6: Commit**

```bash
git add docs/reference/alerts.md docs/reference/metrics.md docs/observability-conventions.md docs/runbooks/renovate.md
git commit -m "📝 docs(monitoring): record the Renovate token expiry alert"
```

---

### Task 3: The gate and the pull request

**Files:** none.

- [ ] **Step 1: Run every check on this tree**

```bash
hack/check-charts.sh
hack/check-app-version.sh
hack/check-docs.sh
hack/check-exposure.sh
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
```

Expected: every chart clean, exposure unchanged (no route added), zero test failures.

- [ ] **Step 2: Check the ArgoCD paths resolve**

```bash
while read -r p; do [ -d "$p" ] || echo "BROKEN PATH $p"; done < <(
  grep -rh '^    path:' cluster/argocd/projects | sed 's/^    path: *//' | tr -d "\"' \r")
```

Expected: no `BROKEN PATH` line.

- [ ] **Step 3: Rebase and push, then open the pull request against `develop`**

```bash
git fetch origin
git rebase origin/develop
git push origin feature/renovate-token-expiry-alert
```

The body says what the marker is, why a daily job rather than the Renovate run itself (a broken
Renovate run must not be able to hide the expiry), why the writer runs as root (a root-owned `0755`
host directory), and that the rule is created after the merge because it reads a metric that does not
exist until the first job succeeds.

---

### Task 4: The rule, its three states, and the card (after the merge to `develop`)

**Files:** none (Grafana's database; the evidence goes into the card's handover).

**Interfaces:**
- Consumes: the metric from Task 1, once ArgoCD has synced `develop` and the CronJob has run.

- [ ] **Step 1: Confirm the writer and the series**

```bash
kubectl -n renovate get cronjob renovate-token-expiry
kubectl -n renovate get jobs --sort-by=.metadata.creationTimestamp | tail -3
curl -sG -u "ops:$PROMETHEUS_AUTH_PASSWORD" http://prometheus.kub.internal/api/v1/query \
  --data-urlencode 'query=renovate_token_expiry_timestamp_seconds'
```

Expected: the CronJob exists; if the 04:00 run has not happened yet, trigger it the way
`docs/runbooks/renovate.md` triggers the nightly one. The series must answer `1827183600`
(2027-11-25T23:00:00Z) — the exact second the runbook's table records.

- [ ] **Step 2: Create the rule**

`POST https://grafana.kub.internal/api/v1/provisioning/alert-rules` with
`Authorization: Bearer $GRAFANA_TOKEN` and `--cacert ~/.config/secrets/kub-local/local-ca.pem`. The
shape is `SnapraidParityStale`'s; `PBFA97CFB590B2093` is the Prometheus datasource uid.

```json
{
  "folderUID": "homelab",
  "ruleGroup": "homelab-core",
  "title": "RenovateTokenExpiring",
  "condition": "C",
  "for": "1h",
  "noDataState": "Alerting",
  "execErrState": "OK",
  "isPaused": false,
  "labels": {"severity": "warning", "board": "card"},
  "annotations": {
    "summary": "The Renovate GitHub token expires within 30 days",
    "description": "The fine-grained token in Secret renovate/RENOVATE_TOKEN expires on the timestamp this rule reads. Renew it at the provider (it is recorded as expiring 2027-11-25 23:00 UTC), patch the Secret with the new value, and let the 04:00 run rewrite the marker — no cluster action needed. A [no value] summary means the marker /var/lib/node-exporter/textfile/renovate_token.prom or the snapraid-exporter pod is missing, not that the token is healthy. Runbook: docs/runbooks/renovate.md.",
    "runbook_url": "https://github.com/vyrtualsynthese/homelab/blob/develop/docs/runbooks/renovate.md"
  },
  "data": [
    {
      "refId": "A",
      "queryType": "",
      "relativeTimeRange": {"from": 600, "to": 0},
      "datasourceUid": "PBFA97CFB590B2093",
      "model": {
        "editorMode": "code",
        "expr": "renovate_token_expiry_timestamp_seconds - time()",
        "instant": true,
        "intervalMs": 1000,
        "maxDataPoints": 43200,
        "range": false,
        "refId": "A"
      }
    },
    {
      "refId": "C",
      "queryType": "",
      "relativeTimeRange": {"from": 0, "to": 0},
      "datasourceUid": "__expr__",
      "model": {
        "conditions": [
          {
            "evaluator": {"params": [2592000], "type": "lt"},
            "operator": {"type": "and"},
            "query": {"params": ["A"]},
            "reducer": {"type": "last"},
            "type": "query"
          }
        ],
        "datasource": {"type": "__expr__", "uid": "__expr__"},
        "expression": "A",
        "intervalMs": 1000,
        "maxDataPoints": 43200,
        "refId": "C",
        "type": "threshold"
      }
    }
  ]
}
```

Expected: `201` with a `uid`. Record it.

- [ ] **Step 3: Prove Normal against the real series**

Wait one rule evaluation (≤ 300 s), then:

```bash
curl -s --cacert ~/.config/secrets/kub-local/local-ca.pem -H "Authorization: Bearer $GRAFANA_TOKEN" \
  https://grafana.kub.internal/api/prometheus/grafana/api/v1/rules \
  | python3 -c 'import json,sys
d=json.load(sys.stdin)
for g in d["data"]["groups"]:
  for r in g["rules"]:
    if r["name"]=="RenovateTokenExpiring": print(r["state"], r["health"])'
```

Expected: `inactive ok` — 350 days remain.

- [ ] **Step 4: Prove it fires on a token 20 days out, without touching the live marker**

Silence the notifications first, so a real firing is seen, not heard:

```bash
curl -s --cacert ~/.config/secrets/kub-local/local-ca.pem -H "Authorization: Bearer $GRAFANA_TOKEN" \
  -H 'Content-Type: application/json' -X POST https://grafana.kub.internal/api/v1/silences \
  -d '{"matchers":[{"name":"alertname","value":"RenovateTokenExpiring","isRegex":false}],"startsAt":"'"$(date -u +%FT%TZ)"'","endsAt":"'"$(date -u -d '+2 hours' +%FT%TZ)"'","comment":"card 849 verification"}'
```

Then rewrite the marker with a timestamp 20 days ahead, the way the job writes it:

```bash
ansible nas -b -m shell -a 'tmp=/var/lib/node-exporter/textfile/.renovate_token.prom.test; { printf "# HELP renovate_token_expiry_timestamp_seconds test\n# TYPE renovate_token_expiry_timestamp_seconds gauge\n"; printf "renovate_token_expiry_timestamp_seconds %s\n" "$(date -d "+20 days" +%s)"; } > "$tmp" && chmod 0644 "$tmp" && mv "$tmp" /var/lib/node-exporter/textfile/renovate_token.prom'
```

Wait for the next scrape and the `for: 1h` window (one hour). Expected: `pending`, then `firing`,
with the rule's summary in the Discord template and a card on the `alerts` board once the silence is
removed. This is the slow state; record the `pending` observation if an hour cannot be waited, and
finish the `firing` observation after the merge in the same session.

- [ ] **Step 5: Put the real marker back and prove Normal**

Re-run the job's own write by triggering the CronJob at its real schedule, or wait for 04:00. Then
read the rule back: `inactive`, and `renovate_token_expiry_timestamp_seconds - time()` above
`2592000`. Delete the silence.

- [ ] **Step 6: Read the group back and make the page agree**

```bash
curl -s --cacert ~/.config/secrets/kub-local/local-ca.pem -H "Authorization: Bearer $GRAFANA_TOKEN" \
  https://grafana.kub.internal/api/v1/provisioning/folder/homelab/rule-groups/homelab-core \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["interval"], len(d["rules"]))'
```

Expected: `300 43`. If it disagrees with `docs/reference/alerts.md`, correct that page in a one-file
commit.

- [ ] **Step 7: Hand the card over**

The four facts, the PR link, the rule's uid, the three states, and the card moved to `Validation` with
`percent_done: 1.0`. Then write the session's memory summary.

---

## Deltas between this plan and what shipped

Recorded after the security reading and the whole-branch review, so the plan does not describe a
script that is not the one running.

- **The GET is its own step.** The plan piped `curl` into `tr` into `awk`, and a pipeline reports
  `awk`'s status: a `401` from an expired or revoked token fell into the empty-header branch and was
  reported as "a classic token". The shipped script captures the response first and names the `401`.
- **The epoch has a bound.** A digit string naming 2099 would have been written and would have muted
  the alert for as long as it claimed. The shipped script refuses anything outside `now - 1 day` ..
  `now + 2 years`.
- **The stale temp file is removed.** A killed run's `.renovate_token.prom.<pid>` is invisible to
  node-exporter 1.13.1, which reads only `*.prom` (its source, read 2026-12-10), but the next
  successful run deletes it anyway.
- **The job takes its name from `app.fullname`.** The plan gave `tokenExpiry` its own
  `fullnameOverride` key; the shipped shape sets the top-level `fullnameOverride` and
  `nameOverride`, which is the form `docs/charts/README.md` requirement 7 asks for and keeps the
  values block at the root, where `.Values.tokenExpiry` resolves.
