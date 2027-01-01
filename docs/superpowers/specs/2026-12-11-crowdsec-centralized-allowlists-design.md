# CrowdSec: the blocklist whitelist moves to centralized allowlists

Date: 2026-12-11
Decided by: the operator (card #933, identifier #640), on the recommendation in this document
Status: decided

## Intent

`api.server.capi_whitelists_path` is the file that keeps the CAPI community blocklist from inserting a
LAN, tunnel, pod or node address. Upstream deprecates it in favour of **centralized allowlists** (an
IP/ranges list held in the LAPI database, created with `cscli allowlists`), and the LAPI logs the
deprecation warning every two hours. This record settles whether to migrate or keep the file with an
end date. The decision is **migrate**, and the file goes.

## The decision

- One centralized allowlist, `homelab-lan`, holds the four node IPs and the four ranges the
  postoverflow whitelist names.
- `config.capi_whitelists.yaml` and `config.yaml.local`'s `api.server.capi_whitelists_path` are
  removed.
- The postoverflow whitelist `config.postoverflows.s01-whitelist` stays. It carries the human reason
  and the address test, and the allowlist now covers the same local alerts as a second, engine-level
  control.
- The address list stays in git as a **record**, not as enforcement: the runbook carries the exact
  `cscli` commands, and a test fails when that record and the postoverflow whitelist disagree.
- The formal decision record is a handbook page written by a handbook session; this card files a
  linked handbook card rather than writing across repositories.

## Why

- Upstream's direction is explicit; the key is deprecated, not removed, and a future release removes
  it. Keeping it is a postponement, not a decision.
- The allowlist filters blocklist inserts **and** local alerts, so it is the one mechanism the feature
  is designed for. The current design needs two files for two paths.
- The list lives in `crowdsec.db`, which the backup matrix already copies nightly as sqlite
  (`crowdsec-db-pvc`), so a rebuild restores it. That is the mitigation for "state outside git".
- Measured today: CrowdSec `1.8.3`, chart `0.24.3`, `cscli allowlists list` empty, the deprecation
  warning present.

## What it costs if it is wrong

- **The WAF stops inspecting the LAN.** An allowlisted address never gets a decision, whatever its
  origin, and its requests skip AppSec/WAF and bot detection, where today only blocklist inserts are
  filtered. This is accepted: the LAN is already whitelisted from bans, and the WAF's threat model is
  the public sign-in route from outside. The WireGuard tunnel (`10.8.0.0/24`) is inside the bypass
  too, so a roaming laptop is treated as inside the LAN — the wide half of the trade. It is a posture
  change and is written down here so a later reader can reverse it.
- **The list is state outside git.** If the database is lost and the backup is not restored, the
  filter is absent until the runbook commands are re-run. The runbook step, the drift test and the
  backup row are the three things that make that recoverable.
- A decision already in the table is not retroactively removed, which is why proof 5 reads the list
  and not a count.

## Approaches considered

| | What it does | Trade |
|---|---|---|
| **A (chosen)** | Migrate to a centralized allowlist; keep the addresses in git as a record | Upstream-supported, one control; LAN skips the WAF, list outside git |
| B | Keep the deprecated file with an end date | Keeps WAF inspection and a reviewable diff; still deprecated and breaks on removal |
| C | Drive the allowlist from git with a sync hook/Job running `cscli` | Git stays authoritative; a custom script the chart does not ship, and two writers to one DB |

A was chosen because it is the established mechanism and the WAF bypass is consistent with the trust
already placed in the LAN. B was rejected as a postponement; C as custom tooling the stack does not
need.

## The how

1. **Live first.** Create `homelab-lan` and add the eight values on the running LAPI, then
   `cscli allowlists inspect homelab-lan` to prove it. The order matters: create before the git
   removal, so there is no window where neither control is active.
2. **Chart.** Delete the `capi_whitelists.yaml` block and the `capi_whitelists_path` key, and correct
   the postoverflow comment that calls the file its second copy.
3. **Runbook.** Proof 5 becomes: `cscli allowlists inspect homelab-lan` names the eight values, and
   `cscli decisions list --origin CAPI -o json` still holds none in the four ranges. Add the re-create
   commands as the rebuild step, with the WAF-bypass note.
4. **Tests.** Replace the three CAPI-file tests with: the runbook's recorded list matches the
   postoverflow whitelist, and `capi_whitelists_path` is absent from `config.yaml.local`.
5. **Handbook.** File one linked decision-record card. This session does not write the handbook.

## Left to the builder

- The exact runbook block and test names.
- Whether the postoverflow whitelist is worth keeping once the allowlist covers local alerts; the
  design says keep it for the reason text and the redundancy, and this is a builder call.
