# Reduce freshrss_sync.py Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut `hack/freshrss_sync.py` from 1,209 lines to OPML reconcile plus a selector pass, using maintained libraries for the GReader client, feed parsing, CSS selectors and XPath.

**Architecture:** Keep the five commands and the FreshRSS-specific diff rules. Replace the hand-rolled GReader client with a thin `FreshRSS` wrapper over `google_reader.Client`; replace RSS/Atom parsing with `feedparser`, HTML/CSS with BeautifulSoup + soupsieve, and XPath item links with `lxml.html.xpath`. Delete the OIDC-unreachable web-form settings half and run the script through `uv` inline metadata.

**Tech Stack:** Python 3.12, `google-reader` 0.0.3, `feedparser` 6.0.14, `beautifulsoup4` 4.15.0, `soupsieve` 4.1.5, `lxml` 6.1.3, `uv`, `unittest` via pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-freshrss-sync-reduction-design.md`

## Global Constraints

- Run the script with `uv run hack/freshrss_sync.py …`; add the four libraries to `hack/tests/requirements.txt` and to PEP 723 inline metadata in `hack/freshrss_sync.py`.
- Keep every commit on `feature/reduce-freshrss-sync`, with a gitmoji prefix (`♻️`, `🐛`, `🚀`, `📝`).
- Preserve the exit-code contract: 0 clean, 1 drift/failed feed, 2 missing or refused credentials.
- Preserve the FreshRSS diff rules: trailing-slash/fragment normalization, duplicate rows, stale-label cleanup, instance release feed excluded, XPath feeds skipped by API subscribe.
- No `FRESHRSS_WEB_PASSWORD`, no `bcrypt`, no web-form login in the final script or tests.
- Documentation commands in `docs/news-feeds.md` and `cluster/helm/news/freshrss/README.md` use `uv run`.

## Review Focus

- A feed answers malformed XML or valid XML with zero items: `verify` must report `NOT-XML` or `EMPTY` and never raise.
- A CSS selector is invalid syntax versus a valid descendant/attribute selector: invalid reports `unsupported` and fails; valid extracts text; script/style text is excluded.
- An XPath item expression uses attribute predicates, returns no node, or the listing page cannot be parsed: resolve it, report `unchecked`, or return empty, never raise.
- FreshRSS answers 500 for a duplicate subscribe or an unrelated edit failure: an existing feed in the wanted category is a success; a genuine failure is reported and the remaining feeds are still processed.
- Feed entries have oldest-first dates or no dates: the newest-dated entry is checked; with no dates the first linked entry is used; `state` formats UTC.

---

### Task 1: Dependencies and library-backed selector/feed verification

**Files:**
- Modify: `hack/freshrss_sync.py` (top metadata/imports, remove `Node`/`Page`/`_walk`/`SELECTOR`/`parse_selector`/`_matches`, `_newest`/`_items`/`_item_link`/`_article_url`, `_linked_article`, `verify`)
- Modify: `hack/tests/test_freshrss_sync.py` (`SelectorTests`, verify tests)
- Modify: `hack/tests/requirements.txt`

**Interfaces:**
- Consumes: `Feed`, `Row`, `_setting`, `normalize_url` already in the file.
- Produces:
  - `select_text(page: str, selector: str) -> int` — BeautifulSoup + soupsieve; raises `ValueError` on invalid selector syntax.
  - `_linked_article(page: str, feed: Feed) -> str` — `lxml.html.xpath`; returns an absolute URL or `""`.
  - `_entry_date(entry) -> datetime.datetime | None` — `published_parsed` or `updated_parsed` as UTC datetime.
  - `verify(feeds: Sequence[Feed], transport=http) -> list[Row]` — unchanged row shape; parses with `feedparser`.
  - `_fetch_feed(body: str) -> tuple[int, str, str]` — returns `(items, last, article)`.

- [ ] **Step 1: Add dependency plumbing**

Add to `hack/tests/requirements.txt`:
```text
beautifulsoup4
feedparser
google-reader
lxml
```
Add the PEP 723 block immediately after the module docstring in `hack/freshrss_sync.py`:
```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["beautifulsoup4", "feedparser", "google-reader", "lxml"]
# ///
```
Import `BeautifulSoup`, `feedparser`, `soupsieve`, and `from lxml import html as lxml_html`.

- [ ] **Step 2: Write failing tests for selectors and feed parsing**

In `SelectorTests`, replace the descendant-selector refusal test and add:
```python
def test_a_descendant_selector_matches_through_the_document(self):
    self.assertEqual(
        mod.select_text("<main><article>hi</article></main>", "main article"), 2)

def test_an_attribute_selector_is_supported(self):
    self.assertEqual(
        mod.select_text('<a data-row="1">hello</a>', 'a[data-row="1"]'), 5)

def test_an_invalid_selector_raises_value_error(self):
    with self.assertRaises(ValueError):
        mod.select_text("<main></main>", "main[")
```
In the verify tests:
- Replace `test_verify_reports_a_selector_it_cannot_evaluate` selector with `"main["` and expect `"sel main[ unsupported"`, `bad=True`.
- Replace `test_an_item_expression_richer_than_container_and_exclusion_is_still_refused` with a test asserting `mod._linked_article` on Anthropic's expression returns `"https://www.anthropic.com/news/real"`.
- Add:
```python
def test_verify_reports_malformed_xml_as_not_xml(self):
    def transport(method, url, headers=None, data=None):
        return 200, "not xml at all"
    rows = mod.verify([mod.Feed(category="Dev", title="Broken", url="https://a.test/feed")], transport)
    self.assertEqual(rows, [("NOT-XML", "Broken", 0, "", "", True)])

def test_verify_reports_a_valid_feed_with_no_items_as_empty(self):
    empty = '<?xml version="1.0"?><rss><channel><title>t</title></channel></rss>'
    def transport(method, url, headers=None, data=None):
        return 200, empty
    rows = mod.verify([mod.Feed(category="Dev", title="Empty", url="https://a.test/feed")], transport)
    self.assertEqual(rows, [("EMPTY", "Empty", 0, "", "", True)])

def test_verify_uses_the_first_linked_entry_when_no_entry_has_a_date(self):
    rss = ('<?xml version="1.0"?><rss><channel><title>t</title>'
           '<item><title>a</title><link>https://a.test/one</link></item>'
           '<item><title>b</title><link>https://a.test/two</link></item></channel></rss>')
    feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                    settings=(("path_entries", "article"),))
    fetched = []
    def transport(method, url, headers=None, data=None):
        fetched.append(url)
        return (200, rss) if url == feed.url else (200, ARTICLE)
    mod.verify([feed], transport)
    self.assertEqual(fetched, [feed.url, "https://a.test/one"])
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py -k "selector or verify or linked_article"`
Expected: FAIL on the new descendant/attribute/invalid-selector, Anthropic, NOT-XML, EMPTY and undated-entry cases.

- [ ] **Step 4: Implement the library-backed functions**

- `select_text`: parse with `BeautifulSoup(page, "html.parser")`, decompose every `script` and `style` tag, call `soup.select_one(selector)` catching `soupsieve.SelectorSyntaxError` and re-raising `ValueError(selector)`, return `len(" ".join(node.get_text(" ").split()))` or `0`.
- `_linked_article`: return `""` when the expression is empty or `xPathItemUri` is not in `("", "@href")`; parse with `lxml_html.fromstring(page)` inside `try/except (lxml.etree.ParserError, ValueError)`, evaluate `tree.xpath(expression)`, take the first node's `get("href")` (or string result), and `urllib.parse.urljoin(feed.url, href)`.
- `feedparser`: in `verify`, run `parsed = feedparser.parse(body)`; `NOT-XML` when `parsed.bozo and not parsed.entries`; `EMPTY` when `not parsed.entries`; `items = len(parsed.entries)`; compute `last` from the maximum of `_entry_date(entry)` formatted `%Y-%m-%d`; compute `article` as the `link` of the newest-dated entry, or the first entry with a `link` when no entry has a date.
- Remove the now-unused hand-rolled parser names (`Node`, `Page`, `_walk`, `SELECTOR`, `parse_selector`, `_matches`, `_newest`, `_items`, `_item_link`, `_article_url`, `IGNORED_TEXT`, `VOID_ELEMENTS`).

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py -k "selector or verify or linked_article"`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add hack/freshrss_sync.py hack/tests/test_freshrss_sync.py hack/tests/requirements.txt
git commit -m "♻️ refactor(freshrss): verify selectors with soupsieve and feeds with feedparser"
```

---

### Task 2: Replace the hand-rolled GReader client with google-reader

**Files:**
- Modify: `hack/freshrss_sync.py` (`Client` -> `FreshRSS`, `state`, `drop`, `main` wiring)
- Modify: `hack/tests/test_freshrss_sync.py` (`FakeTransport` -> `FakeSession`, `ClientTests`, `StateTests`, `CliTests`)

**Interfaces:**
- Consumes: `Feed`, `normalize_url`, `AuthError` (keep as the script's exception).
- Produces:
  - `class FreshRSS(base: str, user: str, password: str, session: object | None = None)` with `subscriptions() -> list[tuple[str, tuple[str, ...]]]`, `subscribe(feed: Feed) -> None`, `unsubscribe(url: str) -> None`, `relabel(url: str, category: str, stale: str) -> None`, `newest(url: str) -> tuple[str, str] | None`.
  - `drop(urls: Sequence[str], client: FreshRSS) -> tuple[tuple[str, tuple[str, ...]], ...]`
  - `state(feeds: Sequence[Feed], client: FreshRSS) -> list[tuple[str, Feed, str]]`
  - `main(argv=None, transport=http, env=None, session=None) -> int` — `session` is injected into `FreshRSS`; `transport` remains for `verify` only.

- [ ] **Step 1: Write the failing wrapper tests**

Replace `FakeTransport` with a requests-compatible `FakeSession` recording `(method, url, headers, data)` and returning a response object with `status_code`, `text`, `json()`. It serves FreshRSS paths under `/api/greader.php/accounts/ClientLogin`, `/api/greader.php/reader/api/0/token`, `/subscription/list`, `/subscription/edit`, `/stream/items/ids`, `/stream/items/contents`; category entries include `{"id": "user/-/label/<label>", "label": <label>}`. Keep `subs` as `(url, title, labels_or_str)` and `refuse` as a set of URLs.

Add/replace `ClientTests` with:
```python
def test_login_posts_credentials_and_keeps_the_auth_token(self):
    s = FakeSession()
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    self.assertEqual(c.subscriptions(), [])
    login = [call for call in s.calls if call[1].endswith("/accounts/ClientLogin")][0]
    self.assertEqual(login[0], "POST")
    self.assertEqual(login[3], {"Email": "u", "Passwd": "p"})

def test_a_refused_login_raises_auth_error(self):
    s = FakeSession(login_body="Error=BadAuthentication\n")
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    with self.assertRaises(mod.AuthError):
        c.subscriptions()

def test_subscriptions_return_url_and_every_label(self):
    s = FakeSession(subs=[("https://a.test/feed", "A", ("Ancien", "Dev")),
                          ("https://b.test/feed", "B", (None,))])
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    self.assertEqual(c.subscriptions(), [("https://a.test/feed", ("Ancien", "Dev")),
                                         ("https://b.test/feed", ("Uncategorized",))])

def test_subscribe_sends_feed_label_and_write_token(self):
    s = FakeSession()
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    c.subscribe(mod.Feed(category="Boutiques", title="ROG",
                         url="https://riseofgunpla.com/feed?post_type=product"))
    edit = [call for call in s.calls if "/subscription/edit" in call[1]][-1]
    self.assertEqual(edit[3]["ac"], "subscribe")
    self.assertEqual(edit[3]["s"], "feed/https://riseofgunpla.com/feed?post_type=product")
    self.assertEqual(edit[3]["a"], "user/-/label/Boutiques")
    self.assertEqual(edit[3]["T"], "TOK")

def test_subscribing_a_held_feed_tolerates_the_500_and_moves_a_other_category(self):
    s = FakeSession(subs=[("https://a.test/feed", "A", "Dev")])
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    c.subscribe(mod.Feed(category="Jeux", title="A", url="https://a.test/feed"))
    edits = [call for call in s.calls if "/subscription/edit" in call[1]]
    self.assertEqual(edits[-1][3]["ac"], "edit")
    self.assertEqual(s.subs[0][2], ("Jeux",))

def test_a_held_feed_already_in_its_category_is_not_edited(self):
    s = FakeSession(subs=[("https://a.test/feed", "A", ("Ancien", "Dev"))])
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    c.subscribe(mod.Feed(category="Dev", title="A", url="https://a.test/feed"))
    self.assertFalse([call for call in s.calls if "/subscription/edit" in call[1]])

def test_a_feed_that_stays_absent_raises_runtime_error(self):
    s = FakeSession(edit_status=500)
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    with self.assertRaises(RuntimeError):
        c.subscribe(mod.Feed(category="Dev", title="B", url="https://b.test/feed"))

def test_relabel_drops_the_stale_label_and_adds_the_wanted_one(self):
    s = FakeSession(subs=[("https://a.test/feed#force_feed", "A", ("Ancien", "Dev"))])
    c = mod.FreshRSS("https://x.test", "u", "p", session=s)
    c.relabel("https://a.test/feed#force_feed", "Dev", "Ancien")
    edit = [call for call in s.calls if "/subscription/edit" in call[1]][-1]
    self.assertEqual(edit[3]["a"], "user/-/label/Dev")
    self.assertEqual(edit[3]["r"], "user/-/label/Ancien")
```
Adapt `StateTests` to `FreshRSS(..., session=FakeSession(...))` and `main(..., session=s, env=ENV)`; keep the same assertions (newest item wins, not subscribed asks no stream endpoint, state only contacts the instance, exit 0 on `never`).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py -k "FreshRSS or ClientTests or StateTests"`
Expected: FAIL because `FreshRSS` and `FakeSession` support do not exist yet.

- [ ] **Step 3: Implement `FreshRSS` over `google_reader.Client`**

- Constructor: `self._client = google_reader.Client(base.rstrip("/") + API, session=session, user_agent=USER_AGENT)`; lazy `_login()` calls `self._client.login(user, password)` once, translating `google_reader.AuthenticationError` to `AuthError`; `_token()` calls `get_token` once; wrap `google_reader.ClientError` as `RuntimeError(str(error))`.
- `subscriptions()`: map each `Subscription` to `(sub.url or sub.id.removeprefix("feed/"), tuple(cat.label or "Uncategorized" for cat in sub.categories) or ("Uncategorized",))`.
- `subscribe(feed)`: call `edit_subscription(auth, token, "feed/" + feed.url, "subscribe", add_label_id="user/-/label/" + feed.category)`; on `ClientError` re-read `subscriptions()`: return if the feed already carries the category, call `action="edit"` with the category if held under another label, else re-raise `RuntimeError`.
- `unsubscribe(url)`: `edit_subscription(..., "feed/" + url, "unsubscribe")`.
- `relabel(url, category, stale)`: `edit_subscription(..., "feed/" + url, "edit", remove_label_id="user/-/label/" + stale, add_label_id="user/-/label/" + category)`.
- `newest(url)`: `get_stream_items_ids(auth, "feed/" + url, limit=25)`; return `None` when `item_refs` is empty; else `get_stream_items_contents(auth, token, [ref.id for ref in refs])`, pick the item with the largest integer `crawl_time_msec` that is nonzero, and return `(datetime.fromtimestamp(ms/1000, UTC).strftime("%Y-%m-%dT%H:%MZ"), item.title)`.
- Replace `Client(` construction in `main`/`state`/`drop` with `FreshRSS`; add `session=None` to `main` and remove the client `transport` argument.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py -k "FreshRSS or ClientTests or StateTests or CliTests"`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add hack/freshrss_sync.py hack/tests/test_freshrss_sync.py
git commit -m "♻️ refactor(freshrss): use google-reader for the GReader API calls"
```

---

### Task 3: Delete the web-form settings half and split `main`

Addresses related card #1640 by extracting the command helpers from `main` while the file is
already being reduced.

**Files:**
- Modify: `hack/freshrss_sync.py` (remove form/web classes and `settings_pass`; split `main`; update `USAGE`)
- Modify: `hack/tests/test_freshrss_sync.py` (delete form/web/settings tests and bcrypt import)

**Interfaces:**
- Consumes: `FreshRSS`, `plan`, `verify`, `state`, `drop`, `parse_opml`.
- Produces:
  - `run_verify(feeds, transport) -> int`
  - `run_state(feeds, client, out=print) -> int`
  - `run_drop(addresses, client) -> int`
  - `run_reconcile(command, flags, feeds, diff, client, out=print, err=print) -> int`
  - `main(argv=None, transport=http, env=None, session=None) -> int` — no `web_transport`.

- [ ] **Step 1: Write failing tests for the reduced command surface**

Add:
```python
def test_check_never_asks_for_a_web_password(self):
    feeds = mod.parse_opml(OPML_PATH.read_text())
    s = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds])
    env = {"FRESHRSS_USER": "u", "FRESHRSS_API_PASSWORD": "p"}
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = mod.main(["check"], session=s, env=env)
    self.assertEqual(code, 0)
    self.assertNotIn("FRESHRSS_WEB_PASSWORD", out.getvalue())
    self.assertNotIn("settings:", out.getvalue())

def test_usage_lists_no_web_password(self):
    self.assertNotIn("FRESHRSS_WEB_PASSWORD", mod.USAGE)
    self.assertIn("verify", mod.USAGE)
```
Delete `FormTests`, `DriftTests`, `TransportTests`, `WebWriteTests`, `FakeWeb`, `WebLoginTests`,
`SettingsCliTests`, `settings_page`, the optional `bcrypt` import, and every test parameter
`transport=` on client/CLI tests that do not run `verify`; convert those to `session=FakeSession(...)`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py -k "web_password or usage"`
Expected: FAIL on `FRESHRSS_WEB_PASSWORD` and `settings:` still present.

- [ ] **Step 3: Implement the cut and the `main` split**

- Delete `Form`, `_FormParser`, `form_with`, `settings_form`, `_is_feed_route`, `settings_drift`,
  `cookied_transport`, `WebClient`, `NoFormLogin`, `settings_wanted`, `KIND_HTML_XPATH`, and
  `settings_pass`.
- Keep `SETTING_FIELDS` as it is: `parse_opml` stores `path_entries`/`xPathItem*` from it, and
  `_setting` maps the OPML attribute names to those fields for `verify`.
- `USAGE`: update `apply` to say it subscribes the listed feeds and clears a stale label, without
  selector setting; remove the `FRESHRSS_WEB_PASSWORD` paragraph and state that per-feed settings
  arrive through OPML import.
- `run_verify`: print rows, return `1 if any row.bad else 0`.
- `run_state`: perform `state(feeds, client)`, print rows, map `AuthError`/`(RuntimeError, OSError)` to exit 2.
- `run_drop`: require at least one address, print removed rows and the import hint, exit 2 on usage.
- `run_reconcile`: print the plan summary, XPath OPML-import note, handle `check`, `--dry-run`,
  subscribe non-XPath feeds, clean stale labels, `--prune`, and return 1 on failure else 0. No
  settings pass call in any branch.
- `main`: argument/env validation, `verify` before credentials, `state`, `drop`, then plan +
  `run_reconcile`.

- [ ] **Step 4: Run the full FresRSS test file**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py`
Expected: PASS; `wc -l hack/freshrss_sync.py` is under 550 lines.

- [ ] **Step 5: Commit**

```bash
git add hack/freshrss_sync.py hack/tests/test_freshrss_sync.py
git commit -m "♻️ refactor(freshrss): drop the unreachable web-form settings path"
```

---

### Task 4: Documentation and end-to-end verification

**Files:**
- Modify: `docs/news-feeds.md` (commands, settings/login sections, `check`/`verify` behaviour, banner date)
- Modify: `cluster/helm/news/freshrss/README.md` (two replay commands)

**Interfaces:**
- Consumes: final CLI behaviour from Tasks 1–3.
- Produces: documentation matching the reduced script.

- [ ] **Step 1: Update `docs/news-feeds.md`**

- Banner: `**Verified** 2026-12-15`.
- Command block lines 27–32: `uv run hack/freshrss_sync.py …`.
- Remove `python3 hack/freshrss_sync.py` from every example, including `drop`.
- Rewrite the settings paragraphs (lines 40–47, 183–201, 313–332) to say: the script has no web
  login; `check` compares subscriptions and categories only; selectors reach the instance through
  `drop` + FreshRSS CLI OPML import; `verify` fetches the newest article and evaluates the selector.
- Update the XPath note (lines 228–239): `verify` now evaluates full XPath item expressions,
  including Anthropic's `<li>` attribute predicate, and full CSS selectors through soupsieve;
  invalid selectors still report `unsupported`.
- Remove `pip install bcrypt` and `FRESHRSS_WEB_PASSWORD` prose; keep the OIDC explanation only as
  far as why settings go through import.
- Keep the 11-feed selector table and observed counts; note Anthropic is now checked by `verify`.

- [ ] **Step 2: Update the chart README**

Change `python3 hack/freshrss_sync.py apply --prune` (line 168) and
`python3 hack/freshrss_sync.py apply` (line 193) to `uv run hack/freshrss_sync.py …`.

- [ ] **Step 3: Run the documentation checks**

Run: `git add docs/news-feeds.md cluster/helm/news/freshrss/README.md && bash hack/check-docs.sh`
Expected: no documentation problem.

- [ ] **Step 4: Run the full local gates**

Run:
```bash
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
bash hack/check-all.sh
```
Expected: zero failures.

- [ ] **Step 5: Smoke the live read-only commands**

With `~/.config/secrets/homelab.env` sourced:
```bash
uv run hack/freshrss_sync.py check
uv run hack/freshrss_sync.py verify
```
Expected: `check` exits 0 with 14 unchanged (or reports the same drift if any); `verify` prints a
line per feed and Anthropic now says `sel article <n> chars` rather than `unchecked`.

- [ ] **Step 6: Commit**

```bash
git add docs/news-feeds.md cluster/helm/news/freshrss/README.md
git commit -m "📝 docs(freshrss): document the reduced sync and selector pass"
```
