# Minecraft player guide and onboarding design

Date: 2026-12-17
Status: approved

## Intent

A new player joining the Ashulab Minecraft server should understand, without prior
knowledge of Minecraft commands, what to do first, what the server's rules are and
which command does what. Today the in-game `/trigger aide` menu lists rules and
commands as plain text, its page buttons do not respond on Minecraft 26.3, and the
public `/minecraft/` page carries only a summary.

The same facts must be easy to read for players of all ages and experience levels:
short numbered steps, plain French, commands shown exactly as typed, and no
assumption that the player knows how to open chat or what a claim is.

## Goals and non-goals

- Fix the in-game guide so its buttons are clickable on Paper 26.3.
- Add a short "Premiers pas" page to the in-game guide and a matching first-ten-minutes
  page on the public website.
- Add a complete player reference covering worlds, gameplay, rules, claims, death,
  mailbox, chat, teams and every player command.
- Keep the public website simple: static pages in the existing `ashuvidz-website`
  repository under `/minecraft/`, no CMS, no new subdomain, no build step.
- Not in this change: a dedicated `minecraft.ashuvidz.com` site, forum accounts,
  English translations of the Minecraft pages, or custom in-game tutorial plugins.

## Approaches considered

1. **Static pages on `ashuvidz.com/minecraft/`, generated in-game guide** (chosen).
   Reuses the existing nginx site, stylesheet, checker and the guide datapack source
   `automation/guide.yml`; nothing new is hosted.
2. Dedicated `minecraft.ashuvidz.com` site: clearer address, but adds DNS, TLS, a
   route and a separate publishing path now. Deferred until the content justifies it.
3. NamelessMC (MIT, PHP/MySQL) or a proprietary Minecraft site builder: brings
   accounts, forums, database backups and updates that information pages do not need,
   and adds a login barrier for younger players. Rejected.

## Website (`ashuvidz-website` repository, separate session)

All pages are French-only like the existing Minecraft page, use the existing
`assets/site.css`, and pass `scripts/check_site.py` and the repository tests.

- **`/minecraft/` (existing page, becomes the hub).** Keeps the address, version,
  access request, modpack and rules summary. Adds a prominent "Nouveau joueur ?
  Commencez ici" block linking the two new pages, and links each summary section to
  its detail page.
- **`/minecraft/premiers-pas/` — Premiers pas en 10 minutes.** Numbered steps:
  1. Se connecter (adresse, port, whitelist, compte Microsoft, `T` pour ouvrir le
     chat, `/trigger aide` pour rouvrir le guide).
  2. Comprendre où l'on arrive (lobby Communauté, zones protégées, pas de PvP).
  3. Fonder sa ville et réclamer une parcelle (commands in order, what a plot is,
     who can build there).
  4. Aller dans la ferme pour miner et construire (the verified travel method, farm
     rules, border, season reset).
  5. Que se passe-t-il à la mort (lobby keeps inventory; farm grave and half XP).
  6. Rapporter ses ressources au lobby par la boîte aux lettres (`/mb send package`
     in the farm, `/mb open` in the lobby).
  7. Demander de l'aide ou signaler un problème (`/helpop`, Discord).
  Each step shows the exact command and what the player should see after it.
- **`/minecraft/guide/` — Guide complet.** One long reference with an anchor menu:
  worlds and travel, rules (lobby/farm/PvP/claims), towns and plots, death and
  graves, mailbox, chat and teams, commands grouped by task, FAQ (whitelist, mods,
  no economy/war, language). Every command the server allows a player is listed with
  what it does and where it applies.
- Update `sitemap.xml` with the new URLs; add the pages to the Minecraft hub's
  navigation and return links. No new JavaScript.

## In-game guide (`homelab` repository, minecraft chart)

- **Fix the click format.** `hack/minecraft_automation.py` still emits the pre-26.x
  text-component fields (`clickEvent`, `value`). Minecraft 26.x uses `click_event`
  with `command` for `run_command`/`suggest_command`. Render the new shape, update
  the tests to assert it, and regenerate the datapack.
- **Add a `premiers_pas` page** as the first button on the menu, mirroring the
  website's seven steps in compact chat lines.
- **Make gameplay commands clickable to fill chat** (`suggest_command`) instead of
  running immediately, except `/trigger aide` page navigation and commands that are
  safe to run directly. The player can read the command and press Enter.
- **Expand the existing pages** with the missing player commands: founding a town,
  inviting a resident, claiming a plot, leaving a town, travelling to the farm and
  back, `/helpop`. Keep all player-visible text French.
- **World travel must work.** Verify how a regular role moves between the lobby and
  `farm_s1` (the Multiverse `/mvtp` permission is not currently granted in
  `bootstrap/luckperms.txt`). Add the minimum per-world permission if missing so the
  documented command works, and keep the primary `world` denied.
- **First join** keeps sending the welcome and opening the menu; the welcome text
  names the "Premiers pas" page.
- Update `docs/how-it-works/minecraft-onboarding.md` and `docs/how-it-works/minecraft.md`
  with the new website pages and the travel command. Those internal pages stay the
  operator reference; `automation/guide.yml` remains the source of the in-game guide.

## Ownership and handover

- The website pages belong to a session in `ashuvidz-website`, on its own branch and
  board card, because a session writes only in its project. Its verification is
  `python3 scripts/check_site.py`, the repository unit tests, and a browser pass at
  desktop and phone widths with the `modern-web-guidance` and `site-design` skills.
- The in-game guide, travel permission and homelab docs belong to a `homelab` session
  and card. Verification: `python3 hack/minecraft_automation.py render` then `check`,
  the Minecraft chart tests, `hack/check-docs.sh`, and a live click test in the game
  by the operator (a generated command is not proof that the client shows a link).
- Both pages copy facts that already exist in `automation/guide.yml` and the homelab
  Minecraft page; when a rule or command changes, both cards' repositories are
  updated in the same release.

## Open item verified during implementation

- Which command and permission let a regular player move between `community` and
  `farm_s1`, and whether the same command reaches `friends`/`vip` for roles allowed
  there. The guide and website state only the method that works on the live server.
