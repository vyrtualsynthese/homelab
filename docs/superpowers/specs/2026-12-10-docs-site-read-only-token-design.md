# Docs-site token: prove it is read-only, and refuse one that is not

> **Kind:** design · **Card** [/tasks/844](/tasks/844) · **Date** 2026-12-10

## Intent

The builder in `cluster/helm/docs-site` reads every repository with one GitHub token. The chart, the
builder's docstring and the runbook all call that token read-only, but nothing checks it: Step 2 of
`docs/runbooks/docs-site-first-run.md` looks at the token's first eleven characters, and Step 8
installs whatever `GITHUB_PERSONAL_ACCESS_TOKEN` holds. A write-capable token that leaks through the
build is a credential that can rewrite every repository the account reaches.

Measured on 2026-12-10: the token in `~/.config/secrets/keys.env` **can write**. Deleting a git ref
that does not exist answered `422 Reference does not exist`, which GitHub returns only after the
`Contents: write` check passes; a token without that permission answers `403`.

## Why the obvious check does not exist

GitHub publishes no permission list for a fine-grained token. `X-OAuth-Scopes` is a classic-token
header and is absent here; the `permissions` object on `GET /repos/{owner}/{repo}` is the *caller's*
role on the repository (`admin: true` for the owner), not the token's grant. `gh auth status` shows
scopes for classic tokens only. There is no API that reports the grant, and no API that creates a
fine-grained token — that is the GitHub web UI, so the replacement token is the operator's step.

So the only proof available is a request that succeeds only with `Contents: write`. Deleting a git
ref that cannot exist does exactly that and changes nothing:

| answer | meaning |
|---|---|
| `403 Resource not accessible by personal access token` | the token is read-only — pass |
| `422 Reference does not exist` | the token holds `Contents: write` — refuse |
| `401` / `404` | the token is rejected or cannot see the repository — refuse, naming it |

The ref name carries a random suffix (`refs/heads/docs-site-read-only-probe-<12 hex>`), so the request
cannot delete a branch somebody created by accident.

## Approaches

- **A — probe in the builder, and the same probe in the runbook.** `build.py` runs the request at
  startup and aborts unless it is refused; Steps 1, 2 and 8 run it before installing or rotating.
  One extra request a minute against a 5,000/hour budget, and a wrong token fails the CronJob loudly.
- **B — runbook only.** Document the probe, change no code. Cheapest, and nothing stops the next
  rotation from installing a write token.
- **C — deploy key or GitHub App installation token.** Least privilege by construction and no
  long-lived PAT, but deploy keys are per repository and do not serve API discovery, and an App adds
  registration, a private key Secret and a token-minting step to the CronJob.

**Chosen: A**, by the operator on 2026-12-10.

## Goals and non-goals

- Goal: a write-capable token never builds a site, whether it arrives by rotation, by a hand edit of
  the Secret, or by a stale value left behind.
- Goal: the runbook proves the permit, not the prefix, at creation and at rotation.
- Goal: the docs site stops depending on the machine token; a dedicated
  `GITHUB_DOCS_READ_TOKEN` in `~/.config/secrets/keys.env` feeds Secret `github-docs-ro`.
- Non-goal: replacing the token. Creating a fine-grained PAT is a UI action, so the operator creates
  it; the session writes the procedure and the enforcement.
- Non-goal: a GitHub App, an SSH deploy key, or any change to what the builder reads.

## Design

- `http_request(method, url, headers, timeout)` becomes the one HTTP primitive; `http_get` delegates
  to it, so its callers and tests are untouched.
- `assert_read_only_token(settings, repo)` sends `DELETE /repos/{owner}/{repo}/git/{probe_ref}` and
  returns on `403`, raises `ConfigError` on `422`, `401` and `404` with a message naming the token
  and the repository, and raises `GithubError` on anything else so an outage is not mistaken for a
  bad token.
- `main()` calls it once, after the repository list is settled and before any build, on the first
  repository (or the one `--repo` names). `ConfigError` exits 2 — a configuration fault, and the
  failing CronJob is the alarm. `GithubError` follows the existing listing rule: exit 0 when
  `is_github_outage()` says GitHub could not answer, otherwise 1.
- The builder's own revision (`builder.revision` in `values.yaml`) moves with the script so a deploy
  retries the pairs a previous build failed.
- The runbook writes the probe once and points Steps 2 and 8 at it, and says why the API cannot
  report the grant.

## What is left to the builder

The exact wording of the refusal, the exit code path, and the test names; whether the probe reports
the repository it probed in the log. The plan fixes the signatures and the tests.
