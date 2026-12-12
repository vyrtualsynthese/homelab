# Reaching the apps without a click: this cluster's recipes

> **In one line.** Nearly every setting an agent needs has an HTTP endpoint, and a call through it
> leaves a record a click does not; the convention is the handbook's, and this page is the credential
> and the traps for each machine in this cluster.
>
> **Use it when** you are about to ask the operator to click something in an app's UI, a call answered
> `401` or `403` and the next move looks like theirs, or you need to know what the agent may read from
> the cluster · **Verified** 2026-12-12 for the cluster identity, 2026-12-10 for the Argo CD
> credential and sign-in, 2026-12-10 for the router, 2026-12-10 for the token rotation's facts (its
> procedure untried) · **Kind:** how-to
>
> **Sources** `~/.config/secrets/homelab.env`, `kubectl/mcp-readonly-rbac.yaml`,
> `~/.kube/mcp-readonly.yaml`, `~/.config/argocd/config`, `cluster/helm/argocd/values.yaml`,
> the calls recorded below

[Reaching an app without a click](https://docs.kub.internal/handbook/sessions/reaching-an-app/) is the
convention: that a setting has an endpoint, the worked examples that prove it, and the three things
that stay human. It holds there because it is true of any machine and any app. What cannot move up is
this page, because each recipe below names a file, a host or a firmware that exists in this cluster and
nowhere else.

The endpoints and the credential each one takes are the table in `AGENTS.md` §9. This page is what a
table cannot carry: what a working call leaves behind, the sign-in that is genuinely the operator's,
and the traps around the one that has no key.

## The cluster read, and the one identity behind it

Reading the cluster is not a second credential beside the MCP. The tools authenticate as
`kube-system/opencode-mcp` through `~/.kube/mcp-readonly.yaml`, and a shell reads as that account
when `KUBECONFIG` names the same file — `kubectl auth whoami` is how to find out which identity you
have. What the account may read is exactly what `kubectl/mcp-readonly-rbac.yaml` grants: the built-in
`view` role, the cluster-scoped reads `view` leaves out (nodes, persistent volumes, namespaces,
storage classes, IngressClasses, ClusterRoles and ClusterRoleBindings), the CRD groups this
repository uses, the K3s addon objects, and read on upgrade `Plan`s in `system-upgrade`. It reads no
Secret, and it writes, deletes, `exec`s and `port-forward`s nothing.

The manifest is applied by hand, so live and git drift silently until someone re-applies it. That is
how a second, older read-only identity survived a year without a record: the `mcp-reader`
ServiceAccount, a narrower `mcp-read-only` ClusterRole and `mcp-reader-binding`, left behind when the
account the tools use was replaced. Nothing referenced it and no token for it existed, but it was a
live cluster-wide read grant that no file described. It was deleted on 2026-11-26, in the same sweep
as seven `cluster-admin` bindings that dead Helm releases had left on orphaned `helm-*`
ServiceAccounts in `default` and `kube-system`; the upgrade controller's own `system-upgrade` grant
stayed, because that controller still runs.

Prove the grant, and prove it again after an edit:

```bash
kubectl apply -f kubectl/mcp-readonly-rbac.yaml           # admin; this file is not GitOps-managed
KUBECONFIG=~/.kube/mcp-readonly.yaml kubectl auth whoami                               # the account
KUBECONFIG=~/.kube/mcp-readonly.yaml kubectl auth can-i list clusterrolebindings       # yes
KUBECONFIG=~/.kube/mcp-readonly.yaml kubectl auth can-i list secrets -n kube-system    # no
```

The same read is what lets a session audit the rest: `kubectl get clusterrolebinding -o wide` names
every cluster-admin on the cluster, and on 2026-11-26 the only two left were the built-in
`system:masters` one and the upgrade controller's.

## The token, and its rotation

The token in `~/.kube/mcp-readonly.yaml` never expires, by design: the identity reads no Secret on
any namespace, and outside the cluster the value is written down only in the operator's kubeconfig,
mode `0600` — the cluster's own copy is `kube-system/opencode-mcp-token`. A token that expired on its
own would stop every agent shell at an unpredictable moment and report it as an authentication error.
**Rotate it on 2027-12-10, then yearly on the same day.** Never print the kubeconfig into a session: a
shell command can read the file even though the agent's file tools refuse `~/.kube`, and a token
echoed into a transcript is a copy until the next rotation.

Rotate by recreating the ServiceAccount, not just the Secret. The token is signed and names the
account's unique id (UID), so deleting the Secret and minting another leaves the old token valid: the
cluster asks only whether an account with that UID still exists. Deleting the account is what revokes
it, and the bindings name the account, so `kubectl apply` restores them unchanged.

With the operator's admin kubeconfig:

```bash
kubectl -n kube-system delete serviceaccount opencode-mcp     # revokes every token minted for it
kubectl -n kube-system delete secret opencode-mcp-token --ignore-not-found
kubectl apply -f kubectl/mcp-readonly-rbac.yaml               # recreates the account and an empty Secret
TOKEN=$(kubectl -n kube-system get secret opencode-mcp-token -o jsonpath='{.data.token}' | base64 -d)
kubectl config set-credentials opencode-mcp --token="$TOKEN" --kubeconfig="$HOME/.kube/mcp-readonly.yaml"
unset TOKEN
```

The apply creates an empty Secret, which the token controller fills for the new account a moment
later; if the `get` prints nothing, wait a second and run the last three lines again. The token never
reaches the terminal: the variable is expanded inside the `set-credentials` call and unset after.
Deleting the account leaves every agent shell unauthenticated until the kubeconfig is updated, so
finish the block in one sitting.

There is no way back once the account is gone: the token the previous kubeconfig holds names an
account that no longer exists and answers `Unauthorized` for ever. If the last step fails, read the
Secret again with the admin kubeconfig and repeat it.

Prove both halves:

```bash
KUBECONFIG=~/.kube/mcp-readonly.yaml kubectl auth whoami                              # the account, again
kubectl -n kube-system get serviceaccount opencode-mcp -o jsonpath='{.metadata.uid}'   # a new UID
```

A token from before the rotation now answers `Unauthorized`, which is the success.

## Argo CD: the agent's token, and the operator's sign-in

An agent reaches Argo CD with an API token that does not expire, so the first call of the next morning
answers without a login. Source the env file, export three variables, and every later `argocd` call in
that shell answers with no prompt:

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
export ARGOCD_AUTH_TOKEN="$ARGOCD_AGENT_TOKEN" ARGOCD_SERVER=argocd.kub.internal ARGOCD_GRPC_WEB=true
argocd app list -o name
```

The token belongs to `agent`, a local Argo CD account in `cluster/helm/argocd/values.yaml`
(`accounts.agent: apiKey`): it can hold an API token and nothing else, so it has no password and no
web sign-in. The token lives in `~/.config/secrets/homelab.env` as `ARGOCD_AGENT_TOKEN`. That name is
deliberate — the CLI does not read it on its own, so sourcing the shared env file cannot shadow the
operator's admin session, which `ARGOCD_AUTH_TOKEN` would.

The account reads the Applications and the project they live in — every Application in project
`default` — and nothing else. It cannot sync, and it reaches no pod logs, clusters, repositories,
certificates or GPG keys, which the built-in `role:readonly` would also grant. Prove the boundary
after any change to the policy:

```bash
argocd admin settings rbac can agent get applications default/plex --namespace argocd   # Yes
argocd admin settings rbac can agent get projects default --namespace argocd            # Yes
argocd admin settings rbac can agent sync applications default/plex --namespace argocd  # No
argocd admin settings rbac can agent get logs default/plex --namespace argocd           # No
```

The object is part of the answer, so name one: without it the check evaluates `*`, which the agent's
`default/*` rules do not match, and every line reads `No`. Compare the same check against the
`role:readonly` group (`homelab-users get logs default/plex` → `Yes`) to see what the narrower role
takes away.

**Rotation.** Mint a replacement under an id, write it into the env file, then delete the old id; the
id is what makes the previous token revocable, so never mint without one. Both calls need an admin
session, so they are the operator's:

```bash
argocd account generate-token --account agent --id "$(date +%F)"   # prints the token once
argocd account delete-token --account agent <the old id>
```

Write the value into the env file with an editor, not `export …=eyJ…` in a shell, which leaves it in
the history. Rotate on a leak, on a change to `role:agent`, and once a year.

### The operator's sign-in, and the four traps around it

The CLI keeps the operator's own SSO session in `~/.config/argocd/config`, and that is the admin
identity: sync, app configuration, account management. It is the authentik sign-in, one command and
one paste:

```bash
argocd login argocd.kub.internal --sso --sso-launch-browser=false --grpc-web
# it prints "To authenticate, copy-and-paste the following URL…" and then waits, on port 8085
powershell.exe -NoProfile -Command "Start-Process '<the URL that line printed>'"
```

The browser is the Windows one, reached through `powershell.exe` from the WSL shell. Five details
decide whether that works; all were measured on 2026-11-20 against Argo CD v3.6.1 with CLI v3.5.6.

- **`--sso-launch-browser=false` is not a preference.** Left at its default `true`, the login runs
  `xdg-open`, which is not installed here: it prints the URL and then dies with
  `exec: "xdg-open": executable file not found in $PATH`. The flag makes it wait instead.
- **`--grpc-web` belongs on the login line, and later calls inherit it.** The session file records
  `grpc-web: true` for that server, so `argocd app list -o name` needs no flag afterwards.
  `argocd-server` serves plain HTTP behind Traefik (`server.insecure: true`), which does not carry
  gRPC — the binary call format — to the end of the hop: a context created without the flag prints
  `Failed to invoke grpc call. Use flag --grpc-web in grpc calls` on every command, then retries
  over gRPC-web, the HTTP encoding of the same call. The call still lands; what the flag buys is no
  failed attempt and no warning in front of every answer.
- **The URL lives only as long as the login process.** It points at the listener on port 8085 that
  the waiting process opened, so the paste happens while the terminal waits.
- **The session lasts 24 hours.** The token the login stored carried `iat 01:07Z` and `exp 01:07Z`
  the next day, and nothing renews it: a session from yesterday answers an auth error and the login
  is rerun. That is the operator's session only — an agent uses the token above, which does not
  expire. Losing the sign-in costs one paste, not a rediscovery.
- **An exported token beats the stored session.** With `ARGOCD_AUTH_TOKEN` set, every call in that
  shell authenticates as the token's account, so an admin call from a shell that exported the agent
  token answers a permission error that reads like broken SSO. Run `unset ARGOCD_AUTH_TOKEN` before
  admin work, or keep that export in its own shell.

**A restart used to end the session, and no longer does.** Until 2026-12-10 Dex kept its signing key
in memory, so every `argocd-dex-server` restart minted a new one and every stored session stopped
verifying — a sync of the `argocd` chart logged the operator out. Dex now stores the key in
`dex.coreos.com` custom resources (`storage: kubernetes` in `dex.config`), and a restart reuses it.
Expect exactly one more logout from the change that landed it, and none after.

Then the caveat that makes a finished sync look broken:

- **A Replace sync of a chart with a bound claim ends `Failed`, and the Deployment is still
  replaced.** `argocd app sync --replace` replaces each object instead of patching it (a "sync with
  Replace", in the UI's words); the claim — the PersistentVolumeClaim holding the volume — cannot
  be replaced, because Kubernetes froze `spec.volumeName` when it bound, so the API refuses that
  one object. The rest applies, the Application stays `Synced`/`Healthy`, and the operation state
  reads `Failed`. Read the operation, not the health badge, and do not retry — the retry meets the
  same refusal. Replace syncs are allowed on this cluster: `server.sync.replace.allowed` is unset
  in `argocd-cmd-params-cm`, and Argo CD's default is to allow them, so the refusal comes from the
  claim and not from the server.

## The router, and the login it takes

The Livebox answers its own JSON API at `http://192.168.1.1/ws`, and `LIVEBOX_ADMIN_PASSWORD` in
`~/.config/secrets/homelab.env` is the admin login. Keep the session cookie the login sets: the box
binds the admin rights to that HTTP session, so a context sent without it reads `NMC` and
`DeviceInfo` and is refused the forward table, the device list and the clock.

1. `POST /ws` with headers `Authorization: X-Sah-Login` and
   `Content-Type: application/x-sah-ws-4-call+json` and body
   `{"service":"sah.Device.Information","method":"createContext","parameters":{"applicationName":"webui","username":"admin","password":"<admin>"}}`.
   The answer's `data.contextID` is the context, and its `Set-Cookie: <prefix>/sessid=…` is the other
   half every later call needs, so save the cookie in a jar.
2. Every later call sends `Authorization: X-Sah <contextID>`, `X-Context: <contextID>`,
   `Content-Type: application/x-sah-ws-4-call+json` **and the cookie jar**, with a body of
   `{"service":"…","method":"…","parameters":{…}}`.

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
J="$(mktemp)"; trap 'rm -f "$J"' EXIT
CTX="$(jq -n --arg p "$LIVEBOX_ADMIN_PASSWORD" \
    '{service:"sah.Device.Information",method:"createContext",parameters:{applicationName:"webui",username:"admin",password:$p}}' \
  | curl -s -c "$J" -X POST http://192.168.1.1/ws \
      -H 'Authorization: X-Sah-Login' -H 'Content-Type: application/x-sah-ws-4-call+json' \
      --data-binary @- | jq -er '.data.contextID')"
curl -s -b "$J" -X POST http://192.168.1.1/ws \
  -H "Authorization: X-Sah $CTX" -H "X-Context: $CTX" \
  -H 'Content-Type: application/x-sah-ws-4-call+json' \
  -d '{"service":"Firewall","method":"getPortForwarding","parameters":{}}'
```

What answers with its data, measured on 2026-12-10: `Firewall/getPortForwarding` (the seven live
rules), `Firewall/getDMZ` (empty here), `Devices/get`, `Time/getTime`, `NMC/getWANStatus` and
`DeviceInfo/get`. A write goes the same way (measured on 2026-11-26): `setPortForwarding` and
`deletePortForwarding` (which needs `id` and `origin`). What does not, with or without the cookie: the
object-path form, where every `{"object":…,"method":"get"}` call answers a 504 Gateway Timeout on this
firmware (`SG60-fr-G07.R05.C01_38`).

The DHCP pools are read by their service name instead, measured on 2026-12-13:
`DHCPv4.Server.Pool.get` answers every pool's bounds, lease time, router, domain and `DNSServers`, and
`DHCPv4.Server.Pool.<name>.StaticAddress.get` its reservations — so both are readable, just not
through an object path. `docs/audit/livebox-2026-11-26.md` records what the pools hold.

The application name is not what grants the rights: `webui` and the web UI's own `so_sdkut` both
answer `groups: "http,admin"`. Without the cookie the same calls answer
`{"status":null,"errors":[{"error":13,"description":"Permission denied","info":"Firewall"}]}`, and
with it the table comes back. `docs/audit/livebox-2026-11-26.md` records the calls without the
cookie, so re-measure there rather than trust its refusal.

A rule is written by posting the whole object back with one field changed, and read back afterwards;
that read is the proof, not the `status`.

When no token exists, name the endpoint that would have done the work and file the gap as a card, as
[the convention](https://docs.kub.internal/handbook/sessions/reaching-an-app/) puts it. The Argo CD
login above is what closing such a gap leaves behind here: a command in a card, so the next session
starts from it instead of rediscovering `xdg-open`, the port and the flag.
