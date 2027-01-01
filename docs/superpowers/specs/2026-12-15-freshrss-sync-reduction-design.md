# Reduce `freshrss_sync.py` to OPML reconcile plus a selector pass — design

> Card: [#1643](https://vikunja.kub.internal/tasks/1643) · Branch: `feature/reduce-freshrss-sync` ·
> Kind: design record for this change.

## What was asked

`hack/freshrss_sync.py` is 1,209 lines. The card asks to reduce it to the two needs the FreshRSS
deployment actually has — replaying the OPML feed list onto the instance, and checking that the
CSS/XPath selectors still extract an article — and to replace the hand-rolled calls with
maintained libraries after a `solution-first` check.

The operator chose **guided reduction**: drop the unreachable web-form settings half, keep the five
commands (`apply`, `check`, `verify`, `state`, `drop`), and swap the hand-rolled parsing and API
client onto libraries.

Related card #1640 says to split `freshrss_sync.main` "when next touched, not as a standalone
rewrite". This change touches the whole file, so it folds the `main` split into the reduction and
records #1640 in the handover.

## Solution-first report

- **GReader API client:** `google-reader` 0.0.3 (MIT, <https://github.com/miniflux/google-reader>,
  pushed 2026-07-20) covers login, subscription list/edit, tokens and stream item reads. The
  criterion was FreshRSS coverage with an active release. `freshrss-api` 2.0.5 (AGPL-3.0,
  pushed 2025-12-15) was rejected because it speaks only the Fever API and reads items without
  editing subscriptions.
- **CSS selectors and HTML:** `soupsieve` 4.1.5 (MIT) with `beautifulsoup4` 4.15.0 (MIT) evaluate
  every selector FreshRSS accepts, replacing the hand-rolled tree and limited selector parser.
- **RSS/Atom:** `feedparser` 6.0.14 (BSD-2-Clause, <https://github.com/kurtmckee/feedparser>,
  maintained 2026-11-02) replaces the hand-rolled item and date extraction.
- **XPath item expressions:** `lxml` 6.1.3 (BSD-3-Clause, already installed on the workstation)
  evaluates the four XPath item expressions directly, removing the regex reader's "unchecked" gap.

## What goes, what stays

**Removed (~300 lines plus `bcrypt`):** `Form`, `_FormParser`, `form_with`, `settings_form`,
`_is_feed_route`, `settings_drift`, `cookied_transport`, `WebClient`, `NoFormLogin`,
`settings_wanted`, `settings_pass`, the `FRESHRSS_WEB_PASSWORD` path, and the tests that exist only
for the form login and form writer. The live instance is behind OIDC (`auth_type: http_auth`) and
serves no form login, so that half never runs there; `docs/news-feeds.md` already documents `drop`
plus FreshRSS's CLI `import-for-user.php` as the only way to change a per-feed setting.

**Replaced:** the hand-rolled `Client` becomes a thin `FreshRSS` wrapper over `google_reader.Client`;
`_newest`, `_items`, `_item_link`, `_article_url` become `feedparser` calls; `Node`, `Page`, `_walk`,
`SELECTOR`, `parse_selector`, `_matches`, `select_text` become BeautifulSoup + soupsieve;
`_linked_article`'s regex becomes `lxml.html.xpath`.

**Kept:** `Feed`, `normalize_url`, `distinct_key`, `parse_opml`, `Plan`, `plan`, `drop`, `state`,
the `verify` row/exit contract, all five CLI commands and their flags, and the FreshRSS-specific
plan rules (fragment handling, duplicate rows, stale labels, the instance release feed).

**Behaviour changes that follow from the cut:**

- `check` compares subscriptions and categories only. It cannot read selectors through the GReader
  API, and no web login remains; `verify` is the selector check.
- `verify` evaluates full CSS selectors (descendant, attribute, pseudo-class) and full XPath item
  expressions, so Anthropic's listing expression is checked instead of reporting `unchecked`. An
  invalid selector still reports `unsupported` and fails.
- `state` reads the newest stored item through `stream/items/ids` then `stream/items/contents` (two
  library calls) instead of one hand-built `stream/contents/feed/<url>` request.

## Interface and dependencies

The script carries PEP 723 inline metadata and is run with `uv run hack/freshrss_sync.py …`; the
four libraries are added to `hack/tests/requirements.txt` because the suite imports the module.
Docs commands change from `python3 hack/freshrss_sync.py` to `uv run hack/freshrss_sync.py`.

```python
# script dependencies: beautifulsoup4, feedparser, google-reader, lxml
class AuthError(Exception): ...
class FreshRSS:
    def __init__(self, base: str, user: str, password: str, session: object | None = None): ...
    def subscriptions(self) -> list[tuple[str, tuple[str, ...]]]: ...
    def subscribe(self, feed: Feed) -> None: ...
    def unsubscribe(self, url: str) -> None: ...
    def relabel(self, url: str, category: str, stale: str) -> None: ...
    def newest(self, url: str) -> tuple[str, str] | None: ...

def select_text(page: str, selector: str) -> int: ...
def _linked_article(page: str, feed: Feed) -> str: ...
def verify(feeds: Sequence[Feed], transport: Callable[..., tuple[int, str]] = http) -> list[Row]: ...
```

`FreshRSS` accepts a requests-compatible session so tests inject a fake session instead of a
transport; `verify` keeps its injectable HTTP transport.

## Documentation

- `docs/news-feeds.md`: commands use `uv run`; remove the web-login/bcrypt/settings-form prose;
  `check` only checks subscriptions and categories; `verify` understands full CSS and XPath;
  settings reach the instance through `drop` + CLI OPML import; re-date the banner.
- `cluster/helm/news/freshrss/README.md`: the two replay commands use `uv run`.
- `docs/superpowers/plans/2026-12-15-freshrss-sync-reduction.md` is not in the nav.

## Verification

- `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_freshrss_sync.py`
- `bash hack/check-all.sh` (or the documentation and chart checks it runs) on the rebased tree.
- Read-only live `uv run hack/freshrss_sync.py check` and `verify` against the instance to confirm
  the same 14 feeds and the same selector outcomes, with Anthropic now checked.
