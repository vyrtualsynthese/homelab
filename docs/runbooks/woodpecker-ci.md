# Woodpecker CI

Date: 2027-01-01 · **Verified** — prerequisites applied to `ovh-box-1`, server not yet deployed

> **In one line.** Woodpecker runs on the public VPS `ovh-box-1`, reached at `https://ci.ashudev.com`
> through Caddy on 80/443, and runs this repository's own `hack/check-all.sh` for pull requests.
>
> **Use it when** the CI host must be rebuilt, the GitHub sign-in or a webhook needs its credentials
> re-entered, or the Woodpecker server is being deployed for the first time ·
> **Verified** 2027-01-01 · **Kind:** how-to
>
> **Sources** cards #2251, #2252 and #2273, `ansible/roles/docker/`, `ansible/roles/caddy/`,
> `ansible/roles/firewall/vars/main.yml`, `.woodpecker.yml`, `docs/secrets.md`

## What is already in place

Card #2252 prepares the host and stops before the Woodpecker server and agent are started. Ansible
owns everything below; nothing here is clicked out in the OVHcloud console.

- `docker`: Docker Engine and the Compose plugin from Docker's apt repository, pinned to the same
  release bands as `ansible/pi/hosts-pi.sh`. `daemon.json` publishes container ports on loopback by
  default and leaves IPv6 off for the bridge.
- `DOCKER-USER` guard: a oneshot systemd unit re-applies the guard on boot, after every Ansible
  run, before `dockerd` starts (drop-in `ExecStartPre`), when Docker restarts (`PartOf`), and when
  the `ufw` unit starts or stops. It lets containers reach the internet, drops any route from a
  container to the house LAN or the reserved tunnel range (`10.200.0.0/24` until card #2273 owns
  the tunnel), and drops forwarded traffic that entered from outside. A published port bound to
  `0.0.0.0` cannot bypass `ufw`. A direct `ufw reload` or `ufw reset` flushes user chains, so run
  `systemctl restart docker-firewall-guard` afterwards. Never publish a container on `0.0.0.0:80`
  or `0.0.0.0:443`: Docker's DNAT would take those ports from Caddy.
- `firewall`: on `external`, `ufw` allows only rate-limited SSH and 80/443 from anywhere, denies
  routed traffic, and has no 51820/udp rule. That port belongs to the tunnel card #2273.
- `caddy`: terminates TLS for `ci.ashudev.com` on 80/443 and proxies to `127.0.0.1:8000`, where the
  Woodpecker server will publish its port. Caddy requests the certificate when the name resolves to
  `ovh-box-1`.

DNS for `ci.ashudev.com` and the repository's branch protection are infrastructure-repository
changes, not this repository's.

## Credentials the operator must create

No value is in this repository; the inventory is [Secrets](../secrets.md), under
"Host-held secrets on ovh-box-1".

1. Create the GitHub OAuth app at GitHub → Settings → Developer settings → OAuth Apps. Set the
   authorization callback URL to `https://ci.ashudev.com/authorize`. Record its Client ID and
   generate a Client Secret.
2. File these in the vault note `homelab-host-ovh-box-1-woodpecker`:
   - `WOODPECKER_GITHUB_CLIENT` — the OAuth app's Client ID.
   - `WOODPECKER_GITHUB_SECRET` — the OAuth app's Client Secret.
   - `WOODPECKER_AGENT_SECRET` — a random shared token for server and agents.
   - `WOODPECKER_WEBHOOK_SECRET` — a random secret GitHub signs webhook deliveries with.

The Woodpecker server is configured with `WOODPECKER_GITHUB=true`,
`WOODPECKER_GITHUB_CLIENT=$WOODPECKER_GITHUB_CLIENT`,
`WOODPECKER_GITHUB_SECRET=$WOODPECKER_GITHUB_SECRET`, `WOODPECKER_AGENT_SECRET`, its database
settings, and `WOODPECKER_HOST=https://ci.ashudev.com`; the agent uses the same agent secret and
connects only to the server. The compose file publishes the server on `127.0.0.1:8000` so Caddy
reaches it and nothing else does.

## Deploy the server and agent

This is the remaining step of card #2252. Start from a clean worktree on `develop`:

```bash
cd ansible
make check --limit ovh-box-1
curl -fsS https://ci.ashudev.com/ | head
```

Then add the Woodpecker compose stack under the repository's review path, with the environment
loaded from a root-owned `0600` file on the host that is not committed. Verify after starting:

```bash
docker compose ps
curl -fsS https://ci.ashudev.com/ | head
```

A valid certificate and the Woodpecker sign-in page mean Caddy, DNS and the 443 rule all line up.
If the certificate is still pending, check `journalctl -u caddy` and that DNS already points at
`ovh-box-1`.

## Prove the host rules

On `ovh-box-1`, with the Docker engine running:

```bash
sudo ufw status verbose
# expects: 22/tcp LIMIT IN, 80/tcp ALLOW IN, 443/tcp ALLOW IN (v4 and v6), routed deny
sudo iptables -S DOCKER-USER
# expects: conntrack RETURN, DROP to 192.168.1.0/24 and 10.200.0.0/24, RETURN on docker0/br-+, final DROP
docker run --rm -p 0.0.0.0:18080:80 nginx:alpine
curl --max-time 3 http://127.0.0.1:18080/   # succeeds
curl --max-time 3 http://178.32.235.143:18080/   # times out or is refused, never serves nginx
```

The second curl proves a published port bound to the public address does not bypass the firewall.
Stop the container afterwards.

## Rollback

The host roles are plain Ansible: revert the commit that added the roles, then run
`make apply --limit ovh-box-1` from that commit. Caddy, Docker and the guard are removed by their
package removal only if the role's tasks are changed too, so do not hand-delete them while the
roles still declare them.
