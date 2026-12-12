# Security

> **In one line.** Five things keep this homelab closed: only a named list of hostnames answers the
> internet, every other route is gated to the LAN, one identity provider decides who a person is,
> no secret value is ever written into git, and one detector watches the web traffic that reaches the
> door.
>
> **Use it when** you are opening a route, wiring an app to sign-in, or working out whether something
> is exposed · **Verified** 2026-12-12 · **Kind:** explanation
>
> **Sources** `hack/check_exposure.py`, `hack/check-exposure.sh`, `docs/how-it-works/network.md`,
> `docs/how-it-works/identity.md`, `docs/secrets.md`, `kubectl/mcp-readonly-rbac.yaml`,
> `docs/runbooks/crowdsec.md`, `docs/runbooks/alert-relay.md`, `docs/reference/alerts.md`

The model is small on purpose. Every request arrives through the same router, from the same address,
whether it came from the house or from the internet, so the router cannot tell them apart: what keeps
an internal application internal is a route that says so. Everything below is a consequence of that.

**One front door.** The house router forwards 80 and 443 to one cluster address, and Traefik picks a
route by the `Host` header alone. A hostname therefore answers the internet whether or not its name
resolves publicly. The list of names allowed to answer is in `hack/check_exposure.py`, and every other
route must carry `kube-system-lan-only`.

**One front door, two layers.** A TCP or UDP route has no hostname to allowlist and cannot carry
`lan-only`, which is an HTTP middleware. Those pass by entry point instead: the four the router
forwards on purpose — Minecraft on `25565/TCP`, Syncthing on `22000` TCP and UDP and `21027/UDP` — are
named in `PUBLIC_L4_ENTRY_POINTS` in the same file, and any other layer-4 route is a violation, as is
one that names no entry point at all.

**One gate.** `kube-system-authentik-forwardauth` asks authentik about every request and is the
fallback for an app that cannot speak OpenID Connect itself. It is a gate, not an identity: every
browser that passes it arrives as the same visitor, which is why native sign-in is preferred.

**One identity.** authentik holds one account per person and the groups that decide what it may open.
Group membership is an access decision and is deliberately not in git.

**No secret in git.** A page names a Secret, its key and where its value came from. Values live in the
cluster and in the password manager, never in a file here.

**One detector.** CrowdSec reads the router's access log on `streaming` and authentik's sign-in log on
`nuc0`; a pattern it recognises becomes a decision (its instruction to refuse one address for a
while), and the firewall bouncer on `streaming` writes that decision into `nftables`, so a ban covers
every forwarded port rather than HTTP alone. It reads web requests only: the router's Minecraft
(`25565/TCP`) and Syncthing (`22000` TCP and UDP, `21027/UDP`) connections are enforced against but
never inspected, and their protection is protocol-native — the runbook's
[non-HTTP section](../runbooks/crowdsec.md#what-the-agent-does-not-see-the-non-http-ports) is the
measurement. Nine Grafana rules read that traffic, the sign-in
counts, the hosts' own logs and the door's posture; a critical one becomes a card on the board
through [the alert relay](../runbooks/alert-relay.md). [The CrowdSec
runbook](../runbooks/crowdsec.md) is how to read a ban and undo one.

Detection is live: the agent, the LAPI (the database of decisions that every enforcer reads), the
firewall bouncer, the AppSec component (the WAF, which refuses a request matching a known exploit and
only alerts on the broader rule set), the sign-in counters and the nine rules all run, and
`SecurityStackBlind` has been proved by stopping the detector. Three of its proofs have run: proof 5
showed on 2026-11-27, and again on 2026-12-08, that the community blocklist cannot insert a local
address, and proofs 8 and 9 on 2026-12-10 showed the WAF refusing a known exploit and a dead WAF
reaching a person. Proofs 1–4, 6 and 7 have not been run — that a real burst creates a decision, that
the kernel set refuses the address, that the scenario whitelist never decides a LAN address, that a
restart keeps the bans, that a failed sign-in becomes a decision, and that the out-of-band path sees a
probe — so those parts are what the code is meant to do, not a record of a ban.

## The pages

| Page | Answers |
|---|---|
| [What enforces what](enforcement.md) | each guarantee, what holds it, and the command that proves it |
| [The critical points](critical-points.md) | the handful of things that take the homelab with them if lost, and where their copies are |
| [The security baseline, 2026-11-24](security-baseline-2026-11-24.md) | what crosses each of the six boundaries today, what that costs, and the smallest fix |
| [Secrets](../secrets.md) | every Secret a chart expects, its keys, its consumer, where the value comes from |
| [Wire an application to authentik](../runbooks/authentik-apps.md) | the procedure for native OIDC, and the traps |
| [The internal CA](../runbooks/internal-ca.md) | the `*.kub.internal` certificate, its root and the restore drill |
| [The certificate store](../runbooks/acme-store.md) | the public certificates, the resolver and pruning |
| [CrowdSec: reading the bans, and undoing them](../runbooks/crowdsec.md) | what the detector reads, how a decision becomes a dropped packet, and which proofs have run |
| [Turning Grafana alerts into an investigation queue](../runbooks/alert-relay.md) | how a critical alert becomes a card, and how that card follows its fix |

## What this section does not cover

How a request travels — the router, the middlewares, the redirect twins — is
[network.md](../how-it-works/network.md). The groups, the sign-in sources and break-glass are
[identity.md](../how-it-works/identity.md). Which hostname carries which gate, as a table, is
[reference/routes.md](../reference/routes.md), and it is generated from the charts so it cannot lag.

What to do when one of the critical points is gone is the [Backups](../backup/README.md)
section's job: recovery is a backup question, not a security one.
