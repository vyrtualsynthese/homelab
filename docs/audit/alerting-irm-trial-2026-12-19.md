# Trial — alerting-irm, 2026-12-19

> **In one line.** The 2026-12-19 trial of `grafana/skills` `alerting-irm` on the `DriveWorn` alert
> rule and its routing, rejected because the baseline was more correct and cheaper on every cost
> measure.
>
> **Use it when** you are deciding whether to pin a Grafana alerting skill, or repeating a skill
> trial · **Verified** 2026-12-19 · **Kind:** record
>
> **Sources** `docs/reference/alerts.md`, `docs/observability-conventions.md`,
> `docs/reference/dashboards.md`, `docs/runbooks/alert-relay.md`

Card #1780. The 2026-11-17 audit rule (`agentic-setup-audit-2026-11-17.md` §8 in the `config` repo) keeps
an external skill only when it beats the baseline on all three of correctness (tests and review),
context cost (tokens and turns) and human effort (turns and minutes). This trial ran the upstream
skill on one real homelab alert-rule task and recorded the measurement that rejected it.

## Task and method

The target was the live `DriveWorn` rule (`bg5bcigrw9xxcb`) and its notification routing for the
worn Crucial BX500 at `/dev/sdf` on `nas`, the incident recorded in Backlog card #468 and
[`reference/alerts.md`](../reference/alerts.md). Both arms received the same prompt, the live rule,
notification-policy and contact-point JSON read from Grafana on 2026-12-19, and the homelab docs
[`reference/alerts.md`](../reference/alerts.md) and
[`observability-conventions.md`](../observability-conventions.md). They were fresh `general`
subagents on the same model, with one skill loaded each:

- **Candidate** (`ses_d73d4f1ecffe3Xu3jaBd6kwVMH`): `grafana/skills` `alerting-irm`, fetched from
  `github.com/grafana/skills` at commit `8fb72a527961f05e708f53d2a0500709e12d7970` (Apache-2.0):
  `SKILL.md` 187 lines plus `references/{alerting,irm,slo}.md`, 466 lines and 16.8 KB in total.
- **Baseline** (`ses_d73d4f1ecffdnG4DYel1FUz3Tg`): `observability-and-alerting` from the agent
  stack, 273 lines, the skill this repository names in `.opencode/opencode.json`.

The two answers were then judged blind by one `reviewer`
(`ses_d73bd4287ffeGStq00bsGBXXaL`) against those docs and live objects.

## Measurement

| Measure | Candidate — `alerting-irm` | Baseline — `observability-and-alerting` |
|---|---|---|
| Correctness | pass with minor issues: one **material** defect and an unsound omission (below) | pass with minor issues: citation and wording slips only |
| Input tokens | 141,260 | 114,585 |
| Output tokens | 7,753 | 6,927 |
| Reasoning tokens | 50,862 | 32,381 |
| Cache-read tokens | 1,501,376 | 676,608 |
| Total tokens processed | 1,701,251 | 830,501 |
| Assistant turns | 18 | 10 |
| Wall time | 25m 26s | 21m 3s |
| Recorded cost | $0.201962 | $0.144713 |
| Human effort | 1 dispatch, 0 corrections | 1 dispatch, 0 corrections |

The session store reports recorded cost, not a plan bucket percentage; the token counts above are
the measured context cost instead.

Both arms reached the same verdict on the rule: the expression is positive when firing, `for: 1h`,
`noDataState`/`execErrState` both `OK`, `severity: warning` and `board: card` are correct, the
`board=card` route delivers one Discord notice and one `alerts` board card with a `1y` repeat, and
the old `DriveNeedsReplacement` silence is not needed. Both also noticed the live policy's repeat
cadences (`1y` everywhere) and root `group_by ["..."]` disagree with the values recorded in
`reference/alerts.md`; that is a separate policy issue and formed no part of the rule verdict.

**Where the candidate was less correct.** Its verification plan told the reader to run
`kubectl -n monitoring logs deploy/alert-relay`, which `reference/alerts.md` forbids outright on this
workstation. It also noticed the rule's `summary` says "has used up its rated life" when the rule can
fire on exit bit 32 alone, but left the wording unchanged; the baseline supplied the corrected
annotation and a complete round-trip `PUT` body that changes only `summary`, and stated the policy
drift's full consequences. The baseline's minor slips (calling a normalised wear count "raw",
attributing the no-`kubectl` line to the wrong page, reversing the fix-card relation direction) did
not change an answer.

## Decision

**Rejected.** The candidate lost correctness (the reviewer judged the baseline more correct on the
verification plan, the policy-drift consequences and the annotation correction), lost context cost
(2.05× the total tokens, 18 turns against 10, +39.6 % recorded cost), and tied on human effort.
It therefore fails §8's "beats the baseline on all three" rule.

No pin and no edit to `observability-and-alerting` followed. This record page is the measurement the
audit rule asks for.
