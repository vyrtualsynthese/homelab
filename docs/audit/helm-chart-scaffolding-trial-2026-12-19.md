# Trial — helm-chart-scaffolding, 2026-12-19

> **In one line.** The 2026-12-19 trial of `wshobson/agents` `helm-chart-scaffolding` on the
> `mktxp` chart against `chart-rebuild`, rejected: it was marginally more correct but cost more
> context and more human effort, so it did not beat the baseline on all three axes.
>
> **Use it when** you are deciding whether to pin a Helm chart scaffolding skill, or repeating a
> skill trial · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** `cluster/helm/monitoring/mktxp`, [the chart contract](../charts/README.md),
> [metrics](../reference/metrics.md), [chart notes](../reference/chart-notes.md),
> [chart sizing](../reference/chart-sizing.md), `config` `vendor/agent-stack/skills/chart-rebuild/SKILL.md`,
> and `wshobson/agents` at `ec7a90c03fcb6a453bf79e14de611b23d04c1c53`

Card #1785. The 2026-11-17 audit rule (`agentic-setup-audit-2026-11-17.md` §8 in the `config` repo)
keeps an external skill only when it beats the baseline on all three of correctness (tests and
review), context cost (tokens and turns) and human effort (turns and minutes). This trial ran the
upstream skill on one real homelab chart audit and recorded the measurement that rejected it.

## Task and method

The target was the hand-maintained chart `cluster/helm/monitoring/mktxp`, audited against
[the chart contract](../charts/README.md) with the shared references
[metrics](../reference/metrics.md), [chart notes](../reference/chart-notes.md) and
[chart sizing](../reference/chart-sizing.md). The brief was the same for both arms: find every
contract break with its requirement number, exact `file:line` evidence and concrete fix; produce a
complete corrected copy of the chart; and validate it with `helm lint`, `helm template`,
`kubeconform -strict` and the applicable `hack/` checkers, with the repository read-only and no
cluster or network access.

Both routes ran in their own fresh `general` subagent on the same model (`gateway/general`), with
one skill loaded each:

- **Upstream** (`ses_d73a2b1fcffe7wvvoQlJilaa9e`): `wshobson/agents` `helm-chart-scaffolding`,
  fetched from `github.com/wshobson/agents` at commit
  `ec7a90c03fcb6a453bf79e14de611b23d04c1c53` (MIT): `SKILL.md` 2,104 B plus
  `references/chart-structure.md` 11,498 B, `references/details.md` 9,414 B, two assets (3,991 B)
  and `scripts/validate-chart.sh` (6,506 B) — 33,513 B in six files.
- **Baseline** (`ses_d73a2b1fcffdIQFCLzC9ymmRuL`): `chart-rebuild`, `SKILL.md` 8,434 B, already
  repo-scoped to `homelab` by the `config` `skills.json`.

Each arm ran one dispatch and one continuation nudge, because it paused to report status before
writing its final files; neither needed a content correction. Transcripts were checked: each read
only its own skill and shared repository files, made no network or cluster call, and left the
repository untouched. The two answers were judged blind by one `reviewer`
(`ses_d73871cb9ffeLDyMPNZzYNNRqP`) against the contract and the original chart, with the arms
anonymised A and B.

## What both routes found

No live cluster was read. On 2026-12-19 the original chart passed `helm lint`, `helm template`
(one Deployment) and every repository chart checker — the blind spot that made the audit a fair
task. Both arms caught the same contract breaks:

- no liveness or readiness probe; adding liveness requires the readiness-exemption marker in a
  chart `README.md` that did not exist;
- no `seccompProfile: RuntimeDefault` on either container;
- init container `init-config` had no memory request or limit;
- `prometheus.io/port` was typed in values and `containerPort` in the template, and
  `prometheus.io/path` was missing (three of the four annotations);
- literal `secretName: mktxp-conf`, with the restart needed after a Secret edit undocumented;
- no log-level statement anywhere;
- boilerplate `Chart.yaml` description and `helm create` comments, dead `ingress` and
  `serviceAccount` values, an unread `replicaCount`, wrongly typed `tolerations: {}`, a stray
  space in `name :`, pod labels on `selectorLabels` rather than `labels` (reference alignment,
  not a requirement-9 break), and no `README.md` or `NOTES.txt`.

Both proposed charts passed `helm lint`, `helm template` and `kubeconform -strict`, plus
`check-pod-labels`, `check-chart-contract` (exemption marker accepted), `check-traefik-refs`,
`check_app_version` and the route-inventory and exposure steps (zero routes). What differed:

- Upstream chose an `httpGet /metrics` liveness probe (the contract-literal own health endpoint),
  kept a Deployment-only chart, and dropped the original `.helmignore`; its `Chart.yaml` comment
  wrongly says Renovate bumps the chart version.
- Baseline chose a `tcpSocket` liveness probe (arguing `/metrics` polls both RouterOS switches
  on every scrape, so a slow switch could time out and restart the pod) and added a ServiceAccount
  with no projected token, a skill-driven hardening beyond the contract. Its new README carried a
  broken relative link (`../../../docs/charts/README.md` needs four `..`), it misfiled the label
  alignment as a requirement-9 break, and it overstated that all four annotations render from the
  `metrics` block (scrape and scheme are literals; port and path are values-driven).

## Comparison

| Measure | Upstream `helm-chart-scaffolding` | Baseline `chart-rebuild` |
|---|---|---|
| Correctness | Pass with minor issues; blind reviewer rated it more correct overall: evidence lines exact, every fix wired, contract-literal `httpGet` probe. Minor: dropped `.helmignore`, wrong Renovate comment, overconfident "failed probe means the dead process" claim. | Pass with minor issues: the same findings, a defensible `tcpSocket` probe and a correctly built ServiceAccount. Minor: broken README relative link, labels misfiled as requirement-9 break, "all four annotations" overstatement. |
| Skill size | 33,513 B in six files, fetched from the upstream repository at `ec7a90c0…` | 8,434 B in one file, already repo-scoped in the stack |
| Input tokens | 185,658 | 178,013 |
| Output tokens | 17,503 | 17,202 |
| Reasoning tokens | 49,034 | 41,049 |
| Cache-read tokens | 8,233,600 | 4,889,856 |
| Assistant turns | 57 | 42 |
| Tool calls | 89 | 74 |
| Active wall time | 29.0 min (19.4 + 9.6) | 6.3 min (4.4 + 1.9) |
| Recorded cost | $0.338382 | $0.274618 |
| Human effort | 1 dispatch, 1 continuation, 0 content corrections; skill had to be fetched from upstream | 1 dispatch, 1 continuation, 0 content corrections; skill already wired into `.opencode/opencode.json` |

Token counts are the sessions' own metering from the OpenCode session store (`session_v2`);
assistant turns, tool calls and active wall minutes come from the same store. Both arms ran
concurrently on the same model.

## Decision

**Rejected.** The upstream skill won correctness narrowly on the blind review, but lost context
cost (57 assistant turns against 42, 89 tool calls against 74, 4.3 % more input tokens, 1.7 %
more output, 19.5 % more reasoning, 68 % more cache-read tokens and $0.338 against $0.275) and
human effort (29.0 active minutes against 6.3, plus the skill had to be fetched instead of
already being wired in). It therefore fails §8's "beats the baseline on all three" rule.

No pin was added to the `config` repository's `opencode/external-skills.json`, and no edit was
made to `chart-rebuild`. This record page is the measurement the audit rule asks for.
