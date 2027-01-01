# Trial — prometheus-label-strategy, 2026-12-19

> **In one line.** The 2026-12-19 trial of `grafana/skills` `prometheus-label-strategy` on the live
> `Homelab · Traefik` dashboard and its Prometheus series, rejected: it tied the local skill on
> correctness and cost more context and effort.
>
> **Use it when** someone proposes `grafana/skills` `prometheus-label-strategy`, or you want the
> measurement behind its rejection · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** the live Grafana and Prometheus reads of 2026-12-19,
> `docs/observability-conventions.md`, `cluster/helm/monitoring/prometheus/values.yaml`,
> `docs/reference/dashboards.md`, `docs/reference/metrics.md`, and `grafana/skills` at `8fb72a5`

Card 1781 asked for one real homelab task run with the upstream skill and once with
`observability-and-alerting` plus [the observability conventions](../observability-conventions.md).
The 2026-11-17 audit rule adopts a tool only when it beats the baseline on correctness, context
cost and human effort, all three. The upstream skill did not.

## Method

Measured on 2026-12-19 from `origin/develop` in the `homelab` worktree. The upstream file is
`grafana/skills` `skills/grafana-cloud/prometheus-label-strategy/SKILL.md` — 407 lines, 25,721 B,
Apache-2.0, repository pushed 2026-12-16, commit `8fb72a5`. The baseline file is
`observability-and-alerting` at 273 lines, 17,230 B. Both routes also read the same 498-line,
35,257 B conventions page and the same live objects.

The real task was an audit of the label strategy behind one live dashboard, **Homelab · Traefik**
(uid `homelab-traefik`): 14 panels and 19 query targets across five rows, fetched through the
Grafana API. Its Prometheus panels read `traefik_router_requests_total`,
`traefik_router_request_duration_seconds_bucket`, `traefik_entrypoint_requests_total`,
`traefik_open_connections`, `traefik_entrypoint_requests_bytes_total`,
`traefik_entrypoint_responses_bytes_total`, `traefik_tls_certs_not_after`,
`traefik_config_last_reload_success`, `traefik_config_reloads_total` and `up`; its two log panels
parse `DownstreamStatus`, `Duration` and `RouterName` from JSON lines in Loki. Both routes queried
the same Prometheus labels and cardinalities with the two calls in
[the conventions](../observability-conventions.md#how-to-query-the-stack).

Token counts are estimated from payload bytes divided by four. Both routes ran in one session, so
per-route model metering was not available; the estimate covers the skill and conventions text,
and the dashboard payload (17,270 B) and query outputs are identical in both routes. The effort
axis records setup and review work, because operator input was zero on both routes.

## What the live data showed

On 2026-12-19 Prometheus held **2,220 `traefik_*` series**; `traefik_router_requests_total` had 119
series and `traefik_router_request_duration_seconds_bucket` had 952 series. The request metric's
label values were 31 routers, 20 status codes, 6 HTTP methods, 2 protocols, and 2 entry points on
`traefik_entrypoint_requests_total` (`web` 40 series, `websecure` 8). Every label was bounded by a
route, enum or fixed topology value. No label was raw URL, user, error text or another unbounded
value.

The repository has no `labeldrop` or `labelkeep` rule. The `metric_relabel_configs` entries in
`cluster/helm/monitoring/prometheus/values.yaml` drop whole metric families and histogram buckets
with `action: drop` on `__name__`; the Traefik router buckets are kept because this dashboard's p95
and p99 panels read them. That matches the safe-use list in the upstream skill's One Rule and the
measured drop table in [the metrics reference](../reference/metrics.md#what-prometheus-throws-away-before-storing).

## What each route found

Both routes reached the same verdict on the live label schema:

- The labels the dashboard uses are bounded; the largest is `router` (31 active values, one per
  configured route) and `service` has the same cardinality.
- `code` has 20 values, `method` 6, `protocol` 2 and `entrypoint` 2 — low cardinality.
- The 952 router histogram buckets are the expected per-router histogram multiplier, not a label
  defect; the dashboard already aggregates `sum by (le, router)` before `histogram_quantile`, and
  names only the ten busiest routers with `topk(10, ...)`.
- The Loki panels filter parsed JSON fields, not stream labels, so they add no Loki label
  cardinality.
- Dropping whole `traefik_*` families or buckets at the scrape is safe only when no panel or rule
  reads them, which is why the kept router buckets are documented in the conventions.

The upstream skill added its explicit **One Rule** (never drop a label that makes a series unique
at the scrape) and its histogram-multiplier and info-metric guidance. Neither was actionable here:
the repository does not drop distinguishing labels, the histogram buckets have a reader, and
`app_kubernetes_io_instance` already supplies the stable application identity the dashboards use.
Its cost-reduction route points to Grafana Cloud's Adaptive Metrics and three sibling skills
(`adaptive-metrics`, `dpm-finder`, `prometheus-cardinality-troubleshooter`) that this self-hosted
stack does not install, and its report template asks for DPM and bill impact the stack does not
measure.

The baseline skill covered the same label cardinality check, added dashboard, alert and Loki
guidance, and pointed to the exact homelab drop rules, thresholds, query recipes and paths in the
conventions. It found nothing less than the upstream route.

## Comparison

| Measure | Upstream `prometheus-label-strategy` | Baseline `observability-and-alerting` |
|---|---|---|
| Correctness | Tie. Same bounded-label inventory, same histogram conclusion, same safe-drop verdict; no defect found by one route that the other missed. Its One Rule is a useful check but no homelab config violates it. | Tie. Matches the upstream findings, and its stack-specific links cover the dashboard, Loki panels and alert thresholds the task touches. |
| Context cost | Skill plus conventions: 60,978 B, about 15.2k tokens estimated. The skill alone is 25,721 B, about 6.4k tokens. | Skill plus conventions: 52,487 B, about 13.1k tokens estimated. The skill alone is 17,230 B, about 4.3k tokens — 49 % smaller, and the whole route is 16 % smaller. |
| Human effort | Zero operator turns, but one extra retrieval step (the file lives under `skills/grafana-cloud/`, not the repository root), and review has to discard Grafana Cloud-only routes and map the advice onto self-hosted Prometheus and the installed skill set. | Zero operator turns and no setup: the skill is already wired into `.opencode/opencode.json` and names the conventions page directly. |

## Why this is a rejection

The 2026-11-17 rule admits a tool only when it beats the baseline on all three axes. The upstream
skill tied correctness and lost context cost and effort on the task it was meant for. It is
rejected: no pin was added to `opencode/external-skills.json`, no change was made to the agent
stack's `observability-and-alerting` skill, and the existing conventions and drop rules stay as
they are. Its One Rule is a useful sentence to remember if a scrape-time label drop is ever
proposed, but the local skill's cardinality check and the conventions' measured drop list already
cover this homelab.

The file was fetched once from the upstream repository's `main` branch because skills.sh shows only
the description; a retrial is not worth running unless the upstream skill drops its Grafana Cloud
billing focus or ships homelab-side label-drop checks.
