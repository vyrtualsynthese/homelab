# Trial — promql, 2026-12-19

> **In one line.** The 2026-12-19 trial of `grafana/skills` `promql` on the real
> `LiteLLMGatewayErrorRate` alert rule from card #1687, rejected: it tied the local skill on
> correctness and effort, and did not beat it on context cost end to end.
>
> **Use it when** someone proposes `grafana/skills` `promql`, or you want the measurement behind its
> rejection · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** the live Prometheus reads of 2026-12-19, card #1687, `docs/observability-conventions.md`,
> `docs/reference/metrics.md`, and `grafana/skills` at `8fb72a5`

Card 1777 asked for one real homelab task run with the upstream skill and again with
`observability-and-alerting` plus [the observability conventions](../observability-conventions.md).
The 2026-11-17 audit rule admits a tool only when it beats the baseline on correctness (tests and
review), context cost (tokens and bucket percentage) and human effort (turns and minutes), all three.
The upstream skill did not.

## Method

Measured on 2026-12-19 from `origin/develop` in the `homelab` worktree. The upstream files are
`grafana/skills` `skills/grafana-core/promql/SKILL.md` (103 lines, 4,545 B) and its
`references/patterns.md` (174 lines, 4,453 B): 277 lines, 8,998 B, Apache-2.0, repository commit
`8fb72a527961f05e708f53d2a0500709e12d7970`. The baseline file is `observability-and-alerting` at
273 lines, 17,230 B. Both routes read the same 498-line, 35,257 B conventions page.

The real task was the `LiteLLMGatewayErrorRate` rule from card #1687, "Add a LiteLLM dashboard and
alert rules": write its PromQL expression (failed share above 10 % over 20 minutes, with at least 2
failed requests and 10 total requests, on a 5-minute scrape) and validate it against Prometheus.
Each route ran in its own fresh session on the same model with the same brief and the same live
Prometheus query recipe; only the skill file and its linked reference differed. The tool transcripts
were checked: both read only their own arm directory and the brief, and called only the read-only
Prometheus API. Operator turns were zero on both routes.

Token counts are the sessions' own metering, read from the OpenCode database: input and output tokens,
reported cost, assistant messages (turns) and tool calls. Static sizes are measured in bytes; the
4-bytes-per-token figure is an estimate for the skill and conventions payload only.

## What the live data showed

On 2026-12-19 Prometheus held 10 live `litellm_proxy_total_requests_metric_total` series and 6 live
`litellm_proxy_failed_requests_metric_total` series. The failed counter carries `exception_class` and
`exception_status` while the total counter does not, so the two label sets do not match series for
series: an unaggregated `and` across them returns nothing. Both routes therefore collapsed both sides
with a bare `sum()` and left the per-model and per-key dimensions out of the gateway-wide rule. The
family names and scraping semantics are in [the metrics reference](../reference/metrics.md#exporter-quirks).

The 20-minute window spans four samples on the 5-minute `kubernetes-pods-slow` scrape, the skill's
minimum 4× the scrape interval. At measurement the 20-minute failed share was 0.0186 (1.9 %):
`increase(failed[20m])` was 6.67 against `increase(total[20m])` 358.67, so the failure floor passed,
the request floor passed, and only the 10 % share threshold kept the rule silent. The live rule
expression from Grafana, both arm expressions and the live ratio all answered `success` and an empty
vector; relaxing only the threshold to 1 % returned the 1.9 % ratio, proving the `and` chain joins on
the empty label set. A zero-total window gives `NaN`, and `NaN > 0.1` is false, so an idle gateway
does not fire.

## What each route produced

Both routes produced semantically equivalent expressions:

- Upstream: `sum(increase(failed[20m])) / sum(increase(total[20m])) > 0.1 and sum(increase(failed[20m]))
  >= 2 and sum(increase(total[20m])) >= 10`.
- Baseline: the same expression with the ratio parenthesised, plus advice for the rule's shape that
  the upstream skill does not carry: the Grafana threshold is "greater than 0" because the condition
  lives in PromQL, a `keep_firing_for: 5m` recovery hold (advice, not the live rule as recorded in
  `docs/reference/alerts.md`), and the reason `noDataState: OK` is right for a filter-in-PromQL rule.

The upstream route spent extra calls proving the label-set mismatch, the count-guard behaviour, the
threshold-relaxed chain and the idle-window `NaN`. The baseline route reached the same expression and
also checked the label sets, the four-sample window and the threshold-relaxed chain. Many upstream
PromQL patterns — aggregate after `rate`, `histogram_quantile` keeping `le` and the 4× scrape window —
are already in the baseline skill's "Query it correctly" section; its divide-by-zero guard and
recording-rule naming were not, but added nothing here because the `total >= 10` floor and the false
`NaN` comparison already prevent a false fire and no recording rule is needed. Its Grafana Cloud,
Mimir and Alloy routes do not apply to this self-hosted Prometheus.

## Comparison

| Measure | Upstream `promql` | Baseline `observability-and-alerting` |
|---|---|---|
| Correctness | Tie. Valid PromQL, failed/total over 20 m, both count floors and the 10 % threshold enforced; validated live and by the grounded checks above. Extra upstream checks found no defect the baseline missed. | Tie. Same expression and same live result, with the alert-shape guidance (threshold, recovery hold, `noDataState`) on top. |
| Context cost | Skill alone 8,998 B (about 2.2k tokens), skill plus conventions 44,255 B (about 11.1k tokens) — smaller text. But the routed session was larger: 10 assistant turns, 16 tool calls, 38,232 input + 4,706 output tokens, $0.0429. | Skill alone 17,230 B (about 4.3k tokens), skill plus conventions 52,487 B (about 13.1k tokens). The routed session was smaller: 8 assistant turns, 12 tool calls, 33,144 input + 3,350 output tokens, $0.0392. |
| Human effort | Zero operator turns, but the skill had to be fetched from the upstream repository and its extra validation calls added turns to review. | Zero operator turns and no setup: the skill is already wired into `.opencode/opencode.json` and names the conventions page directly. |

## Why this is a rejection

The 2026-11-17 rule admits a tool only when it beats the baseline on all three axes. The upstream
skill tied correctness and did not beat the baseline on human effort; its smaller skill text was
outweighed end to end by more turns, more tool calls and a higher token and dollar cost. It is
rejected: no pin was added to the `config` repository's `opencode/external-skills.json`, no change was
made to the agent stack's `observability-and-alerting` skill, and the conventions stay as they are.

A retrial is not worth running unless the upstream skill adds homelab-specific conventions, thresholds
or paths, or a later version produces the same correct rule in fewer turns than the baseline.
