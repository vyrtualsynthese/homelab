# Trial — helm-validator, 2026-12-19

> **In one line.** The 2026-12-19 trial of `akin-ozer/cc-devops-skills` `helm-validator` on the
> real `mktxp` chart, rejected: it did not beat the local `chart-rebuild` skill on correctness and
> cost more context, tokens and turns.
>
> **Use it when** someone proposes the `cc-devops-skills` `helm-validator` skill, or you want the
> measurement behind its rejection · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** `cluster/helm/monitoring/mktxp/Chart.yaml`,
> `cluster/helm/monitoring/mktxp/values.yaml`,
> `cluster/helm/monitoring/mktxp/templates/deployment.yaml`, `docs/charts/README.md`,
> `.opencode/opencode.json`

Card #1786 asked for one real homelab chart under `cluster/helm/` validated with the upstream skill
and again with `chart-rebuild`, then compared on correctness (tests and review), context cost (tokens
and turns) and human effort. The 2026-11-17 audit rule (`agentic-setup-audit-2026-11-17.md` §8 in the
`config` repo) admits a tool only when it beats the baseline on all three. This skill did not.

## Method

Measured on 2026-12-19 from `origin/develop` in the `homelab` worktree. The upstream skill is
`akin-ozer/cc-devops-skills` `devops-skills-plugin/skills/helm-validator` at commit
`276af751e659315aaf56d3ad13d7c26f4e72e28a` (Apache-2.0, 353 stars, last push 2026-07-26, author
Akin Ozer in Istanbul): `SKILL.md` 1,170 lines / 35,061 B plus three references totaling 56,467 B,
and assets, scripts and tests — 91,528 B of skill text before the attachments. The baseline is
`chart-rebuild`, 156 lines / 8,434 B, wired in `.opencode/opencode.json`. Both routes read the same
351-line / 31,269 B contract page, `docs/charts/README.md`.

The task was a read-only validation of `cluster/helm/monitoring/mktxp`, an older hand-maintained
chart with real contract gaps: report defects and proposed fixes, honour the contract's documented
exceptions, and change nothing. Each route ran in a fresh `general` subagent on the same gateway
model, with the same brief and chart; only the skill text differed. Operator turns were zero on both
arms. The reports were judged blind by one `reviewer` against the contract and the chart. Token
counts, cost, turns, tool calls and wall time come from the OpenCode database (`session_v2`).

## What the chart showed

Both arms passed every repository checker the contract names — `helm lint`, `helm template`,
`kubeconform`, `check-charts`, `check-pod-labels`, `check-chart-contract`, `check-exposure`,
`check-traefik-refs` and the `app-version` exemption — because those checks do not see the chart's
real gaps. `mktxp` has no liveness or readiness probe at all (`check-chart-contract` enforces
readiness only when a liveness probe exists), no `seccompProfile` on either container or at pod
level (two of requirement 15's three parts are present), an init container with no memory
request or limit, no chart README to carry the required readiness and log-level records, no
`prometheus.io/path` annotation, port `49090` typed in both `values.yaml` and the template instead
of one values block, dead `helm create` values (`replicaCount`, `ingress.*`, `serviceAccount.create`),
a `name : conf-volume` typo, a stale comment saying the digest-pinned image floats, and no row in
the contract's probe table or `docs/reference/chart-sizing.md` despite a measured-sizing comment.

Both reports found those core defects and correctly excused the documented exceptions (missing
`appVersion`, `latest@sha256:...`, no Service, no route, no config claim, running as root with
narrowed capabilities). The blind review found the candidate's contract reasoning tighter and
without a false defect call, but it misquoted `serviceAccount.create: true` when the file says
`false` and miscounted the exemption table row. The baseline additionally caught the missing
contract-record row and an empty-`image.tag` fallback that would render an invalid image reference
(`ghcr.io/akpw/mktxp:`); its one overstated claim filed pod-template label drift and a missing
`automountServiceAccountToken: false` under requirement 9, and its chart-population count was wrong
(`mktxp` is one of three charts using `app.selectorLabels` on the pod template, not the only one).

## Comparison

| Measure | Candidate — upstream `helm-validator` | Baseline — `chart-rebuild` |
|---|---|---|
| Correctness | 8 warnings, 3 low, 5 info; every defect call sound and all documented exceptions honoured. Two minor factual slips (a quoted values key and an exemption row number). | 1 high, 5 medium, 8 low; the same core defects plus two genuine findings the candidate missed. One overstated requirement-9 claim and one wrong population count. |
| Review verdict | Loses narrowly: the blind reviewer rated the baseline more correct overall because its defect ledger is strictly larger and its errors change no conclusion. | Wins narrowly: equal on the shared core, with two extra genuine findings. |
| Context cost | Higher: 81,041 input + 7,795 output + 23,113 reasoning + 1,266,496 cache-read = 1,378,445 tokens, $0.1177; 17 assistant turns, 33 tool calls; skill text 91,528 B (~22.9k tokens estimated). | Lower: 73,799 input + 8,536 output + 26,391 reasoning + 994,048 cache-read = 1,102,774 tokens, $0.1145; 16 assistant turns, 37 tool calls; skill text 8,434 B (~2.1k tokens estimated). |
| Human effort | Zero operator turns, one dispatch; wall 15m 04s. Needed a fresh fetch of the upstream repository and hit this box's python-yq flavour, which skipped one structure sub-check. | Zero operator turns, one dispatch; wall 17m 25s. The skill was already wired in `.opencode/opencode.json` and its checks are the repository's own commands. |

Both arms left the worktree unchanged and made no cluster write; the candidate ran one server-side
dry-run that persists nothing, and the baseline read the live Deployment to confirm the render
matched it.

## Why this is a rejection

The 2026-11-17 rule admits a tool only when it beats the baseline on all three axes. The candidate
did not beat correctness (the blind review rated the baseline narrowly more correct) and did not
beat context cost (more total tokens, a higher recorded cost and one more assistant turn). It only
matched or edged human effort on wall time and tool calls, which cannot carry adoption alone.
Therefore it is rejected: no pin was added to the `config` repository's
`opencode/external-skills.json`, no change was made to the agent stack's `chart-rebuild` skill, and
no duplicated check was deleted. This record page is the measurement the audit rule asks for.

A retrial is not worth running unless the upstream skill shrinks its 91.5 KB payload or learns the
homelab contract's exceptions and own check commands.
