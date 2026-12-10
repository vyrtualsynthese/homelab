# Reconcile the Pi-hole settings the parity check names — plan

**Card:** homelab #1499 (duplicate of #1492) · **Branch:** `feature/pihole-settings-reconcile` · **Date:** 2026-12-10
**Tech stack:** Python 3, `unittest`/`pytest`, bash, the live Pi-hole v6 API on `rbp0`/`rbp1`, `ansible` for the apply.

## What the change is

`hack/check_pihole_parity.py` now compares each panel with the rendered
`ansible/playbooks/templates/runners/pihole.settings`, and it answers 13 differences where both panels
agree with each other but not with git. Nine are the card's: two dead v5 names and seven settings a
panel edit left set in `pihole.toml` and in no file. Four are `webserver.port` and `webserver.acl`,
declared by `25871ca5`/`7548f71c` today and not yet in force, because FTL reads `FTLCONF_*` only at
container start and the containers have not restarted since 24 November.

The change makes the rendered file carry every value that can be carried, reverts the two values the
panel holds that are weaker than FTL's own default, corrects the check's misleading wording, records
the rule on the page, and then applies it to both hosts.

## Design, and one correction to the approved table

Approved on the card: declare the live values, revert the weak CSP. The per-setting evidence:

| leaf | live | v6 default | decision | why |
|---|---|---|---|---|
| `database.maxDBdays` | 30 | 91 | declare | replaces the dead `FTLCONF_MAXDBDAYS` |
| `database.network.expire` | 30 | 91 | declare | replaces the dead `FTLCONF_MAXNETAGE` |
| `dns.interface` | eth0 | "" | declare | `eth0` is the container's only LAN interface (measured) |
| `dns.reply.host.force4` | true | false | declare | keeps the answer the host has today |
| `files.macvendor` | /macvendor.db | /etc/pihole/macvendor.db | declare | `/macvendor.db` is the file that exists on the image and `/etc/pihole/macvendor.db` is **not** (measured with `docker exec`) |
| `dns.bogusPriv` | false | true | **revert** | see the correction below |
| `webserver.headers` | CSP `default-src 'self' 'unsafe-inline'` | strict `default-src 'none'; …` | **revert** | the live list is an old, weaker CSP, and `;` inside it cannot survive the `;`-delimited env array |
| `webserver.port`, `webserver.acl` | default / empty | — | already declared | the restart in Task 4 is what puts them in force |

**Correction to the approved table.** It proposed declaring `dns.bogusPriv=false` with the note that
reverting would send LAN reverse lookups to DNS4EU. That is exactly backwards. dnsmasq's
`bogus-priv` answers private reverse lookups locally **instead of forwarding them**; with it off and
only `192.168.1.0/24` in `dns.revServers`, PTR queries for `10.8.0.0/24` and `172.30.0.0/24` (the
VPN ranges) go to DNS4EU. The panel value is a privacy regression, so this plan reverts it to FTL's
default, like the CSP. Everything else in the table stands.

Why these can be declared at all: FTL reads `FTLCONF_*` at start for the whole config tree, and
`/api/config?detailed=true`'s `flags.env_var` is the *state* "an environment variable provides this
now" (FTL sets `FLAG_ENV_VAR` in `readEnvValue()`), not the capability "the environment cannot set
this". A newly declared line therefore shows `env_var=false` until the container restarts, which is
the same message today's port/acl lines print. That is the wording Task 2 corrects.

## Tasks

### Task 1: The rendered settings carry the five values

**Files:**
- Modify: `ansible/playbooks/templates/runners/pihole.settings:61-63`
- Test: `hack/tests/test_pi_script.py` (beside `test_the_shared_settings_keep_the_default_api_session_allowance`)

**Interfaces:**
- Consumes: nothing.
- Produces: the rendered file the parity check reads, and the lines Task 4 applies.

- [ ] **Step 1: Write the failing test** — one test asserting the five new lines are in the rendered
  settings and neither dead name is.
- [ ] **Step 2: Run it to watch it fail** —
  `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k declares_the_panel_settings`
  → FAIL on the first missing line.
- [ ] **Step 3: Write the five lines and their comments, delete the two dead lines.**
- [ ] **Step 4: Run the test to watch it pass** (same command → 1 passed), then the whole file.
- [ ] **Step 5: Commit** — `🐛 fix(pi): declare the settings the panels held and git did not`.

### Task 2: The check says what it means

**Files:**
- Modify: `hack/check_pihole_parity.py:251-302` (docstring and the `env_var` finding)
- Test: `hack/tests/test_pihole_parity.py:172-179`

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces: the message Task 4's first run prints before the restart, and names the state after it.

- [ ] **Step 1: Rewrite the failing test** — rename
  `test_a_rendered_key_the_environment_cannot_set_is_named` and assert the new text: the panel is
  not running with the variable yet, and the line takes effect at the next container start.
- [ ] **Step 2: Run it to watch it fail** — `... pytest -q hack/tests/test_pihole_parity.py` → FAIL on
  the old wording.
- [ ] **Step 3: Change the message and the two comments that state the old meaning.**
- [ ] **Step 4: Run the file to watch it pass.**
- [ ] **Step 5: Commit** — `🐛 fix(pihole): say that an env line applies at the next start`.

### Task 3: The page records the rule

**Files:**
- Modify: `ansible/pi/README.md` (the bullet list under "The two Pi-holes are one configuration")

**Interfaces:**
- Consumes: the five declared names from Task 1 and the two reverted ones from Task 4.
- Produces: the page a reflash reader follows.

- [ ] **Step 1: Add the bullets** — the five declarations with the `/macvendor.db` evidence; the two
  reverts, with why `webserver.headers` cannot be rendered (`;` is the array delimiter and its CSP
  contains it); one sentence that a declared setting is read-only in the panel from the next start.
- [ ] **Step 2: Run the docs check** — `bash hack/check-docs.sh --base origin/develop` → 0 problems.
- [ ] **Step 3: Commit** — `📝 docs(pi): record which Pi-hole settings the file owns`.

### Task 4: Apply and prove it

**Files:** none in the tree; this task runs against `rbp0`/`rbp1`.

**Interfaces:**
- Consumes: the committed `pihole.settings` from Task 1.
- Produces: the evidence the handover's Verification section quotes.

- [ ] **Step 1: Record the before state** — read the six leaves from `/api/config?detailed=true` on
  both panels.
- [ ] **Step 2: Revert the two** — `PATCH /api/config` with `webserver.headers` and `dns.bogusPriv`
  set to their `default`, then read both back: `modified=false`.
- [ ] **Step 3: Copy the tree to the hosts** — `ansible edge -b -m copy` (or `synchronize`) of
  `ansible/pi` and `ansible/playbooks/templates/runners` to `/home/ansible/hosts/`.
- [ ] **Step 4: Apply one host at a time** — `setup rbp1`, wait for DNS to answer, then `setup rbp0`;
  after each, `result:` from the parity check and a `dig @<host>`.
- [ ] **Step 5: Prove it** — the check prints `result: OK`; each declared leaf reports the declared
  value with `env_var=true`; `sudo ./hosts-pi.sh verify` on each host prints no difference.

## Not in this card

The two panels' `webserver.headers` history, the blocklist set, and the certificate-mismatch message
both panels still report (`pi.hole` in the leaf's SAN) — the last is its own card.

## Verification

- `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`
- `bash hack/check-docs.sh --base origin/develop`
- `PIHOLE_RBP0_API_KEY=… PIHOLE_RBP1_API_KEY=… python3 hack/check_pihole_parity.py` → `result: OK`
- `sudo ./hosts-pi.sh verify rbp0` and `rbp1` → no difference

## Risk

Task 4 restarts Pi-hole on both edges, one host at a time; the second resolver keeps the LAN
resolving meanwhile. `setup` is idempotent and also applies anything else pending from `develop`
since 24 November (the HTTPS-only panel change among it), which is the intended apply path, not a
side effect.
