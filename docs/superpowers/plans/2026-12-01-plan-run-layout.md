# Plan the run against the layout it ends in — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A run that gives a repository its second branch publishes both branches' sites, instead of skipping the one it already had and moving its site aside.

**Architecture:** Split `decide` at the seam it already has — the conditional head check, and the classification of that answer against a layout. Collect the plans by asking every head once and classifying against the layout the run ends in, recomputing that layout from the decisions until it stops changing; the loop is monotone, so it converges.

**Tech Stack:** Python 3.12 standard library, `unittest`, Helm chart `cluster/helm/docs-site` (the script ships in a ConfigMap).

**Spec:** `docs/superpowers/specs/2026-12-01-plan-run-layout-design.md`

## Global Constraints

- The builder runs in the `squidfunk/mkdocs-material` image: standard library plus PyYAML, nothing else. No new import.
- Every GitHub request costs rate-limit budget: the head check for a pair must be sent **once per run**, not once per classification pass.
- `decide(repo, ref, stored, full, retry_failed=False, layout=None)` keeps its signature and its behaviour; every existing caller and test keeps passing unchanged.
- `collect_plan(repos, refs, state, full, retry_failed=False, layout=None)` likewise.
- The script is 3,000 lines already. The new loop lives beside `collect_plan`, not in `main`.
- Commit prefix `🐛 fix(docs-site):`.

## Review Focus

- A repository publishing **one** branch must not be probed twice or published twice: the common case is every repository at rest, and the loop must return on the first pass when the layout does not move.
- A repository that **loses** a branch must not have the surviving branch's site read as lost: the end shape is smaller than today's, and `published_missing` must be asked about the shape the run ends in.
- `--dry-run` prints the plan and must show what a real run would do: it goes through the same `plan_run`, so both sides are answered against the same layout.
- A GitHub failure while probing a head must stay one pair's failure: `decide` catches `GithubError` today, and the split must keep that, not propagate it out of the new loop.
- A converged plan must be the one `execute` publishes: `execute` computes `planned_layout` from the decisions it is handed, so the layout the plan was answered against must be the one that function returns for those same decisions.

---

### Task 1: Split `decide` into the probe and the classification

**Files:**
- Modify: `cluster/helm/docs-site/files/build.py:1947-2094` (`Decision`, `published_missing`, `decide`, `collect_plan`)
- Test: `hack/tests/test_docs_builder.py` (append after `test_a_failed_pair_that_lost_its_site_is_rebuilt_past_the_failure_limit`)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Head: repo: str; ref: str; action: str; sha: str | None; etag: str | None; detail: str` — `action` is one of `"fetch"` (a head is there to compare), `"absent"` (no such branch), `"failed"` (the request did not answer).
  - `probe_head(repo: str, ref: str, stored: dict[str, Any]) -> Head` — the conditional check, no layout involved.
  - `classify(head: Head, stored: dict[str, Any], full: bool, retry_failed: bool = False, layout: dict[str, list[str]] | None = None) -> Decision` — pure; the `Decision` is exactly what `decide` returns today for the same inputs.
  - `decide(...)` keeps its signature and returns `classify(probe_head(repo, ref, stored), stored, full, retry_failed, layout)`.
- Consumes: `head_sha`, `entry_digest`, `failure_count`, `published_missing`, `scrub`, `DETAIL_LIMIT`, `FAILURE_LIMIT`, all already in the module.

- [ ] **Step 1: Write the failing tests**

```python
    def test_decide_is_the_probe_classified_against_a_layout(self) -> None:
        """Splitting the seam must not change one answer.

        `decide` is what every existing caller and test goes through; the split
        exists so the plan can be answered twice without re-sending a head.
        """
        original = self.build.head_sha
        self.build.head_sha = lambda repo, ref, etag: ("sha1", "etag1", "changed")
        try:
            stored = {
                "sha": "sha0",
                "etag": "etag0",
                "digest": self.build.entry_digest("sha0", "etag0"),
                "built_at": "2026-11-30T00:00:00+00:00",
                "status": "ok",
            }
            head = self.build.probe_head("repo", "main", stored)
            self.assertEqual(head.action, "fetch")
            self.assertEqual(head.sha, "sha1")

            for layout in (None, {}, {"repo": ["main"]}, {"repo": ["main", "develop"]}):
                self.assertEqual(
                    self.build.classify(head, stored, False, False, layout),
                    self.build.decide("repo", "main", stored, False, False, layout),
                    f"the split changed the answer for layout {layout}",
                )
        finally:
            self.build.head_sha = original

    def test_a_failed_head_stays_that_pairs_failure(self) -> None:
        """A GitHub error while probing must not escape the new loop."""
        original = self.build.head_sha

        def refuse(repo: str, ref: str, etag: str | None):
            raise self.build.GithubError(403, "Resource not accessible by integration")

        self.build.head_sha = refuse
        try:
            head = self.build.probe_head("repo", "main", {})
            self.assertEqual(head.action, "failed")
            self.assertIn("not accessible", head.detail)
            self.assertEqual(
                self.build.classify(head, {}, False).action, "failed"
            )
        finally:
            self.build.head_sha = original
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 hack/tests/test_docs_builder.py -k probe_head`
Expected: FAIL — `AttributeError: 'module' object has no attribute 'probe_head'`

- [ ] **Step 3: Implement the split in `cluster/helm/docs-site/files/build.py`**

`probe_head` keeps `decide`'s first half exactly: the `trusted` test on the stored digest, the `head_sha` call with `stored.get("etag") if trusted else None`, and the `GithubError` catch that becomes `Head(..., "failed", detail=scrub(exc.message)[:DETAIL_LIMIT])`. Its three non-failure outcomes are `Head(repo, ref, "absent")` for a 422/404/409, `Head(repo, ref, "fetch", sha=stored.get("sha") if status == "unchanged" else sha, etag=etag)` otherwise.

`classify` keeps the second half verbatim, reading `head.action` where `decide` read `status`: `"absent"` → `Decision(..., "absent")`; `"failed"` → `Decision(..., "failed", detail=head.detail)`; then the `stuck`, `lost` and `rebuild` expressions unchanged, with `sha = head.sha` and `etag = head.etag`.

`decide` becomes one line plus its docstring. Keep the two long comment blocks (`absent` no longer means only "no such branch"; `failed` is retried at once) with the expressions they explain — move each with its half.

- [ ] **Step 4: Run the whole builder suite to verify nothing moved**

Run: `python3 hack/tests/test_docs_builder.py`
Expected: `Ran 35 tests ... OK` (33 today, plus these two)

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/docs-site/files/build.py hack/tests/test_docs_builder.py
git commit -m "♻️ refactor(docs-site): split the head check from its classification"
```

---

### Task 2: Answer the plan against the layout the run ends in

**Files:**
- Modify: `cluster/helm/docs-site/files/build.py:2080-2094` (`collect_plan`), `:2747-2749` (`main`)
- Test: `hack/tests/test_docs_builder.py` (append after Task 1's tests)

**Interfaces:**
- Produces: `plan_run(repos: list[str], refs: tuple[str, ...], state: dict[str, Any], full: bool, retry_failed: bool = False, site_root: Path | None = None) -> list[Decision]` — every head asked for once; the `Decision`s are the plan `execute` will carry out, and `planned_layout(state, refs, decisions, site_root)` returns the layout they were answered against.
- Consumes: `probe_head`, `classify`, `layout_of`, `planned_layout`.

- [ ] **Step 1: Write the failing tests**

```python
    def test_the_run_that_adds_a_branch_builds_both(self) -> None:
        """The card: `main` is not lost because the run leaves the one-branch shape."""
        site = self.tmp / "both-site"
        state_path = self.tmp / "both-state.json"
        (site / "growing").mkdir(parents=True)
        (site / "growing/index.html").write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["growing/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "sha": "sha-main",
            "etag": "etag-main",
            "digest": self.build.entry_digest("sha-main", "etag-main"),
        }
        originals = (self.build.head_sha, self.build.fetch_tarball, self.build.build_site, dict(os.environ))
        self.build.head_sha = lambda repo, ref, etag: (
            "sha-main", "etag-main", "unchanged"
        ) if ref == "main" else ("sha-develop", "etag-develop", "changed")

        def fake_tarball(repo: str, ref: str, workdir: Path) -> Path:
            checkout = Path(workdir) / f"{repo}__{ref}" / "src"
            (checkout / "docs").mkdir(parents=True)
            (checkout / "docs/index.md").write_text("# page\n", encoding="utf-8")
            return checkout

        def fake_build(repo, ref, src, root, work, published) -> None:
            self.build._publish(repo, ref, self.make_site(), root, work, published)

        self.build.fetch_tarball = fake_tarball
        self.build.build_site = fake_build
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path), REFS="main,develop")
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            decisions = self.build.plan_run(
                ["growing"], settings.refs, state, False, False, settings.site_root
            )
            self.assertEqual(
                {d.key: d.action for d in decisions},
                {"growing/main": "build", "growing/develop": "build"},
                "`main` is present at the one-branch path the run is leaving",
            )
            code = self.build.execute(decisions, state, settings)
        finally:
            self.build.head_sha = originals[0]
            self.build.fetch_tarball, self.build.build_site = originals[1], originals[2]
            os.environ.clear()
            os.environ.update(originals[3])
            self.build._SETTINGS = None
        self.assertEqual(code, 0)
        self.assertTrue((site / "growing/main/index.html").is_file(), "no site at /growing/main/")
        self.assertTrue(
            (site / "growing/develop/index.html").is_file(), "no site at /growing/develop/"
        )
        self.assertFalse((site / "growing/index.html").exists(), "the root index survived")

    def test_a_settled_plan_asks_each_head_once(self) -> None:
        """The loop must not spend a conditional request per pass."""
        calls: list[tuple[str, str]] = []
        original = self.build.head_sha

        def counting(repo: str, ref: str, etag: str | None):
            calls.append((repo, ref))
            return "sha-" + ref, "etag-" + ref, "changed"

        self.build.head_sha = counting
        try:
            state = self.build.empty_state()
            decisions = self.build.plan_run(
                ["one", "two"], ("main", "develop"), state, False
            )
        finally:
            self.build.head_sha = original
        self.assertEqual(sorted(calls), [("one", "develop"), ("one", "main"),
                                         ("two", "develop"), ("two", "main")])
        self.assertEqual(len(decisions), 4)

    def test_a_repository_that_loses_a_branch_still_builds_the_survivor(self) -> None:
        """The end shape is smaller than today's, and it is the one that decides."""
        original = self.build.head_sha
        self.build.head_sha = lambda repo, ref, etag: ("sha-main", "etag-main", "changed")
        try:
            state = self.build.empty_state()
            state["refs"]["shrinking/develop"] = {"status": "absent"}
            state["refs"]["shrinking/main"] = {
                "status": "ok",
                "built_at": self.build.now_iso(),
                "sha": "sha-old",
                "etag": "etag-old",
                "digest": self.build.entry_digest("sha-old", "etag-old"),
                "path": "shrinking/main",
            }
            decisions = self.build.plan_run(
                ["shrinking"], ("main", "develop"), state, False
            )
        finally:
            self.build.head_sha = original
        self.assertEqual(
            {d.key: d.action for d in decisions},
            {"shrinking/main": "build", "shrinking/develop": "absent"},
        )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python3 hack/tests/test_docs_builder.py -k plan_run`
Expected: FAIL — `AttributeError: 'module' object has no attribute 'plan_run'`

- [ ] **Step 3: Implement `plan_run` and call it from `main`**

```python
def plan_run(
    repos: list[str],
    refs: tuple[str, ...],
    state: dict[str, Any],
    full: bool,
    retry_failed: bool = False,
    site_root: Path | None = None,
) -> list[Decision]:
```

Body: probe every `(repo, ref)` into `{(repo, ref): Head}` with `probe_head`; take `layout = layout_of(state, refs, site_root)`; then loop `for _ in range(len(refs) + 1)`: build `decisions` by `classify(heads[key], stored, full, retry_failed, layout)`, compute `planned = planned_layout(state, refs, decisions, site_root)`, and `return decisions` as soon as `planned == layout`; else `layout = planned`. After the loop, `return decisions` — monotone, so the last pass is the answer.

`collect_plan` keeps its body and gains a docstring line saying it answers against a layout it was given, and that a caller with no layout wants `plan_run`. In `main`, the call becomes:

```python
decisions = plan_run(
    repos, settings.refs, state, full, retry_failed, settings.site_root
)
```

- [ ] **Step 4: Run the suites**

Run: `python3 hack/tests/test_docs_builder.py`
Expected: `Ran 38 tests ... OK` (35 after Task 1, plus these three)

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`
Expected: the same one pre-existing `test_pi_script` failure as `origin/develop`, and nothing else.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/docs-site/files/build.py hack/tests/test_docs_builder.py
git commit -m "🐛 fix(docs-site): plan the run against the layout it ends in"
```

---

### Task 3: Record the trap where the next reader will hit it

**Files:**
- Modify: `cluster/helm/docs-site/files/build.py:1172-1186` (the served-layout comment block)
- Modify: `docs/runbooks/docs-site-first-run.md` (the verification section)

**Interfaces:**
- Consumes: nothing.
- Produces: nothing the code uses.

- [ ] **Step 1: Add the test that pins the docstring claim**

```python
    def test_the_layout_module_says_which_layout_a_caller_wants(self) -> None:
        """Three functions, two answers: the comment block is the map."""
        source = BUILDER.read_text(encoding="utf-8")
        self.assertIn("`plan_run`", source, "the map does not name the plan entry point")
        for name in ("layout_of", "planned_layout", "plan_run"):
            self.assertIn(name, source)
```

- [ ] **Step 2: Run it, then write the comment**

Run: `python3 hack/tests/test_docs_builder.py -k layout_module` → expect FAIL until the text is there.

Extend the "The served layout" block with one paragraph: the three functions, and which one each caller wants — `layout_of` renders the tree as it is (`write_index`), `planned_layout` is the shape `execute` publishes, `plan_run` is the plan, answered against the second. Name the defect and its card: `main` fed the plan from `layout_of`, so the run that added a branch skipped the branch it had and moved its site aside (`/tasks/1047`, 2026-12-01).

- [ ] **Step 3: Add the manual check to the runbook**

In `docs/runbooks/docs-site-first-run.md`, after the existing verification bullets, one line: after a repository gains its second branch, both `/<repo>/<branch>/` paths answer and `/<repo>/` answers 404 — a 403 or a page there is the stale root index card `/tasks/1040` prunes, and a 403 at the branch path is this card.

- [ ] **Step 4: Run the documentation checks**

Run: `hack/check-docs.sh --base origin/develop`
Expected: `0 broken links`, `0 problems`.

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/docs-site/files/build.py docs/runbooks/docs-site-first-run.md hack/tests/test_docs_builder.py
git commit -m "📝 docs(docs-site): name which layout each caller wants"
```
