# Authenticate the alert relay's POST /alert — design

> **Kind:** design · **Card** #577 · **Status:** approved by the operator on 2026-12-10 (approach 1)

## Why

`POST /alert` on `alert-relay` accepts every caller. `do_POST` reads the body, hands it to `handle()`,
and `open_card()` writes a card as `bot-alertmanager` — a card whose title and body read as
machine-generated, and whose body carries a link. A forged delivery is therefore a phishing message
that looks like the cluster wrote it.

Reachability, measured 2026-12-10: the Service is `ClusterIP` and no IngressRoute names it, so no
LAN device reaches it directly; but the `monitoring` namespace has no ingress NetworkPolicy at all,
so any pod in any namespace can post to `alert-relay.monitoring.svc:8080`. There is no credential
today: the live receiver `vikunja-alerts` carries `settings.url` only, and the `alert-relay` Secret
holds only Vikunja's `TOKEN`.

## What

The relay requires `Authorization: Bearer <token>` on `POST /alert` and refuses everything else with
`401` before the body is read. Grafana presents the token from its webhook integration's
authorization fields, which are secure fields. `/healthz` stays open for the probes.

## Goals

- A delivery without the matching bearer token reaches no board call and creates no card.
- Grafana's own deliveries keep working: the stored contact point carries the credential, and its
  receiver test still opens a card.
- A missing or empty credential fails loudly: the pod does not start without the Secret key, and a
  relay started with an empty token refuses every delivery (fail closed).
- The refusal is visible in the relay's log, one line, naming the peer address and never the header.

## Non-goals

- An ingress NetworkPolicy for `monitoring`. It is a second layer and its own decision: the whole
  namespace has no floor, and a policy for one Service would suggest the rest are covered.
- Replay protection or body integrity (Grafana's HMAC signing). See the approaches.
- Authenticating `/healthz`.

## Constraints

- The Secret is created by hand and the agent's kubeconfig is read-only (`view`, which excludes
  Secrets): adding the key is the operator's step. The chart must therefore require the key, and the
  runbook must order the rollout Secret → Grafana → sync, so a sync can never outrun the credential.
- Grafana 13.3.1's contact points are the app-platform Receiver resource
  (`/apis/notifications.alerting.grafana.app/v1beta1/.../receivers`); the v1 receivers config API is
  gone (410). Secure settings are written in `settings` and marked in `secureFields`.
- Alerts live in Grafana's database, never in git: `docs/reference/alerts.md` is the record, and the
  contact point is written through the API, not a file.

## Approaches

1. **Bearer header, checked by the relay (chosen).** Grafana's webhook integration has
   *Authentication Header Scheme* and *Credentials* (default scheme `Bearer`), stored as secure
   fields and masked on read. The relay compares with `hmac.compare_digest`. One new Secret key,
   flat settings, no new component, and it is the control the finding asks for.
2. **HMAC signature.** Grafana signs the body with a shared secret since 12.0
   (`X-Grafana-Alerting-Signature`, optional timestamp; `hmacConfig` in provisioning YAML). Stronger
   — integrity and a replay window — but its settings are a nested object whose shape under the
   app-platform Receiver resource is undocumented here, and a loopback POST between two pods gains
   little from body integrity. Rejected as more risk than the threat needs.
3. **Ingress NetworkPolicy only.** Restricts who may connect; authenticates nobody, and leaves the
   endpoint open to every pod that can reach Grafana's or the namespace's other callers. Not a
   substitute; split out as its own card.
4. **mTLS / a service mesh.** Grafana's webhook cannot present a client certificate, and a mesh is a
   stack-wide change for one endpoint. Rejected.

## Decisions

- **Credential location:** a new key `RELAY_TOKEN` on the existing Secret `alert-relay`, generated
  with `openssl rand -hex 32`, stored in the vault note `homelab-k8s-monitoring-alert-relay`
  (`Homelab` folder) as the field `RELAY_TOKEN`, and written into the Grafana receiver's
  `authorization_credentials`. `docs/secrets.md` gains the row this Secret has been missing.
- **Header shape:** `Authorization: Bearer <token>`, case-insensitive scheme, compared as bytes with
  `hmac.compare_digest` so a mismatch leaks neither length nor position. Anything else — no header,
  another scheme, an empty value, a non-ASCII value — is refused the same way.
- **Order of checks:** the credential is checked before the body is read, so an unauthenticated
  caller never reaches the JSON parser, the board lookup or a card.
- **Refusal:** `401`, `WWW-Authenticate: Bearer`, empty body, and one stderr line
  `refused: no valid bearer token from <peer>`. The header is never echoed.
- **Startup:** `RELAY_TOKEN` is required from the Secret as a normal `secretKeyRef` (not optional):
  a missing key is `CreateContainerConfigError`, the chart's intended loud failure. An empty value
  is refused by the comparison, so a blank secret closes the endpoint rather than opening it.
- **Rollout order:** (1) generate the token and file it in the vault; (2) add it to the cluster
  Secret; (3) write it into Grafana's receiver; (4) merge and sync the chart last. Steps 2 and 3 are
  inert while the old relay runs, so alerting never sees a delivery it cannot make.

## What is left to the builder

Task breakdown, test names and the exact Grafana receiver write are in the plan.
