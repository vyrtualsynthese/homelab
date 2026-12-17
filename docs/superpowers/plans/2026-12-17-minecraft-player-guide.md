# Minecraft Player Guide and Onboarding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the dead `/trigger aide` chat links, teach new players the first ten minutes on the server, publish the complete player reference in-game and on `ashuvidz.com/minecraft/`, and enable normal travel between the lobby and the farm.

**Architecture:** Tasks 1–3 run in `vyrtualsynthese/homelab` and own the generated guide datapack, LuckPerms travel permissions and internal docs. Tasks 4–5 run in `vyrtualsynthese/ashuvidz-website` and add French-only static pages under `/minecraft/` using the existing stylesheet and checker. The two repositories share wording and commands by hand; the design spec is the agreement.

**Tech Stack:** Python stdlib generator `hack/minecraft_automation.py`, Paper 26.3 datapack functions, LuckPerms and Multiverse-Core 5.8.3 permissions, static HTML/CSS, Python stdlib site checker.

**Spec:** `docs/superpowers/specs/2026-12-17-minecraft-player-guide-design.md` (in `homelab`)

## Global Constraints

- Tasks 1–3 run in `homelab`, branch from `origin/develop`; Tasks 4–5 run in `ashuvidz-website`, branch from `origin/develop` and release through `develop` → `main` as that repository requires.
- Every player-facing word in-game and on the website is French. The Minecraft website pages are French-only (no `/en/` twins and no `hreflang` alternates), like `minecraft/index.html`.
- `ashuvidz.com` stays static HTML/CSS on the existing nginx chart: no CMS, no new subdomain, no build step, no new JavaScript, no new colours or design tokens. Reuse `assets/site.css`, the existing inner-page layout and the existing fonts. Run the `modern-web-guidance` lookup and the `site-design` skill before writing markup or CSS, and do the browser pass in `docs/agent/front-end-work.md` before calling a website task done.
- `cluster/helm/minecraft/minecraft-server/automation/guide.yml` is the only source of the in-game guide. Edit it, then run `python3 hack/minecraft_automation.py render`; never edit the generated `config/datapacks/guide/**` files by hand.
- Generated `tellraw` components use the Minecraft 26.x shape: `click_event` and `hover_event` (never `clickEvent` / `hoverEvent`), `run_command` and `suggest_command` use `command`, and `show_text` uses `value`.
- In-game menu and return buttons run `/trigger aide set <n>` directly. Gameplay commands in guide lines use click-to-fill (`suggest_command`) so a player reads the command before pressing Enter and nothing dangerous runs on a click.
- Never grant `multiverse.access.world`, `multiverse.access.*`, `multiverse.teleport.self.w.world` or any `multiverse.*` wildcard. The primary world `world` stays console-only for the operator.
- A click in the actual 26.3 client is the proof of the chat link fix; generated JSON alone is not the proof.

## Review Focus

- The generated menu and return buttons are still rejected or inert in a real Minecraft 26.3 client when either event key uses the old camelCase/`contents` shape; tests must reject every old key and the live check must click one page button.
- A command line meant to teach (`/mvtp farm_s1`, `/town new`, `/plot claim`, `/mb send package`) must fill the chat box without executing; only navigation and the return button may use `run_command`.
- A regular role still cannot move between `community` and `farm_s1` when `enforce-access` is on, when the finer teleport permission is required, or when a role lacks the base or per-world node; the bootstrap test pins the nodes and the live probe uses a real player role.
- A French-only website page breaks the checker if it adds hreflang links, omits the sitemap, or breaks an internal link; both new pages must pass `scripts/check_site.py`.
- A young or inexperienced player can follow the steps with only the keyboard and mouse: chat is opened with `T`, every step shows the exact command and what should appear.

---

### Task 1: Enable playable travel between the lobby and the farm

**Repository:** `homelab`

**Files:**
- Modify: `cluster/helm/minecraft/minecraft-server/bootstrap/luckperms.txt`
- Modify: `hack/tests/test_minecraft_automation.py`
- Modify: `cluster/helm/minecraft/minecraft-server/README.md`
- Modify: `docs/how-it-works/minecraft.md`

**Interfaces:**
- Produces: `/mvtp farm_s1` from a lobby world and `/mvtp community` from the farm work for every playable role (`viewer`, `vip`, `friend`, `moderator`, `admin`) through base `multiverse.teleport.self.w` plus finer nodes `multiverse.teleport.self.w.community` and `multiverse.teleport.self.w.farm_s1`.
- Produces: the rule that `/mvtp world` stays refused because `multiverse.access.world` remains denied.

- [ ] **Step 1: Write the failing bootstrap test**

In `hack/tests/test_minecraft_automation.py`, extend the bootstrap test so it reads `list(ops.bootstrap_commands(CHART))` and asserts for every group in `("viewer", "vip", "friend", "moderator", "admin")`:
- `f"lp group {group} permission set multiverse.teleport.self.w true"` is present,
- `f"lp group {group} permission set multiverse.teleport.self.w.community true"` is present,
- `f"lp group {group} permission set multiverse.teleport.self.w.farm_s1 true"` is present,
- no command grants `multiverse.access.world true`, `multiverse.access.*`, `multiverse.teleport.self.w.world true` or any `multiverse.*` wildcard.

- [ ] **Step 2: Run the test to see it fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py -k bootstrap`
Expected: FAIL because the generated commands contain none of the `multiverse.teleport.self.w` grants.

- [ ] **Step 3: Add the grants to the LuckPerms source**

Under the existing `# Multiverse world access` block in `bootstrap/luckperms.txt`, after the access lines, add a commented block for each of the five playable groups with the base and the two finer permissions. Keep `multiverse.access.world false` for all five groups and `default`. Do not add teleport permissions for `default`.

- [ ] **Step 4: Run the bootstrap test and chart tests**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py hack/tests/test_minecraft_chart.py`
Expected: PASS.

- [ ] **Step 5: Update the permission notes**

In `cluster/helm/minecraft/minecraft-server/README.md` and `docs/how-it-works/minecraft.md`, update the Multiverse/LuckPerms paragraphs to name the travel command `/mvtp farm_s1` / `/mvtp community`, the base and finer permission nodes, and the rule that `/mvtp world` must stay refused. Keep the existing primary-world warning intact. Run `bash hack/check-docs.sh` and expect exit 0.

- [ ] **Step 6: Commit**

```bash
git add cluster/helm/minecraft/minecraft-server/bootstrap/luckperms.txt \
  hack/tests/test_minecraft_automation.py \
  cluster/helm/minecraft/minecraft-server/README.md \
  docs/how-it-works/minecraft.md
git commit -m "🔒 feat(minecraft): allow playable world travel without opening world"
```

---

### Task 2: Fix the 26.x tellraw format and support click-to-fill lines

**Repository:** `homelab`

**Files:**
- Modify: `hack/minecraft_automation.py`
- Modify: `hack/tests/test_minecraft_automation.py`

**Interfaces:**
- `_button_component(label: str, page_number: int, hover: str) -> dict[str, Any]` returns a component with `click_event: {"action": "run_command", "command": f"/trigger aide set {page_number}"}` and `hover_event: {"action": "show_text", "value": hover}`.
- Each entry in a `guide.yml` page's `lines` list is either a string (plain white line) or a mapping `{"text": str, "command": str}` (white line with `click_event: {"action": "suggest_command", "command": command}` and a French hover tooltip).
- `_render_guide_files(guide_doc)` emits those shapes for every generated page and menu/return button.

- [ ] **Step 1: Write the failing format tests**

In `hack/tests/test_minecraft_automation.py`, update `test_guide_datapack_has_chat_pages_and_trigger` so it asserts the generated menu contains `"click_event"` with `"action":"run_command"` and `"command":"/trigger aide set 2"`, and contains `"hover_event"` with `"value":"Ouvrir cette page"`. Assert none of `"clickEvent"`, `"hoverEvent"` or `"contents"` appears in any generated `*.mcfunction` file.

Add a test that renders a small guide document whose second page has a line `{"text": "Aller à la ferme : /mvtp farm_s1", "command": "/mvtp farm_s1"}`; assert `page_<id>.mcfunction` contains `"action":"suggest_command"`, `"command":"/mvtp farm_s1"` and does not use `"run_command"` for that line.

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py -k guide`
Expected: FAIL on the snake_case keys and the missing `suggest_command` line.

- [ ] **Step 3: Implement the component change**

Update `_button_component` in `hack/minecraft_automation.py` to emit `click_event` (`run_command`, `command`) and `hover_event` (`show_text`, `value`). Add a small helper that turns a string line or the mapping shape into components; in `_render_guide_files`, use it for page lines instead of always calling `_text_component(str(line), "white")`. Use the hover tooltip `Remplir la commande` for click-to-fill lines.

- [ ] **Step 4: Run the guide tests and regenerate the datapack**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py -k guide`
Expected: PASS.
Run: `python3 hack/minecraft_automation.py render`
Run: `python3 hack/minecraft_automation.py check`
Expected: both exit 0.

- [ ] **Step 5: Commit**

```bash
git add hack/minecraft_automation.py hack/tests/test_minecraft_automation.py \
  cluster/helm/minecraft/minecraft-server/config/datapacks/guide
git commit -m "🐛 fix(minecraft): emit 26.x click_event and hover_event guide components"
```

---

### Task 3: Add Premiers pas, expand the guide pages and update the internal docs

**Repository:** `homelab`

**Files:**
- Modify: `cluster/helm/minecraft/minecraft-server/automation/guide.yml`
- Modify: `hack/minecraft_automation.py` (only the generated guide README wording if needed)
- Modify: `hack/tests/test_minecraft_automation.py`
- Modify: `cluster/helm/minecraft/minecraft-server/README.md`
- Modify: `docs/how-it-works/minecraft-onboarding.md`
- Modify: `docs/how-it-works/minecraft.md`
- Regenerate: `cluster/helm/minecraft/minecraft-server/config/datapacks/guide/**`

**Interfaces:**
- Consumes: the `click_event` / `hover_event` renderer and `{"text", "command"}` line shape from Task 2; the `/mvtp farm_s1` and `/mvtp community` commands from Task 1.
- Produces: page id `premiers_pas` as the first button after `menu`, titled `Premiers pas`, with the seven numbered steps; expanded `commandes`, `claims`, `mondes` and `connexion` pages.

- [ ] **Step 1: Write the failing content assertions**

In `hack/tests/test_minecraft_automation.py`, add assertions that generated files include `page_premiers_pas.mcfunction`, the menu lists `Premiers pas` before `Connexion`, and the generated pages contain these player-visible exact commands as text: `/trigger aide`, `/mvtp farm_s1`, `/mvtp community`, `/town new`, `/plot claim`, `/mb send package`, `/mb open`, `/helpop`. Also assert the generated `join.mcfunction` welcome names `Premiers pas` and `/trigger aide`.

- [ ] **Step 2: Run the test to see it fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py -k guide`
Expected: FAIL because `page_premiers_pas.mcfunction` does not exist and the commands are missing.

- [ ] **Step 3: Rewrite `guide.yml` content**

Set `welcome` to a French line that names `/trigger aide` and `Premiers pas`. Insert the `premiers_pas` page immediately after `menu`, titled `Premiers pas`, with seven compact chat lines matching the seven steps in the design:

1. Se connecter (adresse, port, compte Microsoft, touche `T` pour le chat, `/trigger aide` pour rouvrir le guide).
2. Comprendre le lobby `Communauté` (zones protégées, pas de PvP, inventaire conservé).
3. Fonder sa ville et réclamer une parcelle (commands `/town new`, `/town add`, `/plot claim`, with the gameplay commands marked `command:` to fill chat rather than run).
4. Aller dans la ferme pour miner et construire (command `/mvtp farm_s1`, farm rules, season reset).
5. Que se passe-t-il à la mort (lobby keeps inventory; farm grave, private, half XP lost).
6. Rapporter ses ressources au lobby par la boîte aux lettres (`/mb send package` in the farm, `/mb open` in the lobby, both click-to-fill).
7. Demander de l'aide ou signaler un problème (`/helpop`, Discord).

Use `{"text": "...", "command": "..."}` entries for every gameplay command line so it fills chat; keep plain strings for explanations. Expand `connexion`, `claims`, `mondes`, `commandes`, `regles`, `mort` and `ressources` with the missing commands from the design: `/town new`, `/town add`, `/town spawn`, `/plot claim`, `/plot toggle pvp on|off`, `/mvtp community`, `/mvtp farm_s1`, `/helpop`, `/team`, `/tc`, `/c`, `/msg` and `/r`, and keep every existing correct rule. Use only commands that exist on the server and match the live role permissions.

- [ ] **Step 4: Regenerate and test the guide**

Run: `python3 hack/minecraft_automation.py render`
Run: `python3 hack/minecraft_automation.py check`
Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py hack/tests/test_minecraft_chart.py`
Expected: PASS.

- [ ] **Step 5: Update the internal docs and chart README**

In `docs/how-it-works/minecraft-onboarding.md`, replace the generic `/trigger aide` sentence with a short section naming the in-game pages (`Premiers pas`, `Commandes`, etc.) and add links to the website pages `https://ashuvidz.com/minecraft/premiers-pas/` and `https://ashuvidz.com/minecraft/guide/` — keep the existing public `/minecraft/` link. In `docs/how-it-works/minecraft.md`, update the guide paragraph to name the `premiers_pas` page, click-to-fill command lines and the travel command. In `cluster/helm/minecraft/minecraft-server/README.md`, update the guide/pages paragraph and the listed permissions. Run `bash hack/check-docs.sh` and expect exit 0.

- [ ] **Step 6: Commit**

```bash
git add cluster/helm/minecraft/minecraft-server/automation/guide.yml \
  cluster/helm/minecraft/minecraft-server/config/datapacks/guide \
  hack/minecraft_automation.py hack/tests/test_minecraft_automation.py \
  cluster/helm/minecraft/minecraft-server/README.md \
  docs/how-it-works/minecraft-onboarding.md docs/how-it-works/minecraft.md
git commit -m "📝 docs(minecraft): add Premiers pas and expand the player guide"
```

---

### Task 4: Add the website Premiers pas and Guide complet pages

**Repository:** `ashuvidz-website`

**Files:**
- Create: `minecraft/premiers-pas/index.html`
- Create: `minecraft/guide/index.html`
- Modify: `sitemap.xml`
- Modify: `README.md`
- Modify: `CHANGELOG.md`

**Interfaces:**
- Consumes: the French content and commands in the design spec; the existing `minecraft/index.html` head/nav/footer and `assets/site.css`.
- Produces: canonical URLs `https://ashuvidz.com/minecraft/premiers-pas/` and `https://ashuvidz.com/minecraft/guide/`, both French-only with no `hreflang` alternates.

- [ ] **Step 1: Write the two pages**

Copy the head/footer structure of `minecraft/index.html` with the same meta shape adapted per page (title, description, canonical URL), `lang="fr"`, `<meta name="text-scale" content="scale" />`, `<meta name="color-scheme" content="dark" />`, and no language-switch link. Use `<main id="contenu" class="page">`, existing `section`, `section__title`, `facts`/`fact`, `services`, `actions`/`btn` classes; add no new CSS unless an existing class cannot carry a block, and if CSS is unavoidable follow `site-design` and `modern-web-guidance` and add it to `assets/site.css` in this repository.

`minecraft/premiers-pas/index.html` must carry the seven numbered steps from the design (se connecter; comprendre où l'on arrive; fonder sa ville et réclamer une parcelle; aller dans la ferme; que se passe-t-il à la mort; rapporter ses ressources par la boîte aux lettres; demander de l'aide), each showing the exact command in `<code>` and what the player should see. Include the server address `minecraft.ashuvidz.com`, port `25565`, Java 26.3/Paper 26.3, Microsoft online mode, `T` to open chat and `/trigger aide`, the lobby/farm distinction, `/town new`, `/town add`, `/plot claim`, `/mvtp farm_s1`, `/mvtp community`, `/mb send package`, `/mb open`, `/helpop`, and the Discord link `https://discord.gg/rzW36hah5x` with `rel="noopener noreferrer" target="_blank"`. End with a return link to `/minecraft/`.

`minecraft/guide/index.html` is the complete reference, with an in-page anchor menu and sections for: worlds and travel; rules (lobby/farm/PvP/claims); towns and plots; death and graves; mailbox; chat and teams; all player commands grouped by task; FAQ (whitelist, optional mods, no economy/war, language). Every command the server allows a player must be listed with what it does and where it applies; use the design's command list and the verified `/mvtp` permissions.

- [ ] **Step 2: Add both URLs to the sitemap and update README/CHANGELOG**

In `sitemap.xml`, add `<url>` entries for `https://ashuvidz.com/minecraft/premiers-pas/` and `https://ashuvidz.com/minecraft/guide/` with `lastmod` `2026-12-17`, `changefreq` `monthly`, priority `0.8` and `0.7`. Update `README.md`'s "What is in here" table and paths paragraph and `CHANGELOG.md` under `## [Unreleased]` with the two pages.

- [ ] **Step 3: Run the site checks**

Run: `python3 scripts/check_site.py`
Expected: exit 0, no output.
Run: `python3 -m unittest discover -s tests`
Expected: all tests pass.
Run: `python3 -m http.server 8080` and fetch `http://localhost:8080/minecraft/premiers-pas/` and `http://localhost:8080/minecraft/guide/`; expect 200 and the pages render.

- [ ] **Step 4: Commit**

```bash
git add minecraft/premiers-pas/index.html minecraft/guide/index.html sitemap.xml README.md CHANGELOG.md
git commit -m "🚀 feat: add the Minecraft first-steps and complete guide pages"
```

---

### Task 5: Turn the Minecraft hub into the entry point with its links

**Repository:** `ashuvidz-website`

**Files:**
- Modify: `minecraft/index.html`
- Modify: `README.md`
- Modify: `CHANGELOG.md`

**Interfaces:**
- Consumes: `/minecraft/premiers-pas/` and `/minecraft/guide/` from Task 4.
- Produces: the hub `https://ashuvidz.com/minecraft/` with a `Nouveau joueur ? Commencez ici` block and section links to both pages.

- [ ] **Step 1: Edit the hub**

In `minecraft/index.html`, add a prominent block near the top with links to `/minecraft/premiers-pas/` (`Premiers pas en 10 minutes`) and `/minecraft/guide/` (`Guide complet`). Add links from each summary section (`Les règles en résumé`, modpack/access where relevant) to its detail section or guide page. Keep the existing address, access, rules summary and modpack content; do not change the shared navigation order.

- [ ] **Step 2: Update README/CHANGELOG**

Add the hub's new link/description to `README.md` if its table now needs the two new paths listed beside `minecraft/index.html`, and add the hub entry to `CHANGELOG.md` under `## [Unreleased]`.

- [ ] **Step 3: Run the site checks and browser pass**

Run: `python3 scripts/check_site.py`
Expected: exit 0.
Run: `python3 -m unittest discover -s tests`
Expected: all tests pass.
With `python3 -m http.server 8080`, open `/minecraft/` at desktop and phone widths, follow both new links and return, check keyboard focus, contrast, overflow and the French-only header; follow `docs/agent/front-end-work.md` in `homelab` for the browser evidence. Record what was checked in the PR and card handover.

- [ ] **Step 4: Commit**

```bash
git add minecraft/index.html README.md CHANGELOG.md
git commit -m "🚀 feat: link the Minecraft first-steps and guide pages from the hub"
```

---

## Self-review notes

- Every requirement in the design is covered: website pages and hub (Tasks 4–5), dead chat links and guide content (Tasks 2–3), travel permission and docs (Tasks 1 and 3), static/French-only constraints (Global Constraints, Tasks 4–5).
- The two live-only proofs — clicking a button in the 26.3 client and a regular role travelling to the farm — are explicit verification steps in Tasks 1 and 3, not inferred from generated files.
