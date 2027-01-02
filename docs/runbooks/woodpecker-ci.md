# Woodpecker CI

Date: 2027-01-02 · **Verified** — server and fallback agent on `ovh-box-1` (v3.21.0), homelab agent on `nas`, all healthy

> **In one line.** Woodpecker's server runs on the public VPS `ovh-box-1`, reached at
> `https://ci.ashudev.com` through Caddy on 80/443; heavy pipelines run on a homelab agent on `nas`
> that dials out to it, with the VPS agent as fallback, and both run this repository's own
> `hack/check-all.sh` for pull requests.
>
> **Use it when** the CI host must be rebuilt, the GitHub sign-in or a webhook needs its credentials
> re-entered, or the server and agent need to be redeployed ·
> **Verified** 2027-01-02 · **Kind:** how-to
>
> **Sources** cards #2251, #2252, #2273, #2362, #2363 and #2366, `ansible/roles/docker/`, `ansible/roles/caddy/`,
> `ansible/roles/firewall/vars/main.yml`, `ansible/roles/woodpecker/`, `.woodpecker.yml`,
> `docs/secrets.md`

## What is in place

Ansible owns everything below; nothing here is clicked out in the OVHcloud console.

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
- `caddy`: terminates TLS for `ci.ashudev.com` on 80/443. HTTP requests proxy to `127.0.0.1:8000`;
  requests whose `Content-Type` is `application/grpc*` proxy with h2c to `127.0.0.1:9000`, so the
  homelab agent speaks TLS gRPC to the same hostname on 443. No extra DNS name or inbound port.
- `woodpecker`: a compose project in `/opt/woodpecker` on `ovh-box-1` with the server and one
  Docker-backend fallback agent, `restart: unless-stopped`. The server publishes only
  `127.0.0.1:8000` (web) and `127.0.0.1:9000` (gRPC) and keeps its SQLite database in the
  `woodpecker-server-data` volume. The fallback agent shares the compose network, mounts the Docker
  socket for pipeline steps, carries the wildcard label `ci=*`, caps each step at 1280 MiB and
  0.9 CPU (`defaults/main.yml`), and runs one workflow at a time. It is normally **disabled** in
  Woodpecker (`no_schedule: true`) so it takes no work while `nas` is healthy; enable it by hand
  during a `nas` outage (see [Fallback to the cloud agent](#fallback-to-the-cloud-agent)).
- On `nas`, the same role runs only a Docker-backend agent in `/opt/woodpecker`. It publishes no
  port, dials out to `ci.ashudev.com:443` with `WOODPECKER_GRPC_SECURE=true`, and goes through the
  host firewall as an ordinary outgoing connection; no inbound rule is added. It carries the exact
  label `ci=homelab`, runs up to four workflows at once (`WOODPECKER_MAX_WORKFLOWS: "4"`), and caps
  each step at 6 GiB and four CPUs (`woodpecker_homelab_*` in `defaults/main.yml`). Woodpecker
  scores an exact label match above a wildcard, so `.woodpecker.yml` (`labels: ci: homelab`) always
  prefers `nas` while it is up and free; with the cloud agent normally disabled, all pipelines stay
  on `nas`. Both images are pinned by tag and digest; Renovate keeps them in step
  through the custom regex manager in `.github/renovate.json`. The env files live in
  `/etc/woodpecker/` (root, `0600`) and are templated from `~/.config/secrets/homelab.env` on the
  operator machine by the role. Both agents share `WOODPECKER_AGENT_SECRET`; no new secret is added.

DNS for `ci.ashudev.com` and the repository's branch protection are infrastructure-repository
changes, not this repository's.

## Credentials

No value is in this repository; the inventory is [Secrets](../secrets.md), under
"Host-held Woodpecker secrets on ovh-box-1 and nas". The vault note `homelab-host-ovh-box-1-woodpecker` (and the
`homelab-env` note that mirrors `homelab.env`) holds all four keys:

- `WOODPECKER_GITHUB_CLIENT` — the GitHub OAuth app's Client ID. The app's callback URL is
  `https://ci.ashudev.com/authorize`.
- `WOODPECKER_GITHUB_SECRET` — the OAuth app's Client Secret.
- `WOODPECKER_AGENT_SECRET` — the shared token the server and agent authenticate with.
- `WOODPECKER_GRPC_SECRET` — the server's gRPC signing secret, persisted so agent sessions survive a
  server restart. Without it the server logs a warning and generates a temporary one each boot.

Woodpecker generates a per-repository webhook secret itself when the repository is activated; there
is no `WOODPECKER_WEBHOOK_SECRET`.

## Deploy or rebuild

From a worktree on `develop`:

```bash
cd ansible
make check --limit ovh-box-1
make apply --limit ovh-box-1
make check --limit nas
make apply --limit nas
```

Apply `ovh-box-1` first: the server must publish its loopback gRPC port and Caddy must carry the
gRPC route before `nas` can connect. The role refuses to run if any of the four secrets is missing
from `~/.config/secrets/homelab.env` (the `nas` block needs `WOODPECKER_AGENT_SECRET`). `nas` is
assumed to already run Docker Engine and the Compose plugin; the role ensures the service is
enabled and started but does not install it. Verify on both hosts and from outside:

```bash
ssh ansible@178.32.235.143 'cd /opt/woodpecker && sudo docker compose ps'
ssh ansible@192.168.1.41 'cd /opt/woodpecker && sudo docker compose ps'
curl -fsS https://ci.ashudev.com/api/healthz -o /dev/null -w '%{http_code}\n'   # 204
curl -fsS https://ci.ashudev.com/api/version                                    # 3.21.0
```

Both containers on `ovh-box-1` and the single agent on `nas` should report `healthy`.
`https://ci.ashudev.com` should serve the Woodpecker sign-in page with a valid certificate, and the
agents list (UI Settings or `GET /api/agents`) should show `nas` online beside `ovh-box-1`, with
`nas` reporting capacity 4. The cloud agent flag is data in Woodpecker's database, not an env var:
after a fresh server database or a newly registered agent, disable `ovh-box-1` once in **Admin →
Agents** (tick **Disable agent**, "Stop agent from taking new tasks", and save); the flag then
survives container restarts and Ansible runs. If the certificate is still pending, check
`journalctl -u caddy` and that DNS already points at `ovh-box-1`. If the `nas` agent logs a
connection error, check that Caddy reloaded with the gRPC route (`journalctl -u caddy`) and that
`ci.ashudev.com:443` resolves and answers from `nas`.

## Sign in and activate repositories

The operator does this once in a browser; agents cannot complete the GitHub OAuth round trip.

1. Open `https://ci.ashudev.com` and sign in with GitHub as `vyrtualsynthese`. Registration is
   closed (`WOODPECKER_OPEN=false`); only the login in `WOODPECKER_ADMIN` is admitted.
2. Add the `vyrtualsynthese/homelab` repository. Woodpecker creates its webhook in GitHub and shows
   the pipeline on the next pull request (`.woodpecker.yml` triggers on `pull_request`, `tag`
   and `manual`; a plain branch push does not start a second run).
3. Leave the approval mode at `forks` (`WOODPECKER_DEFAULT_APPROVAL_MODE=forks`): pull requests
   from forks wait for a maintainer's approval before a pipeline runs.

The same calls can be made with the operator's user API token (`WOODPECKER_API_KEY` in
`~/.config/secrets/homelab.env`): `POST /api/repos?forge_remote_id=<id>` activates the repository and
creates the GitHub webhook, and `PATCH /api/repos/<id>` updates its settings. Note for
`.woodpecker.yml`: Woodpecker runs compile-time `${VAR}` substitution from metadata and the server's
environment before the shell sees the file, and the top-level `variables:` key is only for YAML
anchors, not environment variables. A command that needs a fixed value should carry it directly.
Step containers start as root, so every check step drops to `nobody` with `setpriv`: the switch
installer refuses `--destdir` as root, and the tests build a fake root tree through it. Each step
container starts fresh, so every step recreates `/tmp/ci-home` and runs
`git config --system --add safe.directory '*'`. CI has no kubeconfig, so
`CHECK_API_REMOVALS_MANIFESTS_ONLY=1` makes `check-api-removals` scan the manifests alone and skip
the live cluster read. Each check step installs only the apt packages it calls: `tests` gets the
baseline set (`bash`, `ca-certificates`, `curl`, `git`, `jq`, `openssl`, `sudo` for `visudo`,
`xz-utils`), and the other check steps get `ca-certificates` and `git`.

The pipeline is one `prepare` step followed by five parallel check steps. `prepare` installs the
shared toolchain into the workspace `.ci/`, which every later step reuses: `.ci/bin` holds helm
4.3.1 (tarball verified against the published `.sha256sum`), shellcheck 0.12.0 (tarball verified
against the pinned SHA-256 because upstream publishes no checksum asset for v0.12.0), trivy 0.77.0
(tarball checksum verified) and a symlink to semgrep 1.190.0; `.ci/venv` holds the pytest
requirements and the pinned linters yamllint 1.38.0, ruff 0.17.6, ansible-lint 26.11.0 and
ansible-core 2.18.20, installed with `--require-hashes` from `hack/tests/requirements-ci.lock`
(generated from `hack/tests/requirements-ci.in`); `.ci/tools` is semgrep's isolated virtualenv,
installed with `--require-hashes` from `hack/tests/requirements-semgrep.lock` (generated from
`hack/tests/requirements-semgrep.in`); `.ci/collections` holds the Ansible collections
`ansible/Makefile` pins (`ANSIBLE_COLLECTIONS_PATH`); `.ci/cache` is the chart render cache. Bump a
pinned version in its `.in` file, regenerate the lock with
`uv pip compile --generate-hashes --python-version 3.12 <in> -o <lock>`, and update the local
tool versions together. The toolchain image `ghcr.io/astral-sh/uv:python3.12-bookworm` is pinned by
`@sha256:` on every step and Renovate keeps that digest fresh; the workspace is world-readable and
not world-writable for `nobody`, with `.ci/cache` chowned to `nobody` so the check steps share it.

All five check steps wait on `prepare` and run in parallel. Woodpecker executes a `depends_on` depth
level as one stage and starts the next stage only when every step of the previous one has finished,
so `validate` and `security` name `prepare`, not `charts`: naming `charts` would make them wait for
`tests` too. The render cache is shared across the parallel steps and each chart's render is
serialized by a per-chart lock in the renderer, so one process renders it and the others read the
cached manifest. `tests` runs pytest with one worker per CPU of the step cap
(`PYTEST_ADDOPTS="-p no:cacheprovider -n 4"`), so it does not trail the chart checks; `lint` runs
the four `hack/check_lint.py` lenses; `charts` lints and templates every chart under the common
`doc` release, running its per-chart checks in parallel (`CHECK_CHARTS_JOBS`, four workers by
default) while dependency builds stay serialized by the renderer's build lock. `validate` runs pod-labels, chart-contract, traefik-refs,
docs, app-version and config-keys. `security` runs exposure, private-keys, api-removals,
host-addresses, plus the Trivy `config` (CRITICAL misconfigurations, reading `.trivyignore.yaml`)
and `fs` (vulnerable dependencies and secrets) scans and the Semgrep `p/default` scan (ERROR
findings, reading `.semgrepignore`) through `hack/check_security.py`; the results stay in the
Woodpecker log and commit status, with no SARIF upload and no GitHub Security tab. Every step still
runs the same `hack/check-all.sh --only …` selection a session runs locally, and `CHECK_ALL_JOBS=2`
caps a step with several selected checks at two concurrent steps: the runner has four CPUs and too
little RAM to run all the checks at once (running them all caused an OOM kill right after
`result: OK`). The workspace `.ci/cache` is discarded with the pipeline; Woodpecker's trusted
volumes that could persist it across runs are disabled on this public repository, so every pipeline
builds and renders fresh without weakening isolation. The gate streams each step's prefixed output
and stops the other steps at the first failure, so the Woodpecker log fills while the job runs and a
crash ends the step at once instead of waiting for the slowest check.

Woodpecker is the only CI: the repository has no GitHub Actions workflow, and CodeQL was dropped on
2027-01-02. The GitHub Security tab is not a monitoring surface; security findings are watched in
Grafana and Alertmanager.

## Fallback to the cloud agent

The floating cloud agent is a manual fallback, not an automatic standby. Its `no_schedule` flag is
in Woodpecker's server database, and the role neither sets nor resets it. Queued pipelines wait
while `nas` is down and the cloud agent is disabled.

When `nas` is down or cannot reach Woodpecker:

1. In **Admin → Agents**, edit `ovh-box-1`, untick **Disable agent** and save. It starts taking
   queued and new workflows immediately (its wildcard `ci=*` matches `.woodpecker.yml`). Each step
   is capped at 1280 MiB and 0.9 CPU and it runs one workflow at a time, so the pipeline is slower.
   The equivalent API call with the operator's `WOODPECKER_API_KEY` resolves the agent id by name
   first, because ids are reassigned when an agent re-registers:
   ```bash
   AGENT_ID=$(curl -fsS -H "Authorization: Bearer $WOODPECKER_API_KEY" \
     https://ci.ashudev.com/api/agents | jq -r '.[] | select(.name=="ovh-box-1") | .id')
   curl -fsS -X PATCH "https://ci.ashudev.com/api/agents/$AGENT_ID" \
     -H "Authorization: Bearer $WOODPECKER_API_KEY" \
     -H 'Content-Type: application/json' \
     -d '{"name":"ovh-box-1","no_schedule":false,"filters":null}'
   ```
2. When `nas` is healthy again, edit `ovh-box-1` and tick **Disable agent** again (or PATCH
   `"no_schedule":true`). Leaving it enabled lets overlapping pipelines spill onto the cloud agent
   once `nas` is running its four workflows, and adds a needless public runner.

## Prove the host rules

On `ovh-box-1`, with the Docker engine running:

```bash
sudo ufw status verbose
# expects: 22/tcp LIMIT IN, 80/tcp ALLOW IN, 443/tcp ALLOW IN (v4 and v6), routed deny
sudo iptables -S DOCKER-USER
# expects: conntrack RETURN, DNS (port 53) RETURN, DROP to 192.168.1.0/24 and 10.200.0.0/24, RETURN on docker0/br-+, final DROP
docker run --rm -p 0.0.0.0:18080:80 nginx:alpine
curl --max-time 3 http://127.0.0.1:18080/   # succeeds
curl --max-time 3 http://178.32.235.143:18080/   # times out or is refused, never serves nginx
```

The second curl proves a published port bound to the public address does not bypass the firewall.
Stop the container afterwards.

On `nas`, the homelab agent must not open an inbound port:

```bash
ssh ansible@192.168.1.41 'sudo ufw status verbose'
# expects the existing cluster rules only: no new ALLOW IN rule for Woodpecker
ssh ansible@192.168.1.41 'sudo ss -ltnp | grep -E ":(8000|9000)\\b" || true'
# expects no listener: the agent only dials out
ssh ansible@192.168.1.41 'sudo iptables -S DOCKER-USER'
# expects conntrack RETURN, DNS (port 53) RETURN, DROP to 192.168.1.0/24 and 10.200.0.0/24, RETURN on docker0/br-+, final DROP
```

The `docker` role applies its `DOCKER-USER` guard on `nas` as well as `ovh-box-1`, so CI step
containers can reach the internet but not the LAN or the reserved WireGuard range; they still hold
the Docker socket, which is root-equivalent on the node.

To prove fallback without editing the pipeline, stop the `nas` agent with the cloud agent still
disabled, trigger a pipeline and confirm it stays pending; enable `ovh-box-1` as above and confirm
the pipeline runs on hostname `ovh-box-1`; disable `ovh-box-1` again and start `nas`. A pipeline
triggered while `nas` is up runs on `nas` (Woodpecker's exact `ci=homelab` match outscores the
cloud agent's `ci=*` wildcard); up to four such pipelines run on `nas` at once.

## Rollback

The host roles are plain Ansible: revert the commit that added `woodpecker` to
`ansible/playbooks/site.yml` (or the whole role), then run `make apply --limit ovh-box-1` and
`make apply --limit nas` from that commit. Removing the role stops and removes the containers; the
`woodpecker-server-data` volume is left behind. To keep only the cloud fallback and drop the
homelab agent, remove or revert the `nas` block in the role and apply `--limit nas`. Caddy, Docker
and the guard are removed by their package removal only if the role's tasks are changed too, so do
not hand-delete them while the roles still declare them.
