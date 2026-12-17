# Public Minecraft page on ashuvidz.com — design

> **In one line.** A French and English `/minecraft/` page on the public `ashuvidz.com` site
> carries the server address, access path, rules summary and optional Prism modpack, linked from
> the home page, so viewers outside the LAN can find everything needed to join.

**Date:** 2026-12-17 · **Status:** approved approach (A), written for the plan
**Repos:** `vyrtualsynthese/ashuvidz-website` (the page and home links) and
`vyrtualsynthese/homelab` (onboarding doc points at it)

## Why

The viewer-facing onboarding facts exist today only in `docs/how-it-works/minecraft-onboarding.md`,
served by `docs.kub.internal` behind `lan-only` and `authentik-forwardauth`, and in the in-game
`/trigger aide` guide. A viewer on YouTube/Twitch/Discord cannot reach either. The public
`ashuvidz.com` site (nginx chart `cluster/helm/ashuvidz-website`, content repo
`vyrtualsynthese/ashuvidz-website`, branch `main`, git-sync every 60 s) is already on the public
list and needs no new hostname, DNS record, certificate or exposure change.

## Page

- Paths: `/minecraft/` (French, canonical `https://ashuvidz.com/minecraft/`) and `/en/minecraft/`
  (English, canonical `https://ashuvidz.com/en/minecraft/`), reciprocal `hreflang` fr/en/x-default.
  Both written in the same commit — the site checker fails otherwise.
- Layout: the existing inner-page layout (`<main class="page">`, `.section`, `.section__title`,
  `.facts`/`.fact`, `.btn`) with the existing header and footer; the site has its own stylesheet,
  so `site-design` does not fire and no new tokens or colours are invented. New CSS only if an
  existing class cannot carry a block.
- Content (French; English translated with the same outbound hosts and same local assets):
  - **Serveur** facts: `Minecraft Java 26.3` (serveur Paper 26.3), adresse `minecraft.ashuvidz.com`,
    port `25565` (port par défaut), authentification Microsoft officielle (mode en ligne).
  - **Rejoindre**: beta whitelist-only; request access on the Ashulab Discord
    (`https://discord.gg/rzW36hah5x`) with the exact Java username; wait for confirmation; a
    non-listed account is refused; vanilla client is enough.
  - **Règles en résumé**: lobby PvP off and inventory kept on death; farm PvP allowed in
    wilderness, protected plots, owner may enable PvP on their plot; build only in your town's
    plots; anyone may found a town; each world keeps its own Nether and End, portals do not cross;
    farm death leaves inventory in a private grave that never expires, half XP lost; mailbox
    `/mb send package` in farm and `/mb open` in lobby; no economy, taxes or war, claims cannot be
    taken.
  - **Modpack optionnel**: « Ashulab 26.3 Fabric » (29 client mods, shader, French UI), Prism import
    link `prismlauncher://import?url=https%3A%2F%2Fashuvidz.com%2Fassets%2Fminecraft%2Fashulab-26.3-fabric-1.0.0.mrpack`
    and a direct download `/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack`, copied from
    `docs/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack`. No client mod is required.
  - Link to the Discord; no link to internal hostnames.
- Home page `/` and `/en/`: the `Minecraft` button joins the hero `.actions` after Discord on both
  twins, pointing to `/minecraft/` and `/en/minecraft/`. The existing nav is left as is (three
  entries, current-page markers stay true); the user asked for a link from `/`, one clear CTA.

## Checker change

`scripts/check_site.py` treats any scheme outside `http:// https:// mailto: tel: data: #` as a
relative path, so the `prismlauncher://` link would fail `LINK-INTERNAL`. Add `prismlauncher:` to
the skipped schemes, pinned by a fixture link and a test.

## Boundaries

- The page, home links, sitemap, README and CHANGELOG changes belong to
  `vyrtualsynthese/ashuvidz-website`; they are done in a session in that repository, on a branch
  from `develop`, with its own PR flow (`develop` then release PR to `main`).
- The homelab side is documentation only: `docs/how-it-works/minecraft-onboarding.md` gains the
  public URL (and its Sources line notes the public page), because the public page duplicates the
  onboarding facts and the two must be kept in step by hand.
- No cluster change: `ashuvidz.com` already serves the repository root publicly.

## Verification

- In `ashuvidz-website`: `python3 scripts/check_site.py` exits 0, `python3 -m unittest discover -s tests`
  passes, and a local HTTP preview fetches `/minecraft/`, `/en/minecraft/` and the `.mrpack`.
- In `homelab`: `hack/check-docs.sh` passes after the onboarding doc edit.
- After merge to `main`: `https://ashuvidz.com/minecraft/` answers 200 and the home link lands on
  it.
