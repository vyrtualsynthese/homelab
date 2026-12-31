# json-exporter

Wrapper chart around `prometheus-json-exporter` that turns the three LLM provider
API responses into Prometheus metrics:

| Module | Endpoint | Metrics |
|---|---|---|
| `opencode_go` | `https://opencode.ai/zen/go/v1/usage` | `opencode_go_{rolling,weekly,monthly}_percent` |
| `commandcode` | `https://api.commandcode.ai/alpha/billing/credits` | `commandcode_{five_hour,weekly}_{used,cap}`, `commandcode_{monthly,purchased,free}_credits` |
| `deepseek` | `https://api.deepseek.com/user/balance` | `deepseek_balance_{total,granted,topped_up}{currency=...}`, `deepseek_available` |
| `github_actions` | `https://api.github.com/users/vyrtualsynthese/settings/billing/actions` | `github_actions_included_minutes`, `github_actions_total_minutes_used`, `github_actions_paid_minutes_used` |

The exporter is probed at `http://json-exporter.monitoring.svc:7979/probe?module=<name>&target=<url>`
by the static Prometheus scrape jobs in `cluster/helm/monitoring/prometheus/values.yaml`.
OpenCode Go and CommandCode are scraped every 15 minutes (rolling windows),
DeepSeek and GitHub Actions every hour. The monitoring namespace's default-deny network policy
allows Prometheus to reach port 7979 and this pod to reach the public internet
on 443 in `cluster/helm/platform/network-policy/values/monitoring.yaml`.

## Secret

The module config has no environment expansion, so each module reads its bearer
token from a file through `http_client_config.authorization.credentials_file`.
The chart mounts the hand-made Secret `json-exporter-keys` in the `monitoring`
namespace at `/srv/secrets/`:

| Key | File |
|---|---|
| `OPENCODE_GO_KEY` | `/srv/secrets/opencode-go` |
| `COMMANDCODE_KEY` | `/srv/secrets/commandcode` |
| `DEEPSEEK_KEY` | `/srv/secrets/deepseek` |

Copy the three values from the `litellm` Secret; Secrets do not cross namespaces.
A missing Secret is `CreateContainerConfigError`; a missing or wrong key makes the
probe answer 503, so Prometheus shows `up == 0` on that job while the exporter log
carries the provider's 401/403. Rotating a key means patching the Secret; the
kubelet updates the projected files asynchronously and each probe reads them
afresh, so restart the pod only to make the new token take effect at once.

The GitHub Actions module reads a separate optional Secret, `github-billing` in
`monitoring`, key `GITHUB_BILLING_TOKEN`, mounted as `/srv/github/token`. The token
must be able to read account billing (a classic personal access token with the
`user` scope; a fine-grained token's Plan permission works only for the newer
usage endpoint, not this one). While the Secret is absent the volume is empty and
only the `github-actions-quota` job answers 503 (`up == 0`); the three provider
modules keep working.

The module config, the file-based bearer auth and every metric path were exercised
locally with the v0.7.0 binary against a mock server; live provider responses are
verified after the Secret exists and this chart syncs.

## Probes

The exporter serves only `/`, `/probe` and `/metrics` — no dedicated health
endpoint. Liveness hits `/metrics` and readiness hits `/`, so a provider outage
is reported through `up` and stale-series alerts rather than by restarting a
healthy pod. Liveness and readiness use different handlers (`/metrics` and `/`),
so the contract's readiness rule needs no exemption.
