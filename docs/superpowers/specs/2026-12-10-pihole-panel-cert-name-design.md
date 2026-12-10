# The Pi-hole panel certificate names both of its names

> **In one line.** Each Pi-hole leaf also vouches for `pi.hole`, FTL's default `webserver.domain`, so
> neither panel reports `CERTIFICATE_DOMAIN_MISMATCH` and `pihole.settings` stays one file for both
> hosts.
>
> **Kind:** design · `ansible/pi/README.md` §"Pi-hole's panel and API certificate" is the reference
> the change updates.

Date: 2026-12-10 · Board card: [/tasks/1506](/tasks/1506)

## What is wrong today

Pi-hole v6 terminates TLS itself on 443 and reads one combined PEM, `certs/pihole.pem`. Each leaf is
issued with `hack/internal-cert.sh --host pihole-rbpX.kub.local`, which puts exactly one name in it.
FTL's `webserver.domain` is still its default, `pi.hole`, and at every start FTL compares the two: the
certificate does not vouch for `pi.hole`, so both panels hold one `CERTIFICATE_DOMAIN_MISMATCH` message
(measured 2026-12-10 through `/api/info/messages` on both). `hack/check_pihole_parity.py` prints
`result: OK`, so this is not drift — it is the intended state warning about itself.

## Goal

Both panels' `/api/info/messages` lists no `CERTIFICATE_DOMAIN_MISMATCH`, and
`python3 hack/check_pihole_parity.py` still prints `result: OK`.

## Non-goals

- `webserver.domain` stays FTL's default and stays out of `pihole.settings`; the file remains
  byte-identical on both hosts.
- The VPN leaf (`certs/tls.pem`, Caddy on 8443) is untouched.
- No change to the panel's port, ACL or certificate path.

## Approaches

1. **Set `webserver.domain` per host** (`pihole-rbpX.kub.local`). Truthful config, but `pihole.settings`
   stops being one file: the template gains a placeholder, `desired_pihole_settings` takes the host, and
   the parity check must render per host and skip that key in the panel-to-panel comparison. A browser
   at `https://pi.hole` still gets a name error.
2. **Put `pi.hole` in both leaves' SAN** (chosen). The certificate lists every name the panel answers
   on; the settings file stays one file; both names verify. Costs a re-mint, two copies, two `setup`
   runs and two new pins.
3. **Accept the warning.** Rejected: a permanent warning on both panels is what hides the next real
   one.

## Decision

Approach 2, chosen by the operator on 2026-12-10. The certificate is the place that lists a service's
names, and it buys the fix without spending the single-file invariant the reconciler exists to protect.

## The how

- `hack/internal-cert.sh` gains a repeatable `--alt NAME`, valid with `--host`: each value is appended
  to that leaf's `subjectAltName` as `DNS:NAME`. The cluster leaf is not affected.
- The two Pi-hole leaves are re-minted as
  `hack/internal-cert.sh --host pihole-rbpX.kub.local --alt pi.hole`, combined into `pihole.pem`
  (certificate then key) and copied to `~/dockers/certs/pihole.pem` on each host. The container reads
  the file as uid 1000, which is `vronteix`, so the copy keeps that ownership until `setup` re-hands it.
- `sudo ./hosts-pi.sh setup rbp1` then `rbp0`, one at a time, is the operator's step: `sudo` is not
  passwordless on the Pis, and the second resolver must be healthy while the first restarts.
- After each restart, `hack/pihole/rbpX.pem` is re-exported from the served certificate and committed —
  the parity check pins each leaf deliberately.
- `ansible/pi/README.md`, `docs/runbooks/internal-ca.md`, the `pihole.settings` comment and the two
  `hosts-pi.sh` hint strings name the new command so the next mint reproduces it.

## What is left to the builder

The exact comment wording, and the tests: one end-to-end check of `--alt` in
`hack/tests/test_internal_cert.py` (run the script in a temporary directory, then read the SAN back with
`openssl`), plus the existing text checks.
