# Docs-site read-only token enforcement — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The docs-site builder refuses to run with a GitHub token that can write, and the runbook proves a token is read-only before it is installed.

**Architecture:** One new HTTP primitive (`http_request`) in the builder, one startup guard (`assert_read_only_token`) called from `main()` after the repository list is settled, and the same probe written into the runbook's create/verify/rotate steps. No new dependency, no chart object, no token created by the session.

**Tech Stack:** Python 3 standard library and PyYAML (what the `zensical/zensical:0.1.6` image already ships); Helm chart; MkDocs rules for the docs page; `unittest` for the builder tests.

**Spec:** `docs/superpowers/specs/2026-12-10-docs-site-read-only-token-design.md`

## Global Constraints

- The builder runs inside `zensical/zensical:0.1.6`: standard library plus the PyYAML it ships. No new import beyond `uuid`.
- The probe must be safe to run once a minute forever: it creates nothing and deletes nothing.
- `view` RBAC excludes Secrets, so nothing in this plan reads Secret `github-docs-ro` from a session.
- YAML: 2 spaces, lowercase keys. `cluster/argocd/**` is untouched here, so no CRLF handling.
- Commit prefixes: `🚀` feature, `🐛` fix.
- Docs: `docs/runbooks/docs-site-first-run.md` keeps its banner (`> **In one line.**`, `> **Use it when**`, `**Verified**`, `**Kind**`, `**Sources**`) — the page's facts change, not its shape.

## Review Focus

- A read-only token must **pass**: `403` is the success answer, and a guard that refuses it turns the site off.
- The probe must never delete a real branch: the ref name carries a random suffix on every call.
- A GitHub outage must not become a card: `5xx` and transport failures keep the listing rule (exit 0).
- The probe must not run when the owner has no repositories, and `--repo` must probe the repository it was given.
- The token must never reach a log line: every message goes through `scrub()`, and the probe's own message carries only the repository and the status.

---

### Task 1: Refuse a write-capable token in the builder

**Files:**
- Modify: `cluster/helm/docs-site/files/build.py` (imports ~line 70; `http_get` at ~line 305; new guard beside `probe_repo` ~line 430; `main()` at ~line 3152)
- Test: `hack/tests/test_docs_builder.py` (new methods in `DocsBuilderTest`)

**Interfaces:**
- Consumes: `load_settings() -> Settings` (has `.token`, `.owner`), `api_headers(token)`, `api_message(body, status)`, `is_github_outage(exc)`, `scrub(text)` — all existing.
- Produces:
  - `http_request(method: str, url: str, headers: dict[str, str], timeout: int = JSON_TIMEOUT) -> tuple[int, Any, bytes]`
  - `assert_read_only_token(settings: Settings, repo: str) -> None` (raises `ConfigError` or `GithubError`)
  - constant `READ_ONLY_PROBE_PREFIX = "docs-site-read-only-probe-"`

- [ ] **Step 1: Write the failing tests**

Add to `DocsBuilderTest`, next to `test_probe_tells_a_deleted_repository_from_a_refused_one`:

```python
def test_a_read_only_token_passes_the_probe(self) -> None:
    """403 is the answer a token without `Contents: write` gets, and it must not stop the run."""
    calls = []
    original = self.build.http_request
    try:
        self.build.http_request = lambda method, url, headers, **kw: (
            calls.append((method, url)) or (403, {}, b"{}")
        )
        self.build.assert_read_only_token(self.build.load_settings(), "homelab")
    finally:
        self.build.http_request = original
    method, url = calls[0]
    self.assertEqual(method, "DELETE")
    self.assertTrue(
        url.startswith("https://api.github.com/repos/vyrtualsynthese/homelab/git/refs/heads/"),
        url,
    )
    self.assertIn(self.build.READ_ONLY_PROBE_PREFIX, url)

def test_a_write_capable_token_stops_the_run(self) -> None:
    """422 means the permission check passed and the ref was simply absent."""
    original = self.build.http_request
    try:
        self.build.http_request = lambda method, url, headers, **kw: (422, {}, b"{}")
        with self.assertRaises(self.build.ConfigError) as caught:
            self.build.assert_read_only_token(self.build.load_settings(), "homelab")
    finally:
        self.build.http_request = original
    self.assertIn("can write", str(caught.exception))
    self.assertIn("homelab", str(caught.exception))

def test_a_token_that_cannot_see_the_repository_is_refused(self) -> None:
    original = self.build.http_request
    try:
        for status in (401, 404):
            self.build.http_request = lambda method, url, headers, **kw: (status, {}, b"{}")
            with self.assertRaises(self.build.ConfigError):
                self.build.assert_read_only_token(self.build.load_settings(), "homelab")
    finally:
        self.build.http_request = original

def test_an_outage_during_the_probe_is_not_a_bad_token(self) -> None:
    original = self.build.http_request
    try:
        self.build.http_request = lambda method, url, headers, **kw: (503, {}, b"{}")
        with self.assertRaises(self.build.GithubError) as caught:
            self.build.assert_read_only_token(self.build.load_settings(), "homelab")
    finally:
        self.build.http_request = original
    self.assertTrue(self.build.is_github_outage(caught.exception))

def test_the_probe_ref_is_different_on_every_call(self) -> None:
    """A fixed name could one day be a real branch; the suffix rules that out."""
    seen = []
    original = self.build.http_request
    try:
        self.build.http_request = lambda method, url, headers, **kw: (
            seen.append(url) or (403, {}, b"{}")
        )
        self.build.assert_read_only_token(self.build.load_settings(), "homelab")
        self.build.assert_read_only_token(self.build.load_settings(), "homelab")
    finally:
        self.build.http_request = original
    self.assertNotEqual(seen[0], seen[1])
```

- [ ] **Step 2: Run the tests and watch them fail**

Run: `python3 hack/tests/test_docs_builder.py -k read_only_token` and `-k write_capable` and `-k probe_ref_is`
Expected: `AttributeError: module 'docs_site_build' has no attribute 'http_request'` (or `assert_read_only_token`).

- [ ] **Step 3: Add `http_request` and make `http_get` delegate**

Replace the body of `http_get` with a delegation, and put the current body in the new primitive:

```python
def http_request(
    method: str,
    url: str,
    headers: dict[str, str],
    timeout: int = JSON_TIMEOUT,
) -> tuple[int, Any, bytes]:
    """Send one request and return (status, headers, body) instead of raising on 4xx.

    A transport failure (DNS, timeout, connection reset — all `OSError`) is
    raised as `GithubError(None, …)` rather than escaping: one unreachable
    moment must cost one (repo, ref) pair, not the whole run.
    """
    request = urllib.request.Request(url, headers=headers, method=method)
    ...  # the existing body of http_get, unchanged


def http_get(
    url: str, headers: dict[str, str], timeout: int = JSON_TIMEOUT
) -> tuple[int, Any, bytes]:
    """GET a URL; the read path every caller used before the token probe existed."""
    return http_request("GET", url, headers, timeout)
```

- [ ] **Step 4: Add the guard**

Add `import uuid` to the imports, the constant next to `NAME_PATTERN`, and the function above `probe_repo`:

```python
READ_ONLY_PROBE_PREFIX = "docs-site-read-only-probe-"


def assert_read_only_token(settings: Settings, repo: str) -> None:
    """Refuse to build when the token can write to the repository it reads.

    GitHub publishes no permission list for a fine-grained token — there is no
    `X-OAuth-Scopes` header and `GET /repos/{owner}/{repo}` reports the caller's
    role, not the token's grant — so the only proof is a request that succeeds
    only with `Contents: write`. Deleting a git ref that does not exist is such
    a request and changes nothing: a read-only token is refused by the
    authorisation check (403) and a write-capable one reaches the ref and finds
    it absent (422). The suffix is fresh on every call, so the name cannot be a
    branch somebody made.
    """
    ref = f"refs/heads/{READ_ONLY_PROBE_PREFIX}{uuid.uuid4().hex[:12]}"
    url = f"{API_ROOT}/repos/{settings.owner}/{repo}/git/{ref}"
    status, _, body = http_request("DELETE", url, api_headers(settings.token))

    if status == 403:
        return
    if status == 422:
        raise ConfigError(
            f"the GitHub token can write to {settings.owner}/{repo} "
            f"(DELETE {ref} answered 422, not 403); install a fine-grained token "
            "with Contents: read and Metadata: read only"
        )
    if status in (401, 404):
        raise ConfigError(
            f"the GitHub token cannot read {settings.owner}/{repo}: "
            f"HTTP {status} {api_message(body, status)}"
        )
    raise GithubError(status, f"token check on {settings.owner}/{repo}: HTTP {status}")
```

- [ ] **Step 5: Call it from `main()`**

In `main()`, after the `repos` / `whole_catalogue` block and before `if not args.dry_run:`:

```python
    if repos:
        try:
            assert_read_only_token(settings, repos[0])
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except GithubError as exc:
            print(f"error: token check failed: {scrub(exc.message)}", file=sys.stderr)
            return 0 if is_github_outage(exc) else 1
```

- [ ] **Step 6: Run the whole builder test file**

Run: `python3 hack/tests/test_docs_builder.py`
Expected: `OK` with every test passing, the new five included.

- [ ] **Step 7: Commit**

```bash
git add cluster/helm/docs-site/files/build.py hack/tests/test_docs_builder.py
git commit -m "🚀 feat(docs-site): refuse a token that can write"
```

---

### Task 2: Prove the permit in the runbook and the chart's prose

**Files:**
- Modify: `docs/runbooks/docs-site-first-run.md` (Preconditions ~line 46, Step 1 ~line 55, Step 2 ~line 92, Step 8 ~line 228, Success ~line 250)
- Modify: `cluster/helm/docs-site/README.md` (section "First run and the token", last section)
- Modify: `cluster/helm/docs-site/values.yaml` (`builder.revision`, `secret` comment)

**Interfaces:**
- Consumes: `READ_ONLY_PROBE_PREFIX` and the 403/422 rule from Task 1 — the page quotes the request and the two answers, not the code.
- Produces: nothing other tasks import.

- [ ] **Step 1: Step 1 of the runbook — the dedicated token**

Replace the "The token itself." paragraph so it names a **dedicated** token, not the machine one: fine-grained, resource owner `vyrtualsynthese`, **All repositories**, exactly `Contents: Read-only` and `Metadata: Read-only`, stored in `~/.config/secrets/keys.env` as `GITHUB_DOCS_READ_TOKEN`. Keep the "What bounds the risk rather than the token's rights" list and add one line: the builder refuses a token that can write, so the two bounds are now the permit itself and the build's isolation.

Add directly after the paragraph, as its own block:

```markdown
**Prove it is read-only before it goes anywhere.** GitHub reports no permission list for a
fine-grained token, so the check is a request that only succeeds with `Contents: write`: delete a git
ref that cannot exist. `403` is the pass; `422 Reference does not exist` means the permission is
there.

```bash
set -a; . ~/.config/secrets/keys.env; set +a
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE \
  -H "Authorization: Bearer $GITHUB_DOCS_READ_TOKEN" \
  https://api.github.com/repos/vyrtualsynthese/homelab/git/refs/heads/docs-site-read-only-probe-manual
# expect: 403   (422 means the token can write — do not install it)
```

The name is fixed here for a copy-paste check; the builder appends a random suffix on every run.
```

- [ ] **Step 2: Step 2 of the runbook — the key holds a read-only token**

Replace the `head -c 11` check with two checks, the prefix and the permit:

```bash
kubectl -n docs get secret github-docs-ro -o jsonpath='{.data.token}' | base64 -d | head -c 11
# expect: github_pat_

kubectl -n docs get secret github-docs-ro -o jsonpath='{.data.token}' | base64 -d \
  | xargs -I{} curl -s -o /dev/null -w '%{http_code}\n' -X DELETE \
      -H "Authorization: Bearer {}" \
      https://api.github.com/repos/vyrtualsynthese/homelab/git/refs/heads/docs-site-read-only-probe-manual
# expect: 403   (422 means the Secret holds a write token)
```

- [ ] **Step 3: Step 8 — rotate the dedicated token, proving it again**

Change the source variable to `GITHUB_DOCS_READ_TOKEN`, put the probe between the source and the
`kubectl apply`, and close the paragraph with: the builder re-probes on its next run, so a wrong
token fails the job within the minute instead of publishing with it. Drop the sentence "If the
machine token is ever replaced by a dedicated read-only one, this is the only place that changes."

- [ ] **Step 4: Success list**

Add one line to "Success, in one place":

```markdown
- A run with a write-capable token does not build: the job fails with
  `the GitHub token can write to vyrtualsynthese/<repo>` and the served site is left alone.
```

- [ ] **Step 5: README, values and the revision**

- `cluster/helm/docs-site/README.md`, section "First run and the token": say the Secret is fed from
  `GITHUB_DOCS_READ_TOKEN`, and that the builder refuses a token that can write.
- `cluster/helm/docs-site/values.yaml`: `builder.revision` `"6"` → `"7"` (the build environment
  changed), and extend the `secret` comment with `the builder refuses a token that can write`.

- [ ] **Step 6: Run the checks**

```bash
python3 hack/tests/test_docs_builder.py
hack/check-charts.sh
helm template docs-site cluster/helm/docs-site -n docs >/dev/null
hack/check-docs.sh --base origin/develop
```

Expected: tests `OK`; `check-charts.sh` reports no `FAIL` for `cluster/helm/docs-site`; `helm
template` exits 0; `check-docs.sh` passes its link and banner checks for this page.

- [ ] **Step 7: Commit**

```bash
git add docs/runbooks/docs-site-first-run.md cluster/helm/docs-site/README.md cluster/helm/docs-site/values.yaml
git commit -m "📝 docs(docs-site): prove the token is read-only before installing it"
```
