# News feeds

> **In one line.** The FreshRSS feed set, the sources that have no feed, how much of each article you
> get, and how to replay the list onto a rebuilt instance.
>
> **Use it when** you add or audit a feed, or rebuild FreshRSS · **Verified** 2026-12-29 ·
> **Kind:** reference
>
> **Sources** `hack/freshrss/feeds.opml`, `hack/freshrss_sync.py`, and the live FreshRSS instance at
> `https://freshrss.kub.home.ashudev.com`

FreshRSS at `https://freshrss.kub.home.ashudev.com` is the main news intake. It holds 101 feeds in
six categories, and the OPML is the source of truth.

Two rules decide what is in the set:

- **Official sources only.** No Reddit, no Google News, no re-post. If the publisher does not
  publish it, it is not in the set.
- **The publisher's own news first, release feeds where that is all it publishes.** On 2026-12-17 the
  operator asked for games, tools and homelab applications that publish news only as Steam updates,
  GitHub releases, a changelog or a mailing list. Those first-party feeds are in the set; the rule
  keeps third-party aggregation out, not the publisher's own update feed.

## Where the list lives

`hack/freshrss/feeds.opml` is the source of truth. The FreshRSS database is a cache of it: a
rebuilt instance gets the same set by replaying the file.

```bash
uv run hack/freshrss_sync.py apply --dry-run   # show what would change
uv run hack/freshrss_sync.py apply             # subscribe what the file lists
uv run hack/freshrss_sync.py check             # exit 1 when a listed feed is missing or moved
uv run hack/freshrss_sync.py verify            # fetch every URL, check each full-content selector
uv run hack/freshrss_sync.py state             # what the instance holds, per feed; fetches nothing
uv run hack/freshrss_sync.py drop <url>…       # unsubscribe, so an import can re-create with settings
```

`state` reads the instance and nobody else: one line per feed, either the date the instance last
stored an item and that item's title, or `never` when the instance has stored no item for it yet. It
is the command to reach for while a publisher refuses the pod's fetches, because `verify` fetches from
the runner and spends the same address's budget — see "KBDfans: dropped, the shop refuses the pod's
client".

`apply` and `check` cover subscriptions and categories only. The per-feed settings the file
carries — the CSS selector that pulls the whole article, an XPath feed's selectors and kind, and a
poll interval (`frss:ttl`, in seconds) — travel in the OPML and reach the instance through a FreshRSS
OPML import (see "Re-applying a setting after the OIDC switch" below); the GReader API does not
expose them. `verify` is what checks a selector still extracts text.

`check` fails on two things: a feed the file lists and the instance lacks, and a listed feed sitting in
another category. A feed the instance holds and the file does not is printed with a `-` and does not
fail the run: `apply` never removes one without `--prune`, so an extra is not drift. A second row for
an address the file already lists is an extra too — the instance can hold one feed twice, once with
`#force_feed` and once without, and only the row that spells the file's address exactly is kept. A
label counts as in place when it is one of the labels the instance reports, so a feed that also
carries a second, stale label is not drift either. Two things are left out of the comparison: an
address is compared without its fragment, so the `#force_feed` marker is not a different feed, and
the instance's own release feed (`https://github.com/FreshRSS/FreshRSS/releases.atom`), which
FreshRSS subscribes itself to and the file can never list. Exit codes are `0` clean, `1` any of the
above, `2` credentials missing or refused, or a usage error.

`verify` fetches every URL and exits 1 when a feed does not answer, when the newest article page
answers badly, or when a full-content selector picks nothing out of the newest article.

A feed whose items come from an XPath expression is printed `OK` with no item count: its raw URL is
a page, not a feed. When such a feed carries a full-content selector, `verify` follows the first link
its item expression picks and reads that page. `soupsieve` evaluates the CSS selector and `lxml`
evaluates the XPath item expression, so both use the full grammar FreshRSS accepts. An item
expression that picks no link prints `sel … unchecked`; a selector that does not parse, or a
selector that picks no text, fails the run.

`FRESHRSS_BASE` overrides the instance URL, which is how a scratch instance gets tested.

`apply` never unsubscribes anything unless `--prune` is passed, so a feed added by hand in the web
UI survives a replay — and a prune the instance refuses is reported with a `!` and does not stop the
prunes after it. It does remove a label a listed feed carries besides its category: the file gives
each feed one, and a feed can report several. One `ac=edit` per stale label, named against the file's
category, leaves the feed with the one label the file gives it; a feed the file does not list is
never touched that way. A feed that has just been subscribed with a different category gets its stale
labels cleared on the next run, not the same one.
Credentials are `FRESHRSS_USER` and `FRESHRSS_API_PASSWORD` from
`~/.config/secrets/homelab.env`. The script declares its libraries in PEP 723 metadata, which
`uv run` installs from `hack/freshrss_sync.py`.

`FRESHRSS_USER` is the username FreshRSS holds, which after the move to OIDC is the identity
provider's claim (`vyrtualsynthese`), not the local account name it replaced. A stale value answers
`401 Unauthorized!` on every command, and the API password is unchanged by the rename.

`verify` fetches each URL from the machine that runs it, not from inside the cluster, so a 403 or
429 there can be the runner's IP rather than the feed being broken.

FreshRSS rewrites a feed's stored URL to the address it ends at after redirects. The OPML lists those
final addresses where a publisher redirects (`blog.github.com`, `www.sandfall.co`, the Koillection
owner, and so on), so a replay stays clean after the first refresh.

## The agents' account

FreshRSS has two accounts: `vyrtualsynthese`, the operator's default administrator matched to the
OIDC identity, and `agent`, a non-administrator created on 2026-12-20 for the agents. The split keeps
the agents' unread and starred state out of the operator's account. The agent account is API-only
(`/api/greader.php`); OIDC signs in only `vyrtualsynthese`.

Its credentials are `FRESHRSS_AGENT_USER` and `FRESHRSS_AGENT_API_PASSWORD` in
`~/.config/secrets/homelab.env`, separate from the operator's `FRESHRSS_USER` and
`FRESHRSS_API_PASSWORD`; never commit either pair. `hack/freshrss_sync.py` reads only
`FRESHRSS_USER`/`FRESHRSS_API_PASSWORD`, so running it against `agent` means exporting the agent pair
under those two names.

Create the user and set its API password on the running pod as `www-data` (a root-run CLI leaves the
SQLite file root-owned):

```bash
kubectl -n news exec -i deploy/news-freshrss -- su www-data -s /bin/sh -c \
  'IFS= read -r pw; php /var/www/FreshRSS/cli/create-user.php --user agent \
   --password="$(openssl rand -hex 16)" --api-password="$pw"'
```

`--password` is a random unused web password: under `http_auth` only the API password is used, and
an empty web password hash is what to avoid. The API password comes from stdin so it stays out of
the host's shell history.

Feeds and settings are per user. Import `hack/freshrss/feeds.opml` into `agent` the way
[Re-applying a setting after the OIDC switch](#re-applying-a-setting-after-the-oidc-switch) does for
`vyrtualsynthese`, passing `--user agent` to `import-for-user.php` and `actualize-user.php` and
giving the copied file its own `/tmp/feeds-agent.opml` name. The import starts the account with an
empty read state; removing a feed from the OPML does not unsubscribe it from an account, so run
`hack/freshrss_sync.py drop` with that account's credentials.

## The feeds

*Native* means the publisher ships RSS or Atom. *XPath* means FreshRSS reads the official page and
picks items out of the HTML, with selectors that travel in the OPML (see "XPath selectors").

### Jeux

| Feed | How | URL |
|---|---|---|
| Guild Wars 2 | native | `https://www.guildwars2.com/en/feed/` |
| Steam | native | `https://store.steampowered.com/feeds/news.xml?l=english` |
| Discord blog | native | `https://discord.com/blog/rss.xml` |
| Star Citizen comm-link | XPath | `https://robertsspaceindustries.com/comm-link` |
| Squadron 42 | XPath | `https://robertsspaceindustries.com/en/comm-link` |
| The Witcher | XPath | `https://www.thewitcher.com/en/news` |
| Cyberpunk | XPath | `https://www.cyberpunk.net/en/news/` |
| Elite Dangerous | XPath | `https://www.elitedangerous.com/news` |
| Vampire Survivors | native | `https://store.steampowered.com/feeds/news/app/1794680/?cc=US&l=english` |
| Vampire Crawlers | native | `https://store.steampowered.com/feeds/news/app/3265700/?cc=US&l=english` |
| Dispatch | native | `https://store.steampowered.com/feeds/news/app/2592160/?cc=US&l=english` |
| RimWorld | native | `https://store.steampowered.com/feeds/news/app/294100/?cc=US&l=english` |
| Factorio | native | `https://store.steampowered.com/feeds/news/app/427520/?cc=US&l=english` |
| Don't Starve Together | native | `https://store.steampowered.com/feeds/news/app/322330/?cc=US&l=english` |
| Remedy Games | XPath | `https://remedygames.com/news` |
| Alan Wake / Alan Wake 2 | native | `https://www.alanwake.com/story/feed/` |
| Control | native | `https://store.steampowered.com/feeds/news/app/870780/?cc=US&l=english` |
| Control Resonant | native | `https://store.steampowered.com/feeds/news/app/3669870/?cc=US&l=english` |
| Enshrouded | native | `https://store.steampowered.com/feeds/news/app/1203620/?cc=US&l=english` |
| GUNDAM ROGUE ORBIT | native | `https://store.steampowered.com/feeds/news/app/1963680/?cc=US&l=english` |
| Umamusume: Pretty Derby | native | `https://store.steampowered.com/feeds/news/app/3224770/?cc=US&l=english` |
| Cell to Singularity | native | `https://store.steampowered.com/feeds/news/app/977400/?cc=US&l=english` |
| Playnite | native | `https://github.com/JosefNemec/Playnite/releases.atom` |
| NVIDIA drivers | XPath | `https://www.nvidia.com/en-us/geforce/news/` |
| Aitum Stream Suite | native | `https://github.com/Aitum/obs-aitum-stream-suite/releases.atom` |
| OBS Studio | native | `https://obsproject.com/blog/rss` |
| Streamer.bot | XPath | `https://streamer.bot/changelogs` |
| Resident Evil | native | `https://press.capcom.com/news/rss` |
| Black Mesa | native | `https://store.steampowered.com/feeds/news/app/362890/?cc=US&l=english` |
| Sandfall Interactive | native | `https://www.sandfall.co/blog-feed.xml` |
| Clair Obscur: Expedition 33 | native | `https://www.expedition33.com/blog-feed.xml` |
| Brotato | native | `https://store.steampowered.com/feeds/news/app/1942280/?cc=US&l=english` |
| Forza Horizon 4 | native | `https://store.steampowered.com/feeds/news/app/1293830/?cc=US&l=english` |
| Forza Horizon 5 | native | `https://store.steampowered.com/feeds/news/app/1551360/?cc=US&l=english` |
| Forza Horizon 6 | native | `https://store.steampowered.com/feeds/news/app/2483190/?cc=US&l=english` |
| Forza Motorsport | native | `https://store.steampowered.com/feeds/news/app/2440510/?cc=US&l=english` |
| Minecraft Java releases | bridge | `http://feed-bridge.news.svc.cluster.local:8080/minecraft.xml` |

Star Citizen has no separate CCU-only official feed; the comm-link page is the one official channel,
and the feed carries its transmission and ship-upgrade posts. Poncle publishes no site feed of its
own; the two games' Steam news feeds carry their announcements. The NVIDIA feed is filtered to the
GeForce articles whose title names a driver, so it is the driver release news rather than NVIDIA's
general AI blog. Resident Evil reads Capcom's press feed across the whole licence and auto-reads
every release whose title and body do not mention Resident Evil; the Requiem-only Steam feed is
gone. Squadron 42 reads the same RSI comm-link page as Star Citizen and keeps the transmissions that
mention Squadron 42. The Witcher and Cyberpunk read CD PROJEKT RED's own news pages, which cover
the whole licences rather than one game's Steam feed. Minecraft Java releases comes from Mojang's
official patch-notes JSON, which has no RSS; the `feed-bridge` chart renders it as Atom and keeps
only full releases, not snapshots, pre-releases or release candidates. The same bridge serves
PaperMC stable builds from the PaperMC Fill API in the Dev category below, filtered to the stable
channel. The bridge is cluster-internal: FreshRSS fetches it over the cluster Service DNS name,
and no route exposes it. FreshRSS's guard against fetching private addresses needs one exception
for it, so the chart sets `INTERNAL_HOST_ALLOWLIST` to `feed-bridge.news.svc.cluster.local:8080`
and nothing wider.

### Dev

| Feed | How | URL |
|---|---|---|
| Docker blog | native | `https://www.docker.com/feed/` |
| Kubernetes blog | native | `https://kubernetes.io/feed.xml` |
| WSL2 | native | `https://devblogs.microsoft.com/commandline/feed/` |
| Logseq blog | native | `https://blog.logseq.com/rss/` |
| opencode | native | `https://opencode.ai/changelog.xml` |
| Command Code | XPath | `https://commandcode.ai/changelog` |
| Ubuntu blog | native | `https://ubuntu.com/blog/feed` |
| Git | native | `https://github.com/git/git/releases.atom` |
| Neovim | native | `https://neovim.io/news.xml` |
| Zsh announce | XPath | `https://www.zsh.org/mla/announce/` |
| Oh My Zsh | native | `https://github.com/ohmyzsh/ohmyzsh/commits/master.atom` |
| LiteLLM | native | `https://github.com/BerriAI/litellm/releases.atom` |

The Logseq blog is dormant: its newest article is from August 2024. The feed stays because the
project may resume; it costs one line in the folder. Oh My Zsh publishes no releases or blog (its
GitHub releases and tags feeds are empty); its commit feed is the only official signal and is the
one feed of that shape. Most commits are per-plugin fixes, chores and dependency bumps, so the feed
auto-reads every commit whose title does not name a feature (`feat`), performance or refactor change,
or a security, CVE, breaking or deprecation change. The regex is the feed's `frss:filtersActionRead`
line in the OPML; `apply` does not carry it to an existing feed, so it is re-applied by the
drop-and-import procedure below.

Command Code's changelog feed carries every CLI and desktop release, so the XPath feed reads the
changelog page and keeps only the entries mentioning the GOAT subscription; it also takes the entry
itself as the item content, because the listing page has no separate body to select. LiteLLM's blog
mixes project posts with model-provider pricing and day-0 announcements; its GitHub releases feed
carries the project's own release notes instead. Git's own GitHub releases carry only a one-line
release body ("Git 2.98"), because the project publishes its release notes inside the repository;
the release feed stays for the version and date. Neovim and Zsh announce fetch the article page to
fill their empty summaries.

### IA

| Feed | How | URL |
|---|---|---|
| Mistral | native | `https://mistral.ai/news/rss#force_feed` |
| Anthropic / Claude | XPath | `https://www.anthropic.com/news` |
| DeepSeek | XPath | `https://www.deepseek.com/en/news` |
| Qwen Research | native | `https://qwen.ai/research/rss` |
| Z.ai / GLM | XPath | `https://docs.z.ai/release-notes/new-released` |
| OpenAI / ChatGPT | native | `https://openai.com/news/rss.xml` |
| Google AI | native | `https://blog.google/innovation-and-ai/technology/ai/rss/` |

Mistral serves its feed as `content-type: text/plain`, and the parser FreshRSS uses refuses that
content type before it looks at the body. The subscription therefore carries FreshRSS's force-feed
marker: the file asks for `https://mistral.ai/news/rss#force_feed`, which tells the parser to read
the body without the check. The plain URL is what returns nothing. See "Feeds the instance cannot
fetch" below.

Qwen's old GitHub Pages blog stopped in September 2025; `https://qwen.ai/research/rss` is the current
official feed. Z.ai has no blog index feed, so the XPath feed reads its release-notes page and takes
each model update as an item.

The Anthropic XPath feed keeps only titles naming a Claude model family (Opus, Sonnet, Haiku, Fable
or Mythos). OpenAI's feed carries its full history (1474 entries on the first refresh) and is
filtered to model-release titles; Google AI is filtered to model names and launches and drops
use-case, feature and round-up posts. The regexes live in each feed's `frss:filtersActionRead`
lines in the OPML: FreshRSS marks non-matching entries read, so only the kept entries show as unread.

### Boutiques

| Feed | How | URL |
|---|---|---|
| Rise of Gunpla — new kits | native | `https://riseofgunpla.com/feed?post_type=product` |

The shop's RSS item text is only the generic "article appeared first" paragraph. The full-content
selector is a comma list that takes the product gallery, title, stock and price from the product page,
so each article carries the kit's photos and price. `verify` prints `4 chars` for that line because it
reports the first matching node, the gallery, whose text is only `SALE` on a sale item; the gallery
still brings the images, and the title and price nodes follow it in the same extraction.

KBDfans is out of the set entirely since 2026-11-20. *Restock* re-lists products that are back,
which is not what "new products" means here, and *new arrivals* is refused by the shop whatever the
instance does: eight scheduled polls answered `429` and none answered `200`, while the same address
fetches the feed with `200` from a workstation. The measurement is in "KBDfans: dropped, the shop
refuses the pod's client" below, and the replacement fetcher, if it is ever wanted, is Vikunja #463.

An old Rise of Gunpla kit coming back in stock is **not** covered. FreshRSS drops an item it already
holds, so the same product cannot fire twice. That needs a change tracker, which is a separate
decision.

### Veille

| Feed | How | URL |
|---|---|---|
| selfh.st | native | `https://selfh.st/rss/` |

Four feeds left this category on 2026-11-19 by decision: Phoronix, Simon Willison, the Hacker News
front page and Lobsters. Their feeds were fine — they were not read often enough to hold a place, so
the list stays short rather than complete.

### Homelab

| Feed | How | URL |
|---|---|---|
| Argo CD | native | `https://blog.argoproj.io/feed` |
| Authentik | native | `https://goauthentik.io/blog/rss.xml` |
| Dashy | native | `https://github.com/lissy93/dashy/releases.atom` |
| pgAdmin | XPath | `https://www.pgadmin.org/docs/pgadmin4/latest/release_notes.html` |
| PostgreSQL releases | native | `https://www.postgresql.org/news/pgsql.rss` |
| PostgreSQL changelog | native | `https://www.postgresql.org/versions.rss` |
| FileBrowser Quantum | native | `https://github.com/gtsteffaniak/filebrowser/releases.atom` |
| Koillection | native | `https://github.com/benjaminjonard/koillection/releases.atom` |
| Autobrr | native | `https://autobrr.com/release-notes/rss.xml` |
| Bazarr | native | `https://github.com/morpheus65535/bazarr/releases.atom` |
| Calibre-Web Automated | native | `https://github.com/crocodilestick/Calibre-Web-Automated/releases.atom` |
| Cross-seed | native | `https://github.com/cross-seed/cross-seed/releases.atom` |
| FlareSolverr | native | `https://github.com/FlareSolverr/FlareSolverr/releases.atom` |
| Kavita | native | `https://github.com/Kareadita/Kavita/releases.atom` |
| Lidarr | native | `https://github.com/Lidarr/Lidarr/releases.atom` |
| Maintainerr | native | `https://github.com/maintainerr/maintainerr/releases.atom` |
| Plex | native | `https://www.plex.tv/feed/` |
| Prowlarr | native | `https://github.com/Prowlarr/Prowlarr/releases.atom` |
| qBittorrent | native | `https://www.qbittorrent.org/news_feed.atom` |
| Radarr | native | `https://github.com/Radarr/Radarr/releases.atom` |
| Recyclarr | native | `https://github.com/recyclarr/recyclarr/releases.atom` |
| Seerr | native | `https://github.com/seerr-team/seerr/releases.atom` |
| Sonarr | native | `https://github.com/Sonarr/Sonarr/releases.atom` |
| Tautulli | native | `https://github.com/Tautulli/Tautulli/releases.atom` |
| Unpackerr | native | `https://github.com/Unpackerr/unpackerr/releases.atom` |
| Renovate | native | `https://github.com/renovatebot/renovate/releases.atom` |
| Vikunja | native | `https://github.com/go-vikunja/vikunja/releases.atom` |
| Syncthing | native | `https://github.com/syncthing/syncthing/releases.atom` |
| The Lounge | native | `https://github.com/thelounge/thelounge/releases.atom` |
| PaperMC | native | `https://papermc.io/news/rss.xml` |
| PaperMC stable builds | bridge | `http://feed-bridge.news.svc.cluster.local:8080/paper.xml` |

PaperMC stable builds comes from the PaperMC Fill API; the bridge keeps the stable channel only
and lists each build's commits with links to the Paper repository.
| CrowdSec | native | `https://www.crowdsec.net/blog/rss` |
| Prometheus | native | `https://prometheus.io/blog/feed.xml` |
| Grafana | native | `https://grafana.com/blog/index.xml` |
| Loki | native | `https://github.com/grafana/loki/releases.atom` |
| Fluent Bit | native | `https://fluentbit.io/blog/index.xml` |
| K3s | native | `https://docs.k3s.io/blog/rss.xml` |
| Helm | native | `https://helm.sh/blog/rss.xml` |
| Ansible | native | `https://www.redhat.com/en/rss/blog/channel/red-hat-ansible-automation` |
| Pi-hole | native | `https://pi-hole.net/feed/` |
| n8n | native | `https://blog.n8n.io/rss/` |
| Traefik | native | `https://traefik.io/rss.xml` |
| NVIDIA GPU Operator | native | `https://github.com/NVIDIA/gpu-operator/releases.atom` |

The category follows the applications in `docs/how-it-works/applications.md`: each deployed
application that publishes a news or release feed is listed. Docker, Kubernetes and LiteLLM stay in
Dev because they are the operator's development tools too. Renovate uses its own release feed rather
than Mend's company blog; the feed publishes every patch and dependency bump, so its
`frss:filtersActionRead` line auto-reads releases whose notes have no `Features`, `Security` or
`BREAKING CHANGES` heading, leaving the feature and breaking releases unread. FreshRSS already
subscribes itself to its own release feed under Uncategorized, so it is not duplicated here.
WireGuard publishes no news feed; the helper exporters
and this repository's own charts (alert-relay, security-exporter, the docs site and the network
policies) have no upstream news source of their own.

PostgreSQL's general `news.rss` mixes third-party extension releases and community notices into the
project's announcements, so the set carries its two narrower official feeds instead: `pgsql.rss` for
PostgreSQL releases and `versions.rss` for the release notes of each supported version; the latter
fetches the linked release-notes page for the full notes. pgAdmin's GitHub release bodies are only
"Tag v9.20", so its feed now reads the documentation's release-notes index and keeps versions 9.20
onward, with the page body as the article.

## Sources with no feed

These were asked for and cannot be read officially today. Each one is a hole, not a substitute
through an aggregator.

| Source | Why there is no feed |
|---|---|
| Guild Wars 3 | No official site yet. ArenaNet announcements arrive in the Guild Wars 2 feed. |
| NieR | No active official news channel; the last game's site is dormant. |
| Twitch blog | `blog.twitch.tv` renders client-side and publishes no feed. |
| Gateron | Cloudflare answers 403 to non-browser clients on `/blog` and `/collections`. |
| Poncle | No official site feed; the Vampire Survivors and Vampire Crawlers Steam feeds carry the game announcements. |
| Free games ping (Epic Games Store, Amazon Luna Prime) | Neither store publishes a feed for its free-game claims, and both pages are JavaScript or behind Cloudflare. A ping needs a fetcher outside FreshRSS: Vikunja #1739. |
| WireGuard | No official news feed. |

## XPath selectors

Fourteen feeds read their items out of an HTML page; their selectors travel in the OPML itself, as
`frss:xPathItem*` attributes — the format FreshRSS writes on export and reads on import.

Importing the file is how the feeds are *created*: *Subscription management* → *Import / export* →
*OPML* → choose `hack/freshrss/feeds.opml` → *Upload*. That route skips a feed the instance already
holds, so it cannot change one that exists, and the API refuses to subscribe a page that is not a
feed. A selector edited in the file therefore reaches the instance through a delete and an OPML
import (see "Re-applying a setting after the OIDC switch" below). `verify` fetches each feed's
newest article and reads it through the selector, so a dead one shows up; `check` does not compare
selectors because the GReader API does not carry them.

| Feed | Item | Title | Link |
|---|---|---|---|
| Star Citizen comm-link | `//a[contains(@href,'/comm-link/transmission/')]` | `.//div[contains(@class,'title-holder')]` | `@href` |
| Squadron 42 | `//a[contains(@href,'/comm-link/transmission/') and contains(.,'Squadron 42')]` | `.//div[contains(@class,'title-holder')]` | `@href` |
| The Witcher | `//a[contains(@href,'/news/') and contains(@href,'-')]` | `normalize-space(.//div[contains(@class,'title')])` | `@href` |
| Cyberpunk | `//a[contains(@class,'c-news') and contains(@href,'/en/news/')]` | `normalize-space(.//h2)` | `@href` |
| Elite Dangerous | `//*[contains(@class,'__article-info')]//a[starts-with(@href,'/news/') and not(contains(@href,'/news/updates/'))]` | `normalize-space(.)` | `@href` |
| Anthropic / Claude | `//li[@data-listing-row][.//a[contains(@class,'_title-link')][contains(.,'Opus') or contains(.,'Sonnet') or contains(.,'Haiku') or contains(.,'Fable') or contains(.,'Mythos')]]//a[contains(@class,'_title-link')]` | `normalize-space(.)` | `@href` |
| Remedy Games | `//a[contains(@class,'news-card')]` | `.//p[contains(@class,'news-card_title')]` | `@href` |
| NVIDIA drivers | `//div[contains(@class,'article-comp-title')]/a[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'driver')]` | `.` | `@href` |
| Streamer.bot | `//a[starts-with(@href,'/changelogs/v')]` | `preceding::h2[starts-with(normalize-space(.),'Streamer.bot v')][1]` | `@href` |
| Zsh announce | `//a[starts-with(@href,'msg')]` | `.` | `concat('https://www.zsh.org/mla/announce/', @href)` |
| DeepSeek | `//a[contains(@class,'ds-news-hero-card') or contains(@class,'ds-news-list-item')]` | `.//h2 | .//h3` | `@href` |
| Z.ai / GLM | `//div[contains(@class,'update-container')]` | `concat(string(./div[1]/button), ' — ', normalize-space(.//*[@data-component-part='update-description']))` | `concat('https://docs.z.ai/release-notes/new-released#', @id)` |
| Command Code | `//div[starts-with(@id,'v') and .//span[contains(@class,'leading-relaxed')][contains(.,'GOAT')]]` | `concat(@id, ' — ', normalize-space(.//span[contains(@class,'leading-relaxed')][contains(.,'GOAT')]))` | `concat('https://commandcode.ai/changelog#', @id)` |
| pgAdmin | `//div[contains(@class,'toctree-wrapper')]//a[starts-with(@href,'release_notes_9_') and number(substring-before(substring-after(@href,'release_notes_9_'),'.html')) >= 20]` | `normalize-space(.)` | `@href` |

Star Citizen and Squadron 42 also carry `frss:xPathItemThumbnail`, read from the card's
`background-image` URL, so the card artwork is the article image without scraping the JavaScript-only
article page. Command Code carries `frss:xPathItemContent="."`, which stores the entry's own text
instead of an empty body.

Counts observed on 2026-12-18, from the live pages: Star Citizen 9, Squadron 42 1, The Witcher 12,
Cyberpunk 17, Elite Dangerous 12, Anthropic 1, Remedy Games 6, NVIDIA drivers
1, Streamer.bot 36, Zsh archive 137, DeepSeek 5, Z.ai / GLM 8, Command Code 2; pgAdmin 1 on
2026-12-29 (versions 9.20 onward).

Both news pages print the same story several times, so neither can be read with "every link that
looks like an article":

- **Elite Dangerous** repeats a story up to six times — a top ticker, a featured block, a card, a
  picture-only link and a "read more". The picture-only links carry no text, so FreshRSS fell back to
  the item id and showed `urn:sha1:…` as the title; it logged 19 invalid GUIDs. Taking only the links
  inside the card's `__article-info` block gives one entry per story, with its title, and the same
  rule drops `/news/updates/`, the patch notes the blog-and-news-only rule excludes.
- **Anthropic** repeats each card as a title link, a summary link, a category link and a duplicate
  title inside the collapsed details, and one picture-only link had no text (87 invalid GUIDs in the
  log). It also files the product announcement posts at the site root — `/claude-haiku-5-5`,
  `/claude-sonnet-5-5` — so a rule over `/news/` links dropped them without saying so. Each story is
  one `<li data-listing-row>`, and its title link is the only `_title-link` inside it: 24 stories,
  all of them, once each.
- **Star Citizen** took the whole anchor's text, so the title carried the
  card's type label, comment count and posted age. Its title expression now reads the card's title
  element alone.

`verify` reads every one of those expressions with `lxml`, including Elite Dangerous' container and
exclusion and Anthropic's attribute predicate on the `<li>`. A line that still ends `sel … unchecked`
means the item expression picked no link, so the folder needs a look after a redesign.

These are the brittle part of the set: a redesign empties them quietly, and `check` cannot see that —
the selector still matches the file. `verify` follows the first link the item expression picks and
reads that page through the full-content selector, so a dead selector shows as `sel … empty (path)`.
When the expression stops matching links, the same check prints `sel … unchecked` instead of
failing, so the item list itself still needs a look in the web UI after a redesign.

## Images and full articles

Two settings decide how much of a story you see, and they are separate.

**Thumbnails in the list** are a display preference of the account, not of the feed:
*Configuration* → *Display* → *Show article thumbnails* (`topline_thumbnail` in the user config,
one of `none`, `portrait`, `square`, `landscape`). It is on unless it was set to `none`; the
default is to show them. No API reaches it, so it is the one setting on this page that is not in
git.

**The article body** is per feed: FreshRSS fetches the article page and replaces the feed's summary
with the part of that page a CSS selector picks (a CSS selector is the rule a stylesheet uses to
target one element — `.entry-content` means "the element carrying the `entry-content` class"). The
selector travels in the OPML as `frss:cssFullContent`, so a rebuilt instance gets it from the file.

Twenty-two feeds carry a selector. Counts are read from the stored article body of each feed's newest
item; the fourteen feeds that carried a selector on 2026-12-17 come from `verify` on that day.

| Feed | Selector | Text taken from one article (characters) |
|---|---|---|
| Guild Wars 2 | `#content` | 8002 |
| Discord blog | `article` | 1289 |
| The Witcher | `article._6wrZ7G_content, div._6wrZ7G_details > img` | 1017 (plus the hero image) |
| Cyberpunk | `article#the-news` | 752 (plus its image) |
| Docker blog | `.entry-content` | 19351 |
| Kubernetes blog | `main` | 33662 |
| WSL2 | `.entry-content` | 5886 |
| Logseq blog | `article` | 9655 |
| Rise of Gunpla — new kits | `.woocommerce-product-gallery, .elementor-widget-woocommerce-product-title, .elementor-widget-woocommerce-product-price, .elementor-widget-woocommerce-product-stock` | 4 (plus the photos, title and price) |
| selfh.st | `article` | 14774 |
| Elite Dangerous | `main` | 2277 |
| Anthropic / Claude | `article` | 21272 |
| Remedy Games | `.w-richtext` | 475 |
| NVIDIA drivers | `.general-container-text` | 266 |
| Streamer.bot | `main` | 24281 |
| DeepSeek | `article` | 2063 |
| Neovim | `div.post-content` | 10817 (plus six images) |
| Zsh announce | `pre` | 912 |
| Mistral | `article` | 11380 (plus nine images) |
| pgAdmin | `div.pga-docbody` | 21605 |
| PostgreSQL changelog | `#docContent` | 41849 |
| PaperMC | `div.prose` | 11121 (plus six images) |

What it costs: one extra request per new article, made by the pod, so the source sees the cluster's
address rather than yours. What it breaks on: a redesign makes the selector match nothing, and the
symptom is in the log rather than the UI — FreshRSS writes `CSS content retrieval matched no
elements for feed …` once per article and stores the entry with an empty body. Elite Dangerous did
exactly that: 48 such lines in one refresh, because its article pages have no `#content` element.
`verify` is what catches it: it reads the newest article through the selector and exits 1 when the
extraction is empty, naming the page it read.

`verify` understands any CSS selector FreshRSS accepts — tags, ids, classes, descendant
combinators, attribute tests and pseudo-classes — through `soupsieve`. A selector `soupsieve`
cannot parse reports `unsupported` and fails the run.

Rise of Gunpla and The Witcher are the feeds whose selectors are comma lists. FreshRSS concatenates
every matched node, so one article carries the product gallery images, the title, the stock line and
the price for Rise of Gunpla, and the hero image and article body for The Witcher (the narrow image
selector leaves out the share icons). Images inside the selected nodes stay as `<img>` tags in the
stored article: full-content retrieval keeps them, so Neovim, Mistral, PaperMC, The Witcher and
Cyberpunk show their pictures without any separate image setting. Dispatch, RimWorld, Factorio and
Don't Starve Together are Steam feeds: their announcements already carry the images.

The feeds without a selector either carry the whole item in the feed already or have no server-side
article body. Steam's store announcements are already the whole text and carry their images.
Star Citizen's article is built by JavaScript, so the HTML the fetcher receives is empty; the RSI
feeds use the card image as thumbnail instead. Mistral is served as `text/plain`, so its URL needs
the force-feed marker even though it now also fetches the full article.

On the instance the twenty-two feeds carry these selectors. `apply` used to write them — it put the
file's `frss:cssFullContent` into the feed's *Retrieve full content* field — but it cannot since the
app moved behind OIDC: that form sits behind a login the instance no longer serves, and an OPML
import skips a feed it already holds. A selector edited in the file reaches the instance through a
delete and an import; see "Re-applying a setting after the OIDC switch" below.

## The settings the API cannot reach

The GReader API carries no feed attributes, so nothing in it sets an XPath selector or the CSS
selector of the article body. The web form that could is a plain POST at
`?c=subscription&a=feed&id=<feed>` behind a form login; under OIDC the app has no form login at all:
`auth_type` is `http_auth` and the app trusts the identity its proxy hands it. The sync script
therefore makes no web login attempt and covers subscriptions, labels, verification and state only.

### Re-applying a setting after the OIDC switch

Four things live on the feed row and nowhere else: the XPath expressions of an HTML+XPath feed, the
CSS selector of the article body, the poll interval (`frss:ttl`), and the `#force_feed` marker a
wrong `Content-Type` needs. The auto-read filters (`frss:filtersActionRead`) are the same: the
import writes them when it creates the feed. The GReader API sets none of them, and OPML import sets
all of them **but only for a feed it does not already hold** — `addFeedObject` returns as soon as
the address matches. So a setting that changes in the file reaches an existing feed by neither route.

The way through is to remove the row and let an import create it again:

```bash
uv run hack/freshrss_sync.py drop https://www.elitedangerous.com/news
kubectl -n news exec -i deploy/news-freshrss -- sh -c 'cat > /tmp/feeds.opml' < hack/freshrss/feeds.opml
kubectl -n news exec deploy/news-freshrss -- su www-data -s /bin/sh -c \
  'php /var/www/FreshRSS/cli/import-for-user.php --user vyrtualsynthese --filename /tmp/feeds.opml'
```

- `drop` unsubscribes every row whose address matches, fragment included, so it also clears a
  duplicate. What goes with the row is that feed's entries: the database is a cache of the file, and
  a re-created feed starts empty.
- The import must run as `www-data`. As root it leaves the SQLite file root-owned, and every later
  Apache request fails to write.
- The file has to be the current one. Importing a stale checkout is how the instance came to hold
  twenty feeds, a duplicate Mistral row and the old `#content` selector on 2026-11-19. A stale file
  also adds a second row for a feed whose address differs only by `#force_feed`, since the import
  matches on the address it is given; `check` reports the spare row as an extra and `apply --prune`
  removes it.
- After the import, refresh the feeds with
  `php /var/www/FreshRSS/cli/actualize-user.php --user vyrtualsynthese` as `www-data` if you do not
  want to wait for the cron, then run `check` and `state`. On 2026-12-17 the 88 feeds were imported
  and the refresh stored 3692 historical articles across them; the first poll of a new subscription
  carries that backlog.

Three specimens from that day. Mistral is served as `text/plain`, so its address carries
`#force_feed` and a row without it answers "A feed could not be found". Elite Dangerous moved its
article body out of `#content`; the file's `main` reads it. KBDfans was the third, and it left the
set on 2026-11-20 — see the next section.

## Feeds the instance cannot fetch

Three feeds answered a blank HTTP 500 from `subscription/edit` while the same URLs return a valid
feed from a workstation. The 500 was not a refusal: it is what the API answers when its own logger
cannot write. Behind it are two different problems: one is solved by a selector, the other ended
with KBDfans leaving the feed set.

### What the empty 500 hid

The 500 carried no message because FreshRSS logs API errors to
`/config/data/users/_/log_api.txt`, and that directory was missing from the data root on 2026-11-19,
although the image carries one. The logger's write fails, throws, and PHP dies mid-request before the
API can answer anything but an empty 500.

Restore it (the data root is `DATA_PATH`, `/config/data`) and the API answers `400 Bad Request`
instead, with the reason in that file:

```bash
kubectl -n news exec deploy/news-freshrss -- mkdir -p /config/data/users/_
kubectl -n news exec deploy/news-freshrss -- chown www-data:www-data /config/data/users/_
```

Check for the directory after the data root is rebuilt, and run those two commands if it is missing.
The PHP fatal that stands in for the message is in the pod log: the official image's Apache sends its
error log to stderr, so PHP messages reach stdout and Loki with everything else.

### Mistral: served as plain text

SimplePie, the parser FreshRSS fetches with, checks the response's `content-type` before parsing and
rejects `text/plain` even when the body is valid RSS. Mistral serves its feed that way, which is why
the same URL parses on a workstation and delivered nothing here. FreshRSS's escape is the
`#force_feed` marker at the end of the URL: it tells the parser to read the body without the check,
and the marker travels in the OPML, so a replay reproduces it. The subscription is
`https://mistral.ai/news/rss#force_feed`, and it held 94 entries on 2026-11-19.

### KBDfans: dropped, the shop refuses the pod's client

*New arrivals* was in the set from 2026-11-19 to 2026-11-20 and left with *restock*. The feed is
fine — a valid Atom feed of 25 entries, fetched with `200` by a workstation — but the shop refuses
the pod's own fetch, and every setting the instance has was measured and ruled out.

| Question | Answer |
|---|---|
| The fetcher's cURL | `libcurl 8.14.1`, `OpenSSL/3.5.7`, `http2_capable=yes` |
| What it negotiates | HTTP/2 (`http_version=3`) |
| The pod's egress | `80.14.57.209`, the same address the workstation uses |
| The shop's answer, `FreshRSS/1.30.4` user agent | `429`, 18 bytes, `local_rate_limited` |
| The shop's answer, no user agent | `403`, 6.9 kB block page |

Eight scheduled polls, 23:31 → 03:01 local time on 2026-11-19/20, thirty minutes apart, all `429`;
every other feed in the same runs answered `200` or `304`, and `state` printed `never` throughout.
FreshRSS asked on every cron run rather than every six hours because a poll interval only starts to
count after a success, so `frss:ttl` was never in play.

A refusal at that spacing is not a rate limit, and none of the levers fits: the address, the user
agent and the protocol are the same combination that the shop admits from the workstation. Asking
less often, changing the interval or setting a cURL option all fail to reach the one difference
left, which is how the client presents itself on the wire — the TLS and HTTP/2 fingerprint. That is
an inference, not a measurement, and no FreshRSS setting changes it.

So the collection is out. A fetcher whose client is not the pod's cURL — `changedetection.io`, or a
small job of its own — is Vikunja #463, and it stays a decision rather than pending work.

## Categories

`Jeux`, `Dev`, `IA`, `Boutiques`, `Veille`, `Homelab`. Nothing else; `Uncategorized` stays empty
except for the release feed FreshRSS subscribes itself to.
