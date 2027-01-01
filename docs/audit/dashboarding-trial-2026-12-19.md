# Trial — dashboarding, 2026-12-19

> **In one line.** The 2026-12-19 trial of `grafana/skills` `dashboarding` on a real `Homelab · Network`
> row, against `observability-and-alerting`: it beat the local skill on correctness, context cost and
> human effort, so adoption is chosen and parked here for the `config` project to pin it and trim the
> local skill.
>
> **Use it when** someone proposes `grafana/skills` `dashboarding`, or you want the measurement behind
> the adoption decision · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** the live Grafana and Prometheus reads of 2026-12-19, card #1778,
> `docs/observability-conventions.md`, `docs/reference/alerts.md`,
> `docs/reference/dashboards.md`, and `grafana/skills` at `8fb72a5`

Card 1778 asked for one real homelab task run with the upstream skill and again with
`observability-and-alerting` plus [the observability conventions](../observability-conventions.md).
The 2026-11-17 audit rule admits a tool only when it beats the baseline on correctness (tests and
review), context cost (tokens and bucket percentage) and human effort (turns and minutes), all three.
The upstream skill beat the baseline on all three.

## Method

Measured on 2026-12-19 from `origin/develop` in the `homelab` worktree. The upstream files are
`grafana/skills` `skills/grafana-core/dashboarding/SKILL.md` (132 lines, 5,568 B) and
`references/json-schema.md` (157 lines, 4,652 B): 289 lines, 10,220 B, Apache-2.0, repository commit
`8fb72a527961f05e708f53d2a0500709e12d7970`. The baseline file is `observability-and-alerting` at
273 lines, 17,230 B. Both routes read the same 498-line, 35,257 B conventions page.

The real task was a documented gap in `docs/reference/alerts.md#known-gaps`: `pihole_status` goes to
`0` when blocking is disabled on an edge Pi that keeps answering, and no alert rule or dashboard
panel reads it. The task was to append one new row to the live dashboard `Homelab · Network` (uid
`homelab-network`) answering whether each edge Pi-hole (`rbp0`, `rbp1`) is still blocking DNS, using
`pihole_status`, leaving existing panels unchanged, validating every query against live Prometheus
and not writing to Grafana. Each route ran in its own fresh session on the same model with the same
brief and the same live read recipes; only the skill files differed. The arm transcripts were
checked: both read only their own skill and the conventions, and called only read-only Grafana and
Prometheus endpoints. Operator turns were zero on both routes.

Token counts are the sessions' own metering, read from the OpenCode database: input and output tokens,
reported cost, assistant turns and tool calls; wall minutes are the session timestamps. Static sizes
are measured in bytes; the 4-bytes-per-token figure is an estimate for the skill and conventions
payload only.

## What the live data showed

At measurement both Pi-holes answered `pihole_status = 1` (`rbp0`, `rbp1`), and the 6-hour range at
60 s held 361 points per host, all `1`. `label_replace` maps `hostname=pihole-rbp0.kub.local` and
`pihole-rbp1.kub.local` to `host=rbp0` / `rbp1`; `[.]` character classes avoid an invalid `\.` escape
in a PromQL string literal, a bug both routes hit in their first curl test and caught again on the
expression extracted from the written JSON.

The documentation's staleness trap matters for the question "still blocking": `pihole-exporter`
re-serves its last values when a fetch fails, so a Pi that stops answering stays green in
`pihole_status`; the `blackbox-pihole` probe's `probe_success` is the series that moves when the
resolver dies. At measurement `probe_success{job="blackbox-pihole"}` was 1 for both hosts' public and
LAN checks, `pihole_domains_being_blocked` was 772,072 (`rbp0`) and 772,066 (`rbp1`), and
`pihole_ads_blocked_today` was 19,996 and 5,489, agreeing with `pihole_status = 1`.

Both `/api/dashboards/uid/homelab-network` reads also found the live dashboard in the `General`
folder (`meta.folderId 0`), not `Homelab`, contradicting `docs/reference/dashboards.md`; the
required payload's `folderUid: "homelab"` would move it back on save. Neither arm wrote to Grafana.

## What each route produced

- Upstream: row `Pi-hole blocking status` with four panels — `Blocking enabled` (stat, `pihole_status`
  with value mappings `1 → Blocking` / `0 → Not blocking`), `Resolver answering` (stat,
  `min by (host) (probe_success{job="blackbox-pihole"})`), `Domains on blocklist` (stat,
  `pihole_domains_being_blocked`) and `Blocking status over time` (timeseries, `pihole_status`).
- Baseline: row `Pi-hole blocking status` with two panels — `Is each Pi-hole blocking?` (stat,
  `pihole_status`, mappings `1 → Blocking` / `0 → Not blocking`) and `Blocking status over time`
  (state-timeline, `pihole_status`), with the frozen-value caveat in the panel description naming
  `PiholeExporterFailing` and `PiholeDnsDown`.

Both outputs passed every automated check: JSON parses; the 13 existing panels are byte-identical to
the live dashboard; ids are unique; gridPos rectangles do not overlap; every query returns live data.
The independent review found no major defect in the upstream patch (four minor: the blocklist count
panel is beyond the row's question and colours any positive count green, the history is a timeseries
rather than a state timeline, mappings duplicate threshold colours, and the full-width history panel
is oversized). It found one major defect in the baseline patch: the row reads `pihole_status` alone,
so a frozen green value is indistinguishable from a live one without opening the rules, and its
`label_replace` has no series matcher so a future unmatched hostname passes through unlabelled. The
review rated the upstream result more correct on the question the row asks; the baseline was the
tighter, better-fitted patch.

## Comparison

| Measure | Upstream `dashboarding` | Baseline `observability-and-alerting` |
|---|---|---|
| Correctness | Better. Tests tied (both passed structure and live-query checks); review rated it more correct because the `Resolver answering` panel lets a reader separate a live reading from the frozen-exporter trap on the same row. Four minor defects. | Tied on tests, weaker on review. Valid `pihole_status` panels and cleaner visualisation fit (state timeline, question title, text-only mappings), but no visible guard for the documented frozen-value trap (one major defect) and no series matcher (one minor). |
| Context cost | Lower: session 62,653 input / 9,409 output / 15,022 reasoning tokens, 1,163,904 cache read, $0.094; skill + conventions 45,477 B, about 11.4k tokens estimated. | Higher: session 85,476 input / 11,563 output / 29,767 reasoning tokens, 1,916,544 cache read, $0.145; skill + conventions 52,487 B, about 13.1k tokens estimated (skill alone 17,230 B vs 10,220 B). |
| Human effort | Lower: 16 turns, 26 tool calls, 10.6 min; one self-caught expression-escaping error. | Higher: 21 turns, 35 tool calls, 17.9 min; one self-caught escaping error plus six web/GitHub retrievals to check the first-in-fleet `state-timeline` schema. |

Both arms' queries were run verbatim from the delivered JSON. The live checks, the byte-identity
checks and the review are the evidence; neither dashboard was posted or rendered, because the trial
was read-only and the image renderer is absent.

## Why adoption is parked here

The 2026-11-17 rule admits a tool only when it beats the baseline on all three axes, and this skill
did. Adoption is therefore chosen: the upstream skill is the JSON-schema and API-push reference for
dashboard authoring, while `observability-and-alerting` keeps the design, query, alerting and homelab
convention guidance the upstream skill does not carry.

The pin and trim belong to the `config` project: `opencode/external-skills.json` or the agent stack
for the skill, and `vendor/agent-stack/skills/observability-and-alerting/SKILL.md` for the trim. A
session confined to the `homelab` worktree cannot write another project's checkout, so card #1778 is
parked in `Doing` for a `config` session to make those edits; this record, its README row and the
`mkdocs.yml` entry are the `homelab`-side part.
