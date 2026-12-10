# Authenticate the relay's POST /alert — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** `POST /alert` on `alert-relay` answers 202 only to a caller presenting the configured bearer
token, and 401 to anything else, writing no card.

**Architecture:** The relay reads `RELAY_TOKEN` from the Secret it already mounts the board token
from, compares the `Authorization` header in constant time before reading the body, and refuses the
rest. Grafana's `vikunja-alerts` webhook integration carries the same token in its authorization
field, which Grafana stores as a secure value.

**Tech Stack:** Python 3.15 standard library (`hmac`, `http.server`), Helm, Grafana 13 app-platform
Receiver API.

**Spec:** `docs/superpowers/specs/2026-12-10-alert-relay-post-auth-design.md`

## Global Constraints

- The header is `Authorization: Bearer <token>`; the comparison is `hmac.compare_digest` on bytes.
- The credential is checked **before** the body is read, and an unset token refuses everything.
- `/healthz` stays unauthenticated — the liveness and readiness probes depend on it.
- The Secret key is `RELAY_TOKEN` on `alert-relay`; the chart's `secretKeyRef` is not `optional`.
- No new object in git holds the value. The vault note is `homelab-k8s-monitoring-alert-relay`.
- Commit emoji prefix: `🐛` fix, `📝` docs.

## Review Focus

- No input reaches `json.loads`, `find_card` or `open_card` before the credential check.
- A wrong scheme, an empty value and a non-ASCII value cannot raise out of the comparison.
- Grafana's stored receiver keeps its URL and gains the authorization fields, marked secure, without
  the write dropping either.
- A rebuild from the runbook cannot sync the chart before the Secret key exists.
- Nothing in the docs still shows a working `POST /alert` without the header.

---

### Task 1: The relay refuses an unauthenticated delivery

**Files:**
- Modify: `cluster/helm/monitoring/alert-relay/files/relay.py`
- Test: `hack/tests/test_alert_relay.py`

**Interfaces:**
- Produces: `relay.authorized(header: str | None, token: str) -> bool`; `Handler.token: str`.
- Consumes: `RELAY_TOKEN` from the environment in `main()`.

- [x] **Step 1: Write the failing tests.** `CredentialTests` for `authorized()` — the right bearer
  is accepted; no header, `Basic <token>`, `Bearer wrong`, `Bearer ` and `Bearer café` are refused;
  an empty configured token refuses the right bearer. `EndpointTests` over a `ThreadingHTTPServer` on
  port 0 with a stub board — no header → 401 and no card; wrong token → 401 and no card; the right
  token → 202 and exactly one `open_card`; `GET /healthz` → 200 without a credential.
- [x] **Step 2: Run them.** `python3 -m pytest -q hack/tests/test_alert_relay.py` — expect fail.
- [x] **Step 3: Implement.** Add `import hmac`; `authorized()`; `Handler.token`; the check at the top
  of `do_POST`'s `/alert` branch; set `Handler.token` in `main()` from `os.environ["RELAY_TOKEN"]`;
  add the rule to the module docstring.
- [x] **Step 4: Run them.** Expect pass; the previous 35 still pass.
- [x] **Step 5: Commit.**

### Task 2: The chart supplies the token and documents it

**Files:**
- Modify: `cluster/helm/monitoring/alert-relay/values.yaml`
- Modify: `cluster/helm/monitoring/alert-relay/templates/deployment.yaml`
- Modify: `cluster/helm/monitoring/alert-relay/README.md`
- Test: `hack/check-charts.sh` (render + lint)

**Interfaces:**
- Produces: env `RELAY_TOKEN` on the relay container, from `auth.secretName` / `auth.secretKey`.

- [x] **Step 1: Add the `auth` block** to `values.yaml`: `secretName: alert-relay`,
  `secretKey: RELAY_TOKEN`, with the reason the two credentials share a Secret but not a key.
- [x] **Step 2: Add the env var** to the Deployment as a non-optional `secretKeyRef`.
- [x] **Step 3: Note the requirement in the README** bullet list: the Secret carries two keys.
- [x] **Step 4: Render and lint.** `helm template` and `helm lint` on the chart; then
  `hack/check-charts.sh` for the bulk run.
- [x] **Step 5: Commit.**

### Task 3: The vault holds the credential, and the pages say where

**Files:**
- Live: the Bitwarden note `homelab-k8s-monitoring-alert-relay` gains `RELAY_TOKEN`
- Modify: `docs/runbooks/alert-relay.md`
- Modify: `docs/reference/alerts.md`
- Modify: `docs/secrets.md`

- [x] **Step 1: Generate and file the token.** `openssl rand -hex 32`, written into the vault note as
  `RELAY_TOKEN`. Never printed into a file or the commit.
- [x] **Step 2: Runbook.** Step 2 states both keys and the `openssl rand -hex 32` origin; Step 4
  lists *Authentication Header Scheme `Bearer`* and *Credentials* plus the API-shaped receiver write
  (settings `authorization_scheme`/`authorization_credentials`, `secureFields`); Step 5's test and
  direct-POST curls carry the header and say where the value is read from; the failure-modes table
  gains "Grafana reports 401" and "relay logs `refused:`"; the rollout order (Secret → Grafana →
  sync) is written down.
- [x] **Step 3: Alerts reference.** The `vikunja-alerts` paragraph says the contact point presents a
  bearer token held as a secure field, and that the relay refuses a delivery without it.
- [x] **Step 4: Secrets inventory.** Add the `alert-relay` row that has been missing: `TOKEN` and
  `RELAY_TOKEN`, both hand-made, vault note `homelab-k8s-monitoring-alert-relay`.
- [x] **Step 5: Run the documentation checks.** `hack/check-docs.sh --base origin/develop`.
- [x] **Step 6: Commit.**

### Task 4: Grafana presents the credential

**Files:**
- Live: the Receiver resource `vikunja-alerts` (`5r3rf4ehww54ynn9f2iidip63`)

- [x] **Step 1: Read the receiver** and keep its URL in the body being written.
- [x] **Step 2: Write it back** with `settings.authorization_scheme: Bearer`,
  `settings.authorization_credentials: <token>` and
  `secureFields: {"authorization_credentials": true}`.
- [x] **Step 3: Read it back.** The URL is unchanged and the credential is reported as a secure
  field, never as a value.
- [x] **Step 4: Prove delivery still works** against the current relay: the receiver test answers
  success and the relay logs one `opened` line. Delete the test card.

### Task 5: Hand over, then prove it after the sync

**Files:** none

- [ ] **Step 1: Ask the operator for the one step the session cannot do** — patch the Secret with the
  vault's `RELAY_TOKEN` — with the exact `kubectl patch` command, and say plainly that the chart must
  not be synced before it.
- [x] **Step 2: Open the pull request** against `develop` with the rollout order in the body.
- [ ] **Step 3: Hand over on the card** with the four facts, the `Security:` line from the security
  pass, and `Observability: none` for the reason the change adds no series.
- [ ] **Step 4: After the merge and the sync,** repeat the receiver test (success, one card), then
  send a test with no authorization field and expect the relay to answer 401 — that is the live proof
  that enforcement is on. Delete the card the success test created.
- [ ] **Step 5: Record the live result** on the card, and move nothing else.
