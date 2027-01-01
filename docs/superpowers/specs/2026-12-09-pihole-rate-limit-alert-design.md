# Alert when Pi-hole rate-limits a client — design

> **Kind:** design · **Card** #1320 · **Status:** approved by the operator on 2026-12-09

## Why

On 2026-12-03 one Windows host was rate-limited by both edge Pis; every query from it (and from
WSL behind its NAT) was refused for roughly forty minutes, and only the operator noticed.
`pihole-exporter` runs, but nothing alerts, so the event was silent.

The exporter cannot see it: `/api/stats/summary` and `/api/info/metrics` carry no per-client
rate-limit state. The signal is in Pi-hole's own FTL log, `/var/log/pihole/FTL.log`, as
`Rate-limiting <ip> for at least <n> seconds` followed later by
`Ending rate-limitation of <ip>`. Verified against both Pis on 2026-12-09.

## What

Ship each edge Pi's FTL log to Loki, keeping only the rate-limit lines, and alert in Grafana when a
client is rate-limited. The alert names the client address.

## Goals

- A sustained rate-limit episode on either Pi raises an alert within one evaluation window.
- The alert names the client IP and the Pi it came from.
- A normal client raises no alert.
- The edge change is written once in the repo and rendered per host by `hosts-pi.sh`; the two Pis
  stay byte-identical where they already are.

## Non-goals

- Per-query history in Loki. The query log is high volume and is not shipped; only rate-limit lines
  are.
- Metrics for the resolver. This is an event, and Loki holds events.
- A Prometheus metric or a fork of `pihole-exporter`.

## Constraints

- The Pis are off-cluster and configured only by `ansible/pi/hosts-pi.sh`; there is no Ansible role
  for them.
- Loki authenticates nobody; the push route at `loki.kub.internal/loki/api/v1/push` is gated by a
  source allow-list in `cluster/helm/monitoring/loki/values.yaml`, which already names
  `192.168.1.22` and `192.168.1.38`. No new door.
- TLS is mandatory: the internal CA is installed at
  `/usr/local/share/ca-certificates/ashulab-internal-ca.crt` by `hosts-pi.sh monitor --ca`.
- Alerts live in Grafana's database (no PrometheusRule); `docs/reference/alerts.md` is their record.
- No floating image tags. Fluent Bit is pinned to the version the cluster already runs, `5.2.1`.

## Approaches

1. **Fluent Bit on each Pi → Loki → Grafana rule (chosen).** Fluent Bit is Apache-2.0, already the
   stack's log shipper, and light enough for a Pi. Reuses the existing push route and CA.
2. **Grafana Alloy on each Pi.** Same pipeline, but introduces a second log agent when Fluent Bit
   already does the job. Rejected.
3. **Extend or replace the exporter.** `Mosher-Labs/pihole6-exporter` (MIT) was checked and also has
   no rate-limit metric; forking `ekofr/pihole-exporter` means maintaining a third-party image fork
   plus a stateful log poll. Rejected.
4. **Textfile metric on the Pi.** A script polls the FTL API and writes a `node_exporter` textfile
   metric, read by Prometheus. No Loki, but a hand-rolled stateful poller where the maintained shipper
   fits. Fallback only.

## Decisions

- **Shipper:** Fluent Bit `5.2.1`, the same tag as `cluster/helm/monitoring/fluent-bit`, added to the
  edge compose. It tails `/var/log/pihole/FTL.log` (the pihole container exposes `/var/log/pihole` on
  the host), keeps lines matching `Rate-limiting|rate-limitation`, and pushes to
  `https://loki.kub.internal/loki/api/v1/push` with `tls.ca_file` set to the internal root.
- **Stream labels:** `job="pihole-ftl"`, `host="rbp0"|"rbp1"`. The config is rendered per host by
  `hosts-pi.sh`, like `Caddyfile`, so the compose file stays identical on both hosts.
- **Alert shape:** two rules in `homelab-core-fast` (60 s), because one LogQL query cannot express
  "one long episode OR three short ones" without a fragile cross-query join:
  - `PiholeRateLimitSustained` — a client rate-limited for at least 10 seconds in the last 5 minutes.
  - `PiholeRateLimitRepeated` — a client rate-limited at least three times in the last 5 minutes.
  Both `noDataState: OK`, `execErrState: OK`, severity `warning`, annotation `{{ $labels.client }}` on
  `{{ $labels.host }}`.
- **Sensitivity:** the default limit is 1000 queries/minute, so a one-second blip means a client
  sent more than 1000 queries in a minute — already abnormal. The 10-second floor keeps the alert
  quiet for a boundary blip while still catching the 2026-12-03 episode.

## What is left to the builder

- The exact wrapper|whole-task split is in the plan.
- The operator runs `sudo hosts-pi.sh setup rbp0` and `rbp1` after the merge, then the synthetic
  verification; the session cannot reach the Pis' root shell.
