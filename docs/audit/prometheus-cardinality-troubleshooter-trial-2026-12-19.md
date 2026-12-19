# Trial — prometheus-cardinality-troubleshooter, 2026-12-19

> **In one line.** The 2026-12-19 trial of `grafana/skills` `prometheus-cardinality-troubleshooter`
> on a real Prometheus head-series triage, against `observability-and-alerting`: it beat the local
> skill on correctness, context cost and human effort, so adoption is chosen and parked for the
> `config` project to pin it and trim the local skill.
>
> **Use it when** someone proposes `grafana/skills` `prometheus-cardinality-troubleshooter`, or you
> want the measurement behind the adoption decision · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** the live Prometheus and Grafana reads of 2026-12-19,
> `docs/observability-conventions.md`, `docs/reference/metrics.md`, `docs/reference/dashboards.md`,
> `docs/reference/alerts.md`, and `grafana/skills` at `8fb72a5`

Card #1782 asked for one real homelab task run with the upstream skill and again with
`observability-and-alerting` plus [the observability conventions](../observability-conventions.md).
The 2026-11-17 audit rule (`agentic-setup-audit-2026-11-17.md` §8 in the `config` repo) admits a
tool only when it beats the baseline on correctness (tests and review), context cost (tokens and
turns) and human effort (turns and minutes), all three. The upstream skill beat the baseline on all
three.

## Method

Measured on 2026-12-19 from `origin/develop` in the `homelab` worktree. The upstream file is
`grafana/skills` `skills/grafana-cloud/prometheus-cardinality-troubleshooter/SKILL.md` — 419 lines,
18,487 B, Apache-2.0 (LICENSE 11,342 B), repository commit
`8fb72a527961f05e708f53d2a0500709e12d7970`. The baseline file is `observability-and-alerting` at 273
lines, 17,230 B. Both arms read the same 498-line, 35,257 B conventions page.

The real task was the next drop-rule pass the conventions call for: "which of those families no panel
and no rule reads". On 2026-12-10 Prometheus held 98,111 head series, 1,289 samples/s over 87
targets and 6.50 GB of TSDB blocks against the 25 GiB claim and 90-day retention, projecting short of
the window. Each arm was a fresh `general` session on the same model with the same brief: report the
headline head-series and churn numbers, the top metric families by series count, which of them a
live Grafana dashboard or alert rule reads, the label cardinality of the largest family, and a safe
drop-rule candidate list. Both used only read-only Prometheus and Grafana APIs; operator turns were
zero. The upstream arm finished in one dispatch; the baseline arm returned a progress report and was
continued once to finish its own listed steps.

Token counts are the sessions' own metering, read from the OpenCode database: input and output
tokens, reported cost, assistant turns and tool calls; wall minutes are the session timestamps. The
session store reports recorded cost, not a plan bucket percentage; the token counts above are the
measured context cost. Static sizes are bytes; the 4-bytes-per-token figure is an estimate for the
skill and conventions payload only.

## What the live data showed

On 2026-12-19 Prometheus held about 102,000–106,000 head series on its 2-hour head-GC sawtooth, with
1,320 samples/s and 94 targets. `head_series_created_total` and `head_series_removed_total` were
about 821k and 715k; their difference equalled the head, so the whole population turns over roughly
twice a day. `deriv(prometheus_tsdb_head_series[7d])*86400` read about +1,000/day. TSDB blocks were
8.71 GB and growing about 240 MB/day; the 20 GiB `retention.size` hard cap is reached in roughly 53
days, so the 90-day target is already capped by size. The top TSDB families were
`apiserver_request_duration_seconds` 2,706, `apiserver_request_sli_duration_seconds` 1,924,
`etcd_request_duration_seconds` 1,718, `kube_pod_status_phase` 1,790 head / 670 live, and
`traefik_router_request_duration_seconds` 1,670 head / 390 live.

All 14 dashboards and all 94 alert rules were fetched; no expression uses a `__name__=~` metric regex.
The unread list common to both arms includes `apiserver_request_sli_duration_seconds`,
`apiserver_response_sizes`, `etcd_requests`, `lasso_controller_reconcile_time_seconds`,
`kubernetes_feature_enabled`, `apiserver_request_body_size_bytes` and the `apiserver_watch_*` and
`workqueue_*` duration families. The largest family, `apiserver_request_duration_seconds`, has 11
live labels, all bounded (`resource` 108, `group` 31, `subresource` 16, `verb` 9, `version` 4,
`scope` 3, `instance` 3 and constants); an unbounded `/api/v1/labels` call returns 193 names because
it spans all 90 days, while the same call bounded to 7 or 30 days shows the 11 live labels and 40
days returns 193 again (the pre-2026-11-18 `kubernetes-nodes` residue). Dropping a distinguishing
label is never safe; whole-family `action: drop` on `__name__` is the existing scrape pattern. Both
arms independently found the 21 unread `container_*` families at 344 series each (7,224); upstream
flagged that `container_oom_events_total`, though read by nothing, is incident evidence in the
conventions, while the baseline proposed dropping it unflagged.

## What each route produced

- **Upstream:** distinguished head index from queryable live series and explained the sawtooth
  residual; computed the +1,003/day 7-day growth through `deriv` and the ~53-day retention cap;
  attributed the week's growth to `kubernetes-api-servers` (+12,127) and a third apiserver endpoint;
  swept all 14 dashboards and 94 rules for a 184 read / 2,987 unread family map; checked
  `kube_pod_status_phase` labels (pod 341, uid 343, namespace 25, phase 5, bounded churn) and the
  largest histogram labels; and produced tiered whole-family drop candidates with exact-name caveats
  (`kube_job_status_*` and `kube_deployment_status_replicas_*` stay; `workqueue_depth` stays).
  Defects: one borderline-major — Tier 3 proposes dropping every unread `grafana_*`, `loki_*` and
  `prometheus_*` family without flagging TSDB/WAL failure diagnostics (mitigated by its own
  "no reader is a fact, safe to delete is a judgment" caveat); minor — Tier-1 header says ~7,672
  against items summing 8,606, §3 says 24 unread container families where 21 are unread, §4
  mislabels `kube_pod_status_phase` as the largest family while also covering the largest histogram,
  and it wrote and deleted two `/tmp` scratch files despite the brief's no-write rule.
- **Baseline:** checked the requested largest family's labels exactly and uncovered the unbounded
  `/labels` / `/series` 90-day residue trap; corrected two prefix-match false positives in the
  reader sweep and verified all 19 read families ≥ 100 series; gave the pod/container and Traefik
  router churn identities and the 21 × 344 = 7,224 unread container count. Defects: a major safety
  failure — it put `container_oom_events_total` in the routine drop list with no caveat, erasing the
  evidence the conventions cite in incident notes, and floated dropping `uid` to cut pod churn
  without a hazard note, contradicting its own no-labeldrop verdict; minor — its growth discussion
  never ran the requested `deriv[7d]` (its +4,310/day endpoint diff includes a restart and it falls
  back to a 24-hour proxy), its counter identity mixes three read moments, and it omits the 20 GiB
  retention cap projection.

## Comparison

| Measure | Upstream `prometheus-cardinality-troubleshooter` | Baseline `observability-and-alerting` |
|---|---|---|
| Correctness | Pass. Reviewer rated it more correct: safe, exact-name drop list that protects `container_oom_events_total` and `scrape_*`, reproduces the live growth and counter identity, sweeps every family and answers the retention pressure. One borderline-major blanket self-metric-tail caveat and four minor defects. | Fail on the safety criterion. The label section is the strongest single piece in either answer and its container counts match the live data exactly, but the drop list deletes `container_oom_events_total` unflagged and floats `uid` as a relabelling candidate; its 7-day growth method and retention coverage are weaker. |
| Context cost | Lower end to end: 89,869 input / 19,881 output / 31,443 reasoning tokens, 2,172,288 cache read = 2,313,481 total; 30 tool calls; $0.165174. Skill + conventions 53,744 B (about 13.4k tokens estimated; skill alone 18,487 B). | Higher: 100,439 input / 22,741 output / 42,295 reasoning, 3,470,336 cache read = 3,635,811 total; 40 tool calls; $0.209942. Skill + conventions 52,487 B (about 13.1k tokens estimated; skill alone 17,230 B). Its static skill text is smaller, but the routed session cost more tokens and turns. |
| Human effort | Lower: one dispatch, zero corrections, 29 assistant turns, 22.0 min. | Higher: one dispatch plus one continuation to finish (two user turns), 40 assistant turns, 29.3 min. |

## Why adoption is parked here

The 2026-11-17 rule admits a tool only when it beats the baseline on all three axes, and this skill
did. Adoption is therefore chosen: the upstream skill carries the operational cardinality triage —
TSDB status endpoint, churn diagnosis, the One Rule against dropping distinguishing labels,
emergency whole-metric drops — while `observability-and-alerting` keeps the dashboard design, query
correctness, alerting and homelab-convention guidance upstream does not carry.

The pin and trim belong to the `config` project: `opencode/external-skills.json` or the agent stack
for the skill, and `vendor/agent-stack/skills/observability-and-alerting/SKILL.md` for the trim. A
session confined to the `homelab` worktree cannot write another project's checkout, so card #1782 is
parked in `Doing` at 0.5 for a `config` session to make those edits; this record, its README row and
the `mkdocs.yml` entry are the `homelab`-side part. The trim should keep the homelab conventions,
thresholds and paths upstream lacks and narrow the upstream blanket self-monitoring tail drop with
the diagnostics keep-list the reviewer flagged (`prometheus_tsdb_*` failure counters and the
`container_oom_events_total` / `scrape_*` evidence families).
