# Compare Pi-hole panels with the rendered file, and include domains — plan

**Card:** homelab #864 · **Branch:** `feature/pihole-parity-file` · **Date:** 2026-12-10
**Tech stack:** Python 3, `urllib`, `pytest`, the live Pi-hole v6 API on `rbp0`/`rbp1`.

## What the change is

`hack/check_pihole_parity.py` compares the two panels with each other only. It never reads the
rendered `ansible/playbooks/templates/runners/pihole.settings` (so a setting both panels agree on but
git does not declare passes: `dns.bogusPriv` is `false` against FTL's default `true`), and it never
reads `/api/domains` (so the 14 deny regexes and the allow list the updater manages are unchecked).

The change compares each panel with the rendered file and adds `/api/domains` to the panel-to-panel
comparison.

## Design

- Read `/api/config?detailed=true`. Each leaf is `{value, default, modified, type, flags.env_var}`.
  That gives the typed value to compare, and `modified` to name a setting the file never declares.
- Parse `FTLCONF_` lines from the rendered file. Resolve each one against the detailed tree by
  matching config keys case-insensitively, joined by `_` (`misc_etc_dnsmasq_d` is one key, not three
  segments). Cast the rendered string to the leaf's `type`, then compare.
- Report: a rendered value that differs from the panel; a rendered key that resolves to no config
  key; a rendered key whose leaf has `env_var=false` (the environment cannot set it); a leaf that is
  `modified` but in no rendered line, secrets excluded by the existing markers.
- `/api/domains` is snapshotted as `(type, kind, domain, enabled)` and diffed per entry, so a missing
  or flipped entry names the domain rather than dumping both lists.
- Exit codes stay 0 clean, 1 differences, 2 a panel could not be read.

## Tasks

1. **Domains in the snapshot and the panel diff** — `read_panel` reads `/api/domains` too, `snapshot`
   carries the rows, `diff_panels` names each entry present on one side only (or with `enabled`
   flipped). Tests: a differing domain is named; identical panels stay clean; the URL list test gains
   `/api/domains` and `?detailed=true`.
2. **The rendered-file comparison** — `read_rendered_settings`, key resolution, per-type casting,
   `diff_rendered`. Tests: a matching file is clean; a mismatched value is named; `FTLCONF` with no
   config key is named; a `modified` leaf in no rendered line is named; a secret is not printed.
3. **Wire it into `main`** — compare rbp0 and rbp1 with the file, then the panels with each other;
   the clean line counts settings, blocklists and domains.
4. **Documentation** — update the check's module docstring, the `ansible/pi/README.md` bullet that
   describes it, and the paragraph in `docs/runbooks/pi-reflash.md`; run `hack/check-docs.sh`.
5. **Verification** — `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q
   hack/tests`, then the live check against both panels, and record what it names.

## Not in this card

Fixing the drift it finds (`dns.bogusPriv`, `database.maxDBdays`, `dns.interface`, …). The card's
deliverable is the check that names them; the operator decides which values the rendered file should
own.
