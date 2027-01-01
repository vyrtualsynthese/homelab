# Trial helm-validator against chart-rebuild — plan

> Card #1786. Plan for the 2026-12-19 skill trial; execution is read-only on the chart, the only
> repository change is the trial record.

## Target

`cluster/helm/monitoring/mktxp` — a real hand-maintained chart under `cluster/helm/`, older than
the reference shape (boilerplate `Chart.yaml`, no README, no liveness probe, empty pod
`securityContext`) so both arms have real contract and best-practice questions to answer.

## Baseline and candidate

- Baseline: `chart-rebuild`, 156 lines / 8,434 B, wired in `.opencode/opencode.json`, plus the
  repository contract `docs/charts/README.md`.
- Candidate: `akin-ozer/cc-devops-skills` `helm-validator`, commit
  `276af751e659315aaf56d3ad13d7c26f4e72e28a`, Apache-2.0, `SKILL.md` 1,170 lines / 35,061 B plus
  three references (56,467 B), assets, scripts and tests.

## Tasks

1. [x] Pin the upstream revision and copy both skill files into `/tmp/opencode/helm-validator-trial`
   so each arm reads only its own skill. Verify the tools (helm, yamllint, kubeconform, kubectl,
   yq) are present.
2. [ ] Run the candidate arm in a fresh `general` subagent with `helm-validator` and
   `docs/charts/README.md`; ask for a read-only validation report on `mktxp` with severity-ranked
   findings and proposed fixes. Record the session id, tokens, cost, turns and wall time.
3. [ ] Run the baseline arm in a fresh `general` subagent on the same model with `chart-rebuild` and
   the same brief. Record the same measures.
4. [ ] Send both reports blind to one `reviewer` subagent against `docs/charts/README.md` and the
   chart; score correctness (did it find the real defects, did it avoid false positives).
5. [ ] Apply the 2026-11-17 audit rule across correctness, context cost and human effort. Record the
   verdict in `docs/audit/helm-validator-trial-2026-12-19.md`, add the `docs/audit/README.md` row and
   the `mkdocs.yml` nav entry. If adopted, the `config` pin/trim cannot be written from this
   worktree, so park the card in `Doing` for a `config` session instead of claiming the pin.
6. [ ] Run `hack/check-all.sh` and the `hack/tests` suite after rebasing onto `origin/develop`,
   commit, open the PR against `develop`, merge, then hand the card over and run the board audit.
