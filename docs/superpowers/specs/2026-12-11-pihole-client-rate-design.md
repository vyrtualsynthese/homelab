# Per-client query rate from the edge Pi-holes — design

> **Kind:** design · **Card** #1450 · **Status:** approved by the operator on 2026-12-11

## Why

Card #1322 raised each Pi-hole's per-client limit to 10000 queries a minute. That left a blind
spot: the two refusal alerts (`PiholeRateLimitSustained`, `PiholeRateLimitRepeated`) fire only once
FTL has already refused a client, so a host between the measured peak (176 queries/min for the
busiest ordinary client) and 10000 loads the Pi silently. Prometheus holds no per-client rate:
`pihole-exporter` publishes `pihole_request_rate` per Pi and `pihole_top_sources` per client, but
the latter is a **24-hour rolling count**, not a rate — a client at a steady rate changes it by
nothing, so `rate()` and `delta()` both read zero.

The exact record is FTL's long-term query database, `/etc/pihole/pihole-FTL.db`, whose `queries`
view carries one row per query with its client address and Unix timestamp.

## What

Publish one gauge per client, `pihole_client_queries_per_minute`, from each edge Pi through the
node-exporter textfile collector it already runs, and show it on a panel with one warning rule for a
sustained rate near the limit. The refusal alerts stay the primary signal.

## Goals

- A panel shows each client's queries per minute, one series per Pi, for both Pis.
- A client held at 5000 queries/min appears at 5000 within a few minutes.
- A sustained rate above half the limit raises one warning; the refusal alerts are untouched.
- No new cluster workload, image, secret or scrape job.

## Non-goals

- Per-query history in Loki. Card #1320 rejected shipping the query log; this reads counts only.
- A change to `pihole-exporter` or a third-party fork.
- A Prometheus scrape-job change: the two Pis are already static jobs on node-exporter `:9100`.

## Approaches

1. **Node-exporter textfile on each Pi (chosen).** The Pis already run node-exporter with
   `--collector.textfile.directory=/var/lib/node-exporter/textfile` and already write
   `pi_backup.prom` there; Prometheus already scrapes `rbp0`/`rbp1` on `:9100`. A new
   `hosts-pi.sh rate` oneshot counts the FTL database into `pihole_client_rate.prom` every minute.
   This is the repository's own pattern for a host metric, and it adds no process, image or
   dependency: `python3` and `sqlite3` are already required by the script.
2. **`subtlepseudonym/pihole-exporter`.** Counts clients straight from the FTL database and is the
   closest fit, but the repository has **no licence file**, so it is not open source and cannot be
   adopted.
3. **`bazmonk/pihole6_exporter` (GPL-3.0).** Exports `pihole_query_client_1m` from `/api/queries`,
   but it is beta, ships as a Python script and systemd unit with no image, needs the API password
   from a secret, and polls the authenticated API once a minute where a local `COUNT(*)` is exact
   and cheaper. Its age (last push 2025-07) and "currently in beta" line make it a fallback, not a
   first choice.
4. **Count the log stream.** Pi-hole does not log every query to `FTL.log`; shipping `pihole.log`
   would put every client's every domain into Loki, which #1320 rejected as a privacy and volume
   cost.
5. **An in-cluster exporter.** Needs a new image built or a fork maintained, and the app password
   secret belongs to the operator. More moving parts than the textfile the Pis already serve.

## Decisions

- **Producer:** a new `hosts-pi.sh rate` subcommand, run by a `pihole-client-rate.timer` every
  minute. It opens the database read-only (`file:…?mode=ro`) as the existing `stage_sqlite` does.
- **Window:** the minute ending 60 seconds before the run, `[now-120, now-60)`. FTL flushes to disk
  every `database.DBinterval` (default 60 s), so the newest minute on disk can be up to a minute
  old; this window is always fully flushed and is exactly one minute wide, so the count *is* the
  rate. The cost is a one-to-two-minute lag, which a sustained-rate alert does not notice.
- **Metric:** `pihole_client_queries_per_minute{client="<address>"}` gauge, one series per client
  seen in that minute, plus `pihole_client_rate_last_update_timestamp_seconds` for freshness. The
  file is rewritten whole each run, so a client that stops disappears.
- **Pi identity:** the existing static job's `job="rbp0"|"rbp1"` label already names the Pi, so the
  metric carries only `client`; a panel splits by `job` when it needs the Pi.
- **Panel:** a new row on **Homelab · Network** (internal), `topk(10, pihole_client_queries_per_minute)`
  by client and job. Not the Showcase board: per-client addresses and names are not public.
- **Alert:** `PiholeClientRateHigh`, `avg_over_time(pihole_client_queries_per_minute[5m]) > 5000`
  for 2 minutes, warning, in `homelab-core-fast`, naming the client and Pi. 5000 is half the limit.
- **No Prometheus change.** The textfile collector is already served and scraped; the series appear
  under the existing `rbp0`/`rbp1` jobs.

## What is left to the builder

- Exact SQL, atomic write and the test fixtures are in the plan.
- The operator runs `sudo hosts-pi.sh setup rbp0` and `rbp1` after the merge, then the synthetic
  5000/min client; the session cannot reach the Pis' root shell.
- The Grafana panel and rule are created live by the session and recorded in `docs/reference/`.
