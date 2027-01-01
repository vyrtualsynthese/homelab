# Public Minecraft page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish a French/English `/minecraft/` page on `ashuvidz.com` with the server address, whitelist path, rules and optional Prism modpack, linked from the home page, and point the homelab onboarding doc at it.

**Architecture:** Static HTML/CSS in the `vyrtualsynthese/ashuvidz-website` repository (no build step; nginx in `homelab` clones `main` every 60 s). Tasks 1–3 run in a session in that repository; Task 4 runs in `homelab`.

**Tech Stack:** Hand-written HTML, the site's `assets/site.css`, Python-stdlib checker `scripts/check_site.py` and unittest suite.

**Spec:** `docs/superpowers/specs/2026-12-17-minecraft-public-page-design.md` (in `homelab`)

## Global Constraints

- Paths in Tasks 1–3 are relative to the `vyrtualsynthese/ashuvidz-website` repo root; its branch flow is `develop` → release PR → `main`, merge with a merge commit. Never commit to `main` or `develop`.
- Every page exists twice, French at root and English under `/en/`, with reciprocal `hreflang` among `fr`, `en`, `x-default` (x-default = French URL) and identical local assets and outbound hosts.
- French typography enforced by the checker: typographic apostrophe `’`, no em/en dash, no-break space `\u00a0` before `:` and `;`, narrow no-break space `\u202f` before `!` and `?`, no full stop at end of a heading.
- Exact server facts: Java `26.3` (serveur Paper `26.3`), address `minecraft.ashuvidz.com`, port `25565`, Discord `https://discord.gg/rzW36hah5x`, modpack `ashulab-26.3-fabric-1.0.0.mrpack`, public host only `ashuvidz.com` (no internal hostnames).
- No new CSS colour, font or shadow; reuse the inner-page classes in `assets/site.css`. Load `modern-web-guidance` before writing the HTML, as `AGENTS.md` requires, and run the browser pass at desktop and phone widths.
- Never link `target="_blank"` without `rel="noopener noreferrer"`.

## Review Focus

- A link with a custom scheme (`prismlauncher://`) must not be judged as a missing local file, while a genuinely missing local path still fails.
- The `.mrpack` URL inside the Prism import link is percent-encoded; clicking the direct download must return the real 560K file from the site root.
- A viewer landing on `/` sees the Minecraft entry without scrolling past the three social buttons, and the EN home links to `/en/minecraft/`, not the French page.
- `/minecraft/` must read correctly on a phone (the facts block wraps, nothing overflows).
- The homelab onboarding doc and the public page state the same address, port, Discord and modpack file name.

---

### Task 1: Accept the `prismlauncher:` scheme in the site checker

**Files:**
- Modify: `scripts/check_site.py`
- Modify: `tests/fixtures/good/index.html`, `tests/fixtures/good/en/index.html`
- Test: `tests/test_check_site.py` (`CheckSiteTest.test_good_tree_passes`)

**Interfaces:**
- Produces: `SKIP_SCHEMES` includes `"prismlauncher:"`; any link with that scheme passes `LINK-INTERNAL` on both twins.

- [ ] **Step 1: Add the scheme link to the good fixture (failing test)**

In `tests/fixtures/good/index.html` add before `</body>`:
```html
<a href="prismlauncher://import?url=https%3A%2F%2Fexample.test%2Fpack.mrpack">Prism</a>
```
In `tests/fixtures/good/en/index.html` add the same line before `</body>`.

- [ ] **Step 2: Run the checker and tests to verify failure**

Run: `python3 scripts/check_site.py tests/fixtures/good`
Expected: exit 1, output contains `index.html: LINK-INTERNAL: prismlauncher://import?... does not exist` and `en/index.html: LINK-INTERNAL`.
Run: `python3 -m unittest discover -s tests`
Expected: `test_good_tree_passes` FAILS with the same output.

- [ ] **Step 3: Implement the skip scheme**

In `scripts/check_site.py`, change `SKIP_SCHEMES` to:
```python
SKIP_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "prismlauncher:", "#")
```

- [ ] **Step 4: Run the checker and tests to verify pass**

Run: `python3 scripts/check_site.py tests/fixtures/good`
Expected: exit 0, no output.
Run: `python3 -m unittest discover -s tests`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add scripts/check_site.py tests/fixtures/good/index.html tests/fixtures/good/en/index.html
git commit -m "✨ feat: ignore prismlauncher links in the site checker"
```

---

### Task 2: Publish the modpack, the FR/EN Minecraft pages and the sitemap entries

**Files:**
- Create: `assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack` (copied verbatim from `homelab`'s `docs/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack`)
- Create: `minecraft/index.html`
- Create: `en/minecraft/index.html`
- Modify: `sitemap.xml`
- Modify: `README.md` (page table and sitemap count)
- Modify: `CHANGELOG.md` (`## [Unreleased]` section)

**Interfaces:**
- Produces: canonical URLs `https://ashuvidz.com/minecraft/` and `https://ashuvidz.com/en/minecraft/`; downloadable file at `/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack`.
- Consumes: Task 1's scheme exception for the Prism link.

- [ ] **Step 1: Copy the modpack into the site**

```bash
mkdir -p assets/minecraft
cp ~/projets/homelab/docs/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack assets/minecraft/
ls -l assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack
```
Expected: the file is present, about 560K, byte-identical (`cmp` against the source exits 0).

- [ ] **Step 2: Write `minecraft/index.html`**

Base it on `partenaires/index.html` (same head boilerplate, skip link, header with `aria-current` on none, `lang-switch` to `/en/minecraft/`, footer). Head values:
- `lang="fr"`, `<title>Serveur Minecraft</title>`, canonical `https://ashuvidz.com/minecraft/`, alternates fr=`https://ashuvidz.com/minecraft/`, en=`https://ashuvidz.com/en/minecraft/`, x-default=`https://ashuvidz.com/minecraft/`, `og:url` canonical, `og:locale` `fr_FR`, French meta description mentioning Java 26.3, l’adresse `minecraft.ashuvidz.com` and la liste blanche via Discord.
- `<main id="contenu" class="page">` with one `<h1>Rejoindre le serveur Minecraft</h1>` and these sections, reusing `.section`, `.section__title`, `.facts`/`.fact`, `.btn` and `.contact-line`:
  1. **Le serveur** — `.facts` rows: Édition → `Minecraft Java 26.3` (serveur Paper 26.3); Adresse → `minecraft.ashuvidz.com`; Port → `25565`; Compte → authentification Microsoft officielle. One line: un compte Minecraft Java légitime est obligatoire, le client vanilla suffit.
  2. **Demander l’accès** — beta whitelist-only, nothing answers until the beta opens; join the Ashulab Discord with a `btn` link `https://discord.gg/rzW36hah5x` (`target="_blank" rel="noopener noreferrer"`), give the exact Java username, wait for an administrator's confirmation; an unlisted account is refused.
  3. **Les règles en résumé** — the seven bullets from the spec's content list (lobby PvP off/keep inventory; farm PvP in wilderness and protected plots; build in your town's plots; anyone may found a town; each world has its own Nether/End and portals do not cross; farm death → private grave, half XP lost; mailbox `/mb send package` in farm and `/mb open` in lobby; no economy/taxes/war and claims cannot be taken).
  4. **Modpack Prism optionnel** — « Ashulab 26.3 Fabric » (29 mods client, shader, interface française), entirely optional; Prism import link `prismlauncher://import?url=https%3A%2F%2Fashuvidz.com%2Fassets%2Fminecraft%2Fashulab-26.3-fabric-1.0.0.mrpack`; direct download link `/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack`.
- Run the `modern-web-guidance` lookup before writing the markup; add CSS only if no existing class fits.

- [ ] **Step 3: Write `en/minecraft/index.html`**

Same structure translated to English: `lang="en"`, title `Minecraft server`, canonical `https://ashuvidz.com/en/minecraft/`, alternates fr=`https://ashuvidz.com/minecraft/`, en=`https://ashuvidz.com/en/minecraft/`, x-default=`https://ashuvidz.com/minecraft/`, `og:locale` `en_GB`, language switch showing FR linking to `/minecraft/` and EN current. Same outbound hosts (only `discord.gg` in anchors, plus the `prismlauncher://` anchor on the twin as well if FR carries it on both — keep both twins identical in outbound hosts) and same `src`/`href` asset paths as the French page.

- [ ] **Step 4: Add both URLs to `sitemap.xml`**

Add two `<url>` entries with `lastmod` `2026-12-17`:
- `https://ashuvidz.com/minecraft/` — `changefreq` `monthly`, `priority` `0.8`
- `https://ashuvidz.com/en/minecraft/` — `changefreq` `monthly`, `priority` `0.7`

- [ ] **Step 5: Update `README.md` and `CHANGELOG.md`**

In `README.md`: add `minecraft/index.html`, `en/minecraft/index.html` and `assets/minecraft/` to the "What is in here" table, add `/minecraft/` and `/en/minecraft/` to the paths paragraph, and change "six-URL sitemap" to "eight-URL sitemap".
In `CHANGELOG.md` under `## [Unreleased]` add an `### Added` entry describing the FR/EN Minecraft pages, the modpack download and the Prism import link.

- [ ] **Step 6: Run the checker and unit tests**

Run: `python3 scripts/check_site.py`
Expected: exit 0, no output.
Run: `python3 -m unittest discover -s tests`
Expected: all tests pass.

- [ ] **Step 7: Preview and browser pass**

Run: `python3 -m http.server 8080` in the repo root, then fetch:
- `http://localhost:8080/minecraft/` → 200, French page
- `http://localhost:8080/en/minecraft/` → 200, English page
- `http://localhost:8080/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack` → 200, 560K
Check both pages at desktop and phone widths, links and language switch, per `docs/agent/front-end-work.md` in homelab; fix overflow or contrast findings before committing.

- [ ] **Step 8: Commit**

```bash
git add assets/minecraft minecraft en/minecraft sitemap.xml README.md CHANGELOG.md
git commit -m "🚀 feat: publish the Minecraft server page in French and English"
```

---

### Task 3: Link the home page to `/minecraft/`

**Files:**
- Modify: `index.html`
- Modify: `en/index.html`

**Interfaces:**
- Consumes: Task 2's `/minecraft/` and `/en/minecraft/` pages.

- [ ] **Step 1: Add the CTA on the French home**

In `index.html`, inside `<div class="actions">`, after the Discord button add:
```html
<a class="btn" href="/minecraft/">Minecraft</a>
```

- [ ] **Step 2: Add the CTA on the English home**

In `en/index.html`, inside `<div class="actions">`, after the Discord button add:
```html
<a class="btn" href="/en/minecraft/">Minecraft</a>
```

- [ ] **Step 3: Run the checker and unit tests**

Run: `python3 scripts/check_site.py`
Expected: exit 0, no output.
Run: `python3 -m unittest discover -s tests`
Expected: all tests pass.

- [ ] **Step 4: Preview check**

With `python3 -m http.server 8080`: `http://localhost:8080/` shows the Minecraft button after Discord and it opens `/minecraft/`; `http://localhost:8080/en/` opens `/en/minecraft/`. Check at desktop and phone widths.

- [ ] **Step 5: Commit**

```bash
git add index.html en/index.html
git commit -m "🚀 feat: link the Minecraft page from the home page"
```

- [ ] **Step 6: Open the PRs**

Push the branch, open a PR against `develop` in `vyrtualsynthese/ashuvidz-website`; after review and merge to `develop`, open the release PR `develop` → `main` merged with a merge commit. Within 60 s check `https://ashuvidz.com/minecraft/` (200), `https://ashuvidz.com/en/minecraft/` (200), the home link, and the `.mrpack` URL (200).

---

### Task 4: Point the homelab onboarding doc at the public page

**Files:**
- Modify: `docs/how-it-works/minecraft-onboarding.md`

**Interfaces:**
- Consumes: the public URL `https://ashuvidz.com/minecraft/` from Task 2.

- [ ] **Step 1: Add the public link**

In `docs/how-it-works/minecraft-onboarding.md`, under `## Se connecter` (after the paragraph about the address and port), add a line naming the public version of the page: `Page publique (FR/EN) : <https://ashuvidz.com/minecraft/> — à partager avec les viewers ; ce guide interne reste la référence.` Add `https://ashuvidz.com/minecraft/` to the `> **Sources**` line (or note it as the public twin) and change the banner `Verified` only if the check was run.

- [ ] **Step 2: Run the docs check**

Run: `hack/check-docs.sh`
Expected: exit 0; staleness report may print, it does not fail.

- [ ] **Step 3: Commit**

```bash
git add docs/how-it-works/minecraft-onboarding.md
git commit -m "📝 docs: link the public Minecraft page from the onboarding guide"
```
