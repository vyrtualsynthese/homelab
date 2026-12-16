# Documentation

> **In one line.** The start-here page for this homelab: what the machines are, how a change reaches
> them, and where the answer to your question already lives.
>
> **Use it when** you are new to the cluster, or you cannot remember which page owns a subject ·
> **Verified** 2026-12-16, the rules' home 2026-12-01 · **Kind:** explanation
>
> **Sources** `mkdocs.yml`, `AGENTS.md`, the pages under `docs/`

## What this is

This is the documentation of one K3s homelab: four cluster nodes, two edge Pis, and the applications
they run. Everything authoritative about it lives here in `docs/`, and where a file elsewhere in the
repository disagrees with one of these pages, these pages win. The same files render as a site with
navigation and search at
[https://docs.kub.internal/homelab/develop/](https://docs.kub.internal/homelab/develop/).

## Five things worth remembering

Most of what looks strange at first follows from five rules. Each links the page that argues it.

1. **Every rebuilt workload is pinned** to a named machine, and a `local-path` volume is created on
   the machine its first pod landed on. [The machines](how-it-works/nodes.md)
2. **Configuration lives on `local-path`**: a directory on one machine's own disk. There is no
   replicated volume and no failover, so losing that disk loses the data.
   [Where the data lives](how-it-works/storage.md)
3. **GitOps is the only door for applications.** A merge to `develop` is a deployment; a hand edit is
   drift that gets reverted. [GitOps](how-it-works/gitops.md)
4. **Every non-public route carries `lan-only`.** The house router forwards 80 and 443 to the cluster
   and Traefik routes on the `Host` header alone, so a route without the gate answers the internet.
   [Network](how-it-works/network.md)
5. **Native SSO first.** An app that speaks OIDC uses it. The forward-auth gate treats everyone who
   passed as the same person, so it is the fallback, not the default. [Identity](how-it-works/identity.md)

## Four ways in

| I want to… | Start here |
|---|---|
| **Understand** the place | [The homelab in one page](how-it-works/README.md), then the topic pages it lists |
| **Operate** it: a change, a rollback, a pod that will not start, a procedure | [Running it](running-it/README.md) is the intention table, and [every procedure](runbooks/README.md) is the shelf behind it |
| **Face a loss**: a file, a database, a node, the whole cluster | [Backups](backup/README.md) — what leaves the house every night, what it would cost to lose the rest, and the page per scenario |
| **Check a fact**: is this hostname public, which chart do I copy, who can sign in where | [Reference](reference/README.md), where the tables are, each one dated and regenerable |

Two subjects are read before touching them rather than after: [Security](security/README.md) for what
keeps the place closed, and
[the rules these pages obey](https://github.com/vyrtualsynthese/handbook/blob/main/docs/sessions/documentation-rules.md)
for how a page is written and edited.

Work is not on this list because it is not a page: the board at
[vikunja.kub.internal](https://vikunja.kub.internal) is the state of the work, and when a plan's checkboxes
and the board disagree, the board wins. [Plans and specs](agent-work.md) indexes this repository's
folder, and [the board's rules](https://docs.kub.internal/handbook/sessions/board-and-worktrees/) say
how a card is written.

## The map

| Subject | Page | It answers |
|---|---|---|
| Nodes | [The machines](how-it-works/nodes.md) | which machines exist, what each is for, what a dead node takes with it |
| Hosts | [The Ansible layer](how-it-works/ansible.md) | what each host owns outside the cluster, the roles that change it, and how a new host is prepared |
| Storage | [Where the data lives](how-it-works/storage.md) | `local-path` against NFS, claim naming, what a lost disk costs |
| Backups | [Backups](backup/README.md) | what leaves the house nightly, what it would cost to lose, and the page for each loss |
| Identity | [Who gets in](how-it-works/identity.md) | authentik's job, the three groups, and how a route is protected |
| Monitoring | [What watches the cluster](how-it-works/observability.md) | metrics and logs, the dashboards, where alerts go, the known holes |
| LAN | [The LAN and its firewalls](how-it-works/lan-and-firewall.md) | the router, the two switches, the flat `/24` and what each host's firewall admits |
| Media | [The media pipeline](how-it-works/media.md) | from finding releases to playback, the storage paths, the two book apps |
| Minecraft | [Rejoindre le serveur](how-it-works/minecraft-onboarding.md) | version, adresse, accès whitelist, règles et mods client pour les joueurs |

Two pages finish the set: [Applications](how-it-works/applications.md) is the catalogue — every
application with its node, route and protection — and
[Why the estate is shaped this way](https://github.com/vyrtualsynthese/handbook/blob/main/docs/estate/why-it-is-shaped-this-way.md)
explains what failed in 2026 and which constraints became the five rules above.

## Which page owns which question

[The rules](https://github.com/vyrtualsynthese/handbook/blob/main/docs/sessions/documentation-rules.md)
say a fact has one home and is otherwise stated by link. This table is this repository's own tree,
which is why it is here and not with them.

| The question | The page | Kind |
|---|---|---|
| Why is the cluster shaped this way? | [why-it-is-shaped-this-way](https://github.com/vyrtualsynthese/handbook/blob/main/docs/estate/why-it-is-shaped-this-way.md) | explanation, in the handbook |
| Which machine runs this application? | [applications.md](how-it-works/applications.md) | reference |
| Is this hostname reachable from outside, and what gates it? | [routes.md](reference/routes.md) | reference, generated |
| Who signs in to what, and how? | [sso-applications.md](reference/sso-applications.md) | reference |
| How does a request reach an application? | [network.md](how-it-works/network.md) | explanation |
| What does a host's firewall allow, and what does `ufw` never see? | [lan-and-firewall.md](how-it-works/lan-and-firewall.md) | explanation |
| Where does a secret come from? | [secrets.md](secrets.md) | reference |
| What is backed up, and when? | [backups.md](how-it-works/backups.md) | explanation |
| What is broken right now? | [every-day.md](running-it/every-day.md) | how-to |
| Why was this decided? | [the decision records](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/index.md) | record |

## The four kinds of page

Every page under `docs/` is one of four kinds — explanation, how-to, reference, record — and the kind
is in its opening blockquote. [The rules](https://github.com/vyrtualsynthese/handbook/blob/main/docs/sessions/documentation-rules.md)
are the handbook's, because they bind every repository, and they say what each kind is and who may
edit it. This page does not restate them.

What holds here is the check: the banner that declares the kind is read by `hack/check-docs.sh`, so a
page that is none of the four is a page that has not decided what it is, and the check says so.

## Freshness

A page carries the date it was last verified and the files it was written from, and a record is not
edited after the day it was written — both are
[the rules](https://github.com/vyrtualsynthese/handbook/blob/main/docs/sessions/documentation-rules.md).
What follows from them here: the audit set is records, so read their date before trusting a claim
about what is running. No page lists counts — [Every day](running-it/every-day.md) asks the cluster
instead.
