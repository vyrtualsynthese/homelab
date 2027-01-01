# A client gets REFUSED from Pi-hole: clear the rate limit, then stop the loop

> **In one line.** One host loses all DNS because Pi-hole's per-client rate limiter blocked it, not
> because a setting is wrong: read the FTL log to confirm the block, find what on that host is
> flooding queries, stop it, then restart the resolver to clear the in-memory limiter.
>
> **Use it when** one host on the LAN loses DNS while the others resolve normally, `nslookup` from it
> answers `REFUSED`, or `PiholeRateLimitSustained` / `PiholeRateLimitRepeated` names a client ·
> **Verified** pending — the reads and the API calls were checked against both edge Pis on
> 2026-12-11; no live lockout has been cleared with this page yet · **Kind:** how-to
>
> **Sources** [`reference/alerts.md`](../reference/alerts.md) (the two rules and the FTL line shape),
> [`observability-conventions.md`](../observability-conventions.md) (the FTL stream in Loki),
> `ansible/pi/hosts-pi.sh` (the rate limit and the two Pis), and `mkdocs.yml`.

The failure looks like a Pi-hole fault. The dnsmasq-style line `config error is REFUSED` in
`/var/log/pihole/pihole.log` reads like a misconfiguration, and the query log going quiet reads like
the client stopped asking. Neither is true. This is Pi-hole's **rate limiter** (a per-client budget of
queries per interval, held in memory): a client that spends it is answered `REFUSED` and its queries
are not further processed, so they never reach the query log. The log going quiet is the symptom.

The budget on both edge Pis is 10000 queries per 60 seconds (`dns.rateLimit.count: 10000`,
`interval: 60`). The 2026-12-03 outage was one Windows host that tripped it on both Pis, and it took
about forty minutes to diagnose because the line that names the cause, `Rate-limiting <ip>`, is in
`/var/log/pihole/FTL.log` and nowhere else.

## Preconditions

- You know which client lost DNS. The alert names its address; otherwise it is the host whose own
  `nslookup` answers `REFUSED`.
- You can reach both edge Pis — `192.168.1.22` (`rbp0`) and `192.168.1.38` (`rbp1`) — and you hold
  their app passwords as `PIHOLE_RBP0_API_KEY` and `PIHOLE_RBP1_API_KEY` in
  `~/.config/secrets/homelab.env`.
- You can reach the affected host with a shell, or its owner can run the commands in Step 3.

Check that a panel answers before you start. A `401` means it is reachable and you have not
authenticated yet, which is what you want here:

```bash
curl -sk -o /dev/null -w '%{http_code}\n' https://192.168.1.22/api/info/version
```

A timeout or a refused connection means the Pi is down, which is a different failure and not this
page.

## Step 1 — Confirm the rate limiter, on each Pi

The rate limiter is per Pi, so a client can be blocked by one and not the other. Read the FTL log
through the API. Each call opens a session, reads the log tail, then deletes the session, because a
panel keeps only a handful of sessions at a time.

```bash
set -a; . ~/.config/secrets/homelab.env; set +a

# rbp1: HOST=192.168.1.38 and KEY=$PIHOLE_RBP1_API_KEY
HOST=192.168.1.22
KEY=$PIHOLE_RBP0_API_KEY

SID=$(curl -sk -X POST -H 'Content-Type: application/json' \
  -d "{\"password\":\"$KEY\"}" "https://$HOST/api/auth" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["session"]["sid"])')

curl -sk -H "X-FTL-SID: $SID" "https://$HOST/api/logs/ftl?limit=5000" \
  | python3 -c 'import sys,json,datetime
for entry in json.load(sys.stdin).get("log") or []:
    message = entry["message"]
    if "ate-limit" in message:
        stamp = datetime.datetime.fromtimestamp(entry["timestamp"], datetime.UTC)
        print(stamp.isoformat(), message)'

curl -sk -X DELETE -H "X-FTL-SID: $SID" "https://$HOST/api/auth/session/$SID" -o /dev/null
```

The three lines you may see, and what each means:

| Line in `FTL.log` | Meaning |
|---|---|
| `Rate-limiting 192.168.1.77 for at least 44 seconds` | the client spent its budget and is blocked for the rest of the interval |
| `Still rate-limiting 192.168.1.77 as it made additional 5007 queries` | it kept querying while blocked; each such line pushes the block to the end of the next interval |
| `Ending rate-limitation of 192.168.1.77` | the block lifted by itself because the client fell below the budget for a whole interval |

If a client is blocked but no `Rate-limiting` line names it, this is not the failure. A blocked domain
is answered `REFUSED` too, but it appears in the query log with its status; an upstream fault hits
every client, not one.

## Step 2 — Read the address and the time from the line

Take the IP from `Rate-limiting` and the timestamp beside it. That is the address Pi-hole saw, which
is not always the machine that flooded it: a virtual machine behind NAT, including WSL behind its
Windows host, appears as the host's address. Note when the block began so you can match it against the
host's own activity in Step 3.

From the affected host, the reply is the confirmation:

```bash
nslookup example.com
```

`** server can't find example.com: REFUSED` is a reply from the resolver, not a timeout and not a dead
network. Other LAN clients resolving normally is the tell for a per-client limiter.

## Step 3 — Find what is flooding, on the client host

The client sent more than 10000 queries in a minute, so something on it is looping. On a Linux host:

```bash
top -b -n1 -o %CPU | head -20
sudo ss -tunp | grep ':53'
```

- `top` shows the process burning CPU: a stuck resolver, a container restarting in a loop, or an
  application retrying a name with no backoff.
- `ss -tunp` shows which process holds the sockets to port 53 (`-p` needs root). A container's socket
  belongs to its host-side process, so map it back with `docker top <container>` or
  `sudo crictl ps` on a node.
- Watch the queries leave and read the name that repeats:
  `sudo tcpdump -ni any udp port 53 -c 50`.

On Windows, which was the 2026-12-03 case:

```powershell
Get-Process | Sort-Object CPU -Descending | Select-Object -First 15 Name, Id, CPU
netstat -ano | findstr :53
```

Match the PID in Task Manager's **Details** tab, and use Resource Monitor's **Network** tab to see
which process owns the DNS traffic. Check a WSL distro separately with the Linux commands above: its
queries reach Pi-hole as the Windows host's address.

Common loops are a browser or VPN client probing DNS-over-HTTPS fallback, a container whose resolver
points at the LAN and restarts every few seconds, and a service retrying a mistyped name with no
backoff.

## Step 4 — Stop the loop

Stop the thing that is flooding, not just the symptom: stop the service, end the stuck client, or
correct the setting that makes it retry. A process that restarts with the same configuration trips the
limiter again within the minute, and the 2026-12-03 host did exactly that until the loop itself was
found.

Do not raise `dns.rateLimit.count` to make the problem go away. A genuine loop still crosses a larger
budget, and a raised limit only lets more unwanted queries through before it blocks. The limit is
rendered by `ansible/pi/hosts-pi.sh`, so a change made in the panel is overwritten the next time
`setup` runs; change the script if the budget genuinely has to move.

## Step 5 — Clear the limiter

The block is held in FTL's memory for the current interval, so it can lift on its own within 60
seconds. To clear it at once, restart the resolver. Its configuration is re-read, and the rate window
starts again.

```bash
# Use the same HOST and SID as Step 1.
curl -sk -X POST -H "X-FTL-SID: $SID" "https://$HOST/api/action/restartdns"
```

`/api/action/restartdns` is a destructive call, allowed on both Pis because
`webserver.api.allow_destructive` is `true`; if it answers `403`, that setting has been turned off and
the command line below does the same restart. On the Pi, `pihole restartdns` is equivalent.

Restart both Pis if both logged the client. LAN clients list both resolvers, so a restart on one
leaves the other answering; the restart itself lasts a second or two.

## Verify

- From the affected client, `nslookup example.com` answers with an address, not `REFUSED`.
- On each Pi that blocked it, the FTL log shows `Ending rate-limitation of <ip>` after the restart,
  and no new `Rate-limiting` line for that client.
- Pi-hole's dashboard starts counting the client's queries again.
- `PiholeRateLimitSustained` and `PiholeRateLimitRepeated` clear within their five-minute window.
- Every other LAN client resolved throughout. If they did not, the fault is not per-client and this
  page does not apply.

## Rollback

This page changes nothing on the Pi except the resolver restart, which reverses itself: FTL comes
back with the configuration it had. If you stopped a service on the client, start it again once its
configuration is corrected. If you changed the rate limit in a panel, restore it in
`ansible/pi/hosts-pi.sh` and re-render that Pi rather than leaving the panel value to be overwritten
silently later.
