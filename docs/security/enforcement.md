# What enforces what

> **In one line.** Every guarantee this homelab claims has something holding it up and a command that
> shows whether it still holds — and the three that have no command say so.
>
> **Use it when** you want to check a claim rather than trust it, or you are changing something a
> guarantee rests on · **Verified** 2026-12-15 · **Kind:** reference
>
> **Sources** `hack/check_exposure.py`, `hack/check-exposure.sh`, `hack/check_traefik_refs.py`, `hack/check-app-version.sh`,
> `hack/check_docs.py`, `hack/check_private_keys.py`, `kubectl/mcp-readonly-rbac.yaml`,
> `docs/how-it-works/network.md`,
> `docs/reference/sso-applications.md`, `https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-21-sovereign-eu-providers-only.md`

Run the commands from the repository root on the operator's machine, with the normal kubeconfig.
Each one prints nothing, or a short list, when the guarantee holds.

| Guarantee | What holds it | The command that proves it |
|---|---|---|
| Only the allowlist answers the internet | `PUBLIC_HOSTS` in `hack/check_exposure.py`, checked against every chart's rendered routes | `hack/check-exposure.sh` |
| Every non-public route is gated to the LAN | the same checker: a non-public host must carry `kube-system-lan-only` | `hack/check-exposure.sh` |
| Only the forwarded layer-4 ports answer the internet | `PUBLIC_L4_ENTRY_POINTS` in the same checker: a TCP/UDP route passes on a listed entry point only, and one naming no entry point fails | `hack/check-exposure.sh` |
| Every referenced Traefik middleware and TLSOption exists in the repository | `hack/check_traefik_refs.py` over every chart's rendered routes and the hand-applied manifests under `cluster/infrastructure/traefik/`, with definitions from both | `hack/check-traefik-refs.sh` |
| The public list is the one we think it is | the same file, one list, and the generated [routes table](../reference/routes.md) | `grep -n "PUBLIC_HOSTS" -A 25 hack/check_exposure.py` |
| One gate, and it is authentik | `kube-system-authentik-forwardauth`, applied by the `traefik-gate` chart | `kubectl get middleware -n kube-system` |
| Internal names carry the internal CA | the default `kube-system/local-cert` and the `internal-tls` TLSOption | `kubectl get tlsstore,tlsoption -n kube-system` |
| Public names carry Let's Encrypt | the two resolvers of the certificate store, `acme.json` on `kube-system/pvc-traefik-nfs` — there is no cert-manager, so no `Certificate` object to list | the `acme-inspect` recipe in [the certificate store](../runbooks/acme-store.md), then `jq -r '.ovhresolver.Certificates[].domain.main' acme.json` |
| No secret value is written in a page | `secret_problems` in `hack/check_docs.py` | `python3 hack/check_docs.py --only secrets` |
| No private key enters the tree | `TEXT_PATTERNS` and `looks_like_der_private_key` in `hack/check_private_keys.py` over every file git tracks — PEM and PGP blocks, RFC 4716 SSH2, PuTTY `.ppk`, and the DER prefix — with the secret scan's exemptions | `hack/check-private-keys.sh` |
| Every image is pinned to a version — `mktxp` excepted | the `image.tag` in each chart, and the `appVersion` beside it; `mktxp` is the one exception, explained below | `hack/check-app-version.sh` |
| Agents read the cluster and cannot write it | the `view` role plus read-only objects, bound to `kube-system/opencode-mcp`, **and** the `opencode` wrapper's `KUBECONFIG` default that makes a tool shell use that account — the RBAC alone cannot make a shell use it | `kubectl auth whoami` in a session shell, then `kubectl auth can-i --list --as=system:serviceaccount:kube-system:opencode-mcp -n kube-system` |
| The docs cannot drift from their sources | `hack/check-docs.sh` | `hack/check-docs.sh` |
| A recipe never calls a TLS route over `http://` | `tls_http_problems` in `hack/check_docs.py`: the hosts come from the generated [routes table](../reference/routes.md), and a request for the status or headers alone (a redirect probe) is allowed | `python3 hack/check_docs.py --only tls-http` |

The image-pinning row is narrower than it reads. `hack/check-app-version.sh` exempts a chart that
states why on an `# appVersion-check: exempt — <reason>` line in its `Chart.yaml`, and one exempt
chart really floats: `mktxp` runs `latest` with `pullPolicy: Always`, because upstream publishes no
usable tag — staying there was decided on 2026-11-19 and is recorded as an exemption in the chart's
`Chart.yaml`; nothing here notices when the image changes under the cluster. Every other exempt chart
still pins a fixed image;
[the chart requirements](../charts/README.md#how-appversion-relates-to-imagetag) carry the list.

## The claims with no command

Three guarantees are held by a decision and a habit, not by a script. Saying so is the point of this
page: a claim with no proof is one to re-read, not one to trust.

- **Providers are European and in the EU.** OVHcloud, Scaleway and the rest were chosen by
  [decision](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-21-sovereign-eu-providers-only.md), and nothing checks that a new
  service is inside that rule. Adding an account is a review, and the record names what is still open.
- **The secrets inventory is complete.** [`secrets.md`](../secrets.md) is compiled from the charts,
  and the read-only account cannot read Secrets, so a chart that grows a new key is caught by a person
  reading the diff, not by a check. A missing Secret shows as `CreateContainerConfigError`.
- **Group membership matches who should have access.** authentik holds it and git does not, by design.
  Reviewed when someone joins or leaves, and at no other time.

## What is not a control

- A headers middleware is not a gate. CORS headers authenticate nobody; a non-public route carrying
  no `authentik-forwardauth` is protected by `lan-only` and no user check.
- `lan-only` alone is a network boundary, not authentication: it trusts the router's address. The
  charts that use it say why beside the middleware list, and `maintainerr`'s `/api` exemption is the
  thinnest case in the repository.
- The Traefik dashboard's basic-auth is a password on one route; the file that holds it is not in git.

The request path, the redirect twins and the `/api` exemptions are
[network.md](../how-it-works/network.md); who signs in where is
[the SSO matrix](../reference/sso-applications.md).
