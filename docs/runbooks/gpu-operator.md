# The GPU stack: what git owns and what the host owns

> **In one line.** The NVIDIA GPU Operator is a chart in git, pinned to the release that runs; the
> host driver on `streaming` is the one thing installed by hand, and this page records both halves.
>
> **Use it when** the GPU disappears from a pod, Plex stops transcoding, the DCGM GPU panels go
> empty, the node advertises `nvidia.com/gpu: 0` after a restart, or someone asks why the node still
> carries `nvidia.com/gpu-driver-upgrade-state` · **Verified** 2027-01-01 · **Kind:** how-to
>
> **Sources** `cluster/helm/platform/gpu-operator/` (the chart and its values),
> `cluster/argocd/projects/platform/gpu-operator.yaml`, the live node and pod objects read through the
> Kubernetes API, and [`audit/ansible-hosts.md`](../audit/ansible-hosts.md) for the host side.

## The two halves

| Half | Owner | Where it is written down |
|---|---|---|
| Operator chart, image tags, ClusterPolicy, NFD scope | git | `cluster/helm/platform/gpu-operator/`, deployed by `cluster/argocd/projects/platform/gpu-operator.yaml` |
| Kernel driver and CUDA libraries on `streaming` | the host, by hand | this page |

The split is deliberate. `driver.enabled: false` in the chart tells the operator never to build a
driver; the operator then only configures containerd, advertises the GPU and exports its metrics.

## The operator, from git

The chart is a wrapper (repo pattern D) around NVIDIA's `gpu-operator` chart, pinned to `v26.7.3`
and to every image it renders. Its four container-toolkit settings exist because K3s is not a
standard Kubernetes install:

- containerd config `/var/lib/rancher/k3s/agent/etc/containerd/config.toml`
- containerd socket `/run/k3s/containerd/containerd.sock`
- runtime class `nvidia`, registered and set as the default

Without them the toolkit writes `/etc/containerd/config.toml`, which K3s never reads: the `nvidia`
runtime class is never registered and every GPU pod fails to start.

Node Feature Discovery, which the operator uses to label the node, runs its worker only on
`streaming` — the only node with a GPU. Its master and garbage collector sit on `nuc0`.

DCGM, the metrics exporter for the card, is scraped through the Service the operator creates for it,
`nvidia-dcgm-exporter`. The operator sets `prometheus.io/scrape: "true"` on that Service itself, and
Prometheus's `kubernetes-service-endpoints` job finds it by that annotation — the chart declares
nothing for it.

## The host driver

On 2027-01-01 `streaming` runs driver `580.196.11` with the `580-server` packages on Ubuntu 26.04.1
LTS and kernel `7.0.0-56-generic`; the hand install on 2026-11-20 was driver `580.178.04` with CUDA
runtime `13.0` on Ubuntu 22.04 with the HWE kernel `6.8.0-149`. It was installed by hand and nothing
in this repository reinstalls it.

The card is a Quadro P400: Pascal generation, compute 6.1, 2 GiB, graphics mode. It is not MIG
capable — MIG is how a data-centre card is split into isolated slices — and MPS, the software
alternative for sharing one card between processes, is not used here. Pascal support is what keeps
the driver on an older branch, and the host kernel moves with `unattended-upgrades`, so a
containerised driver would have to be rebuilt against the kernel on every bump. Installing on the
host, from the distribution's own packages, survives that.

A rebuild therefore needs, on `streaming`, in this order:

1. the driver and CUDA runtime installed for the running kernel, `nvidia-smi` working outside
   Kubernetes;
2. the chart synced, which registers the `nvidia` runtime class and starts the toolkit, device
   plugin, GPU feature discovery and DCGM;
3. nothing else. The `nvidia.com/gpu.deploy.*` node labels are written by the operator from the
   chart's values, so with `driver.enabled: false` it labels the driver as externally provided by
   itself; nothing about the split depends on a hand-set label.

## The driver and unattended-upgrades
`unattended-upgrades` is active on `streaming`. On 2027-01-01 at 05:38 UTC it upgraded the NVIDIA
userspace packages `580.196.07` → `580.196.11` while the loaded kernel module stayed `580.196.07`:
`linux-headers-*` was missing, so DKMS never built the new module. `nvidia-persistenced` exited, the
device-plugin pod crashlooped on `/run/nvidia-persistenced/socket`, and `nvidia.com/gpu` allocatable
dropped to 0.
**The choice is to hold the NVIDIA packages out of unattended-upgrades, not to allow its scheduled
reboot.** `streaming` is a K3s control-plane node that runs Plex and the media stack, so an unattended
reboot is an outage nobody scheduled; and a reboot cannot fix a module DKMS failed to build because
its headers were missing. Kernel and security updates keep flowing unattended; the driver moves
deliberately, with a reboot.
The `unattended_upgrades` Ansible role encodes the choice. From
`ansible/inventory/host_vars/streaming.yml` it writes
`/etc/apt/apt.conf.d/51unattended-upgrades-local` with
`Unattended-Upgrade::Package-Blacklist { "^nvidia-"; "^libnvidia-"; "^xserver-xorg-video-nvidia-";
"^libxnvctrl"; };` and `Unattended-Upgrade::Automatic-Reboot "false";`, and keeps
`linux-headers-generic` installed so DKMS rebuilds for a new kernel. A host that declares no
`unattended_upgrades_blacklist` gets no drop-in; the role is listed in `ansible/playbooks/site.yml`.

### Upgrading the driver deliberately
1. Confirm the host matches git: `cd ansible && make check`, or
   `ansible-playbook playbooks/site.yml --check --diff --limit streaming`.
2. On `streaming`, upgrade the headers and the driver packages by hand. An interactive `apt` takes
   the packages the blacklist hides only from unattended-upgrades:
   ```bash
   sudo apt-get update
   sudo apt-get install --only-upgrade linux-headers-generic
   sudo apt-get upgrade
   ```
3. Confirm DKMS built the new module for the running kernel:
   ```bash
   dkms status
   ```
   Expect a line such as `nvidia-srv/580.196.11, 7.0.0-56-generic, x86_64: installed` whose version
   matches the installed userspace package and the running kernel. If it did not build, install
   `linux-headers-$(uname -r)`, run `sudo dkms autoinstall`, and check `dkms status` again.
4. Reboot `streaming` with `sudo systemctl reboot` and wait for it to return.
5. Check the GPU with the commands in [Checking the GPU](#checking-the-gpu): `nvidia-smi` reports the
   new driver version, `nvidia.com/gpu` allocatable is 1, and Plex transcodes.
Do not delete the drop-in to force an upgrade: it is what keeps the userspace packages and the loaded
kernel module matched between deliberate upgrades.

## Removing an old release

The hand-installed release was removed on 2026-11-20 with `helm -n gpu-operator uninstall
gpu-operator`. The CRDs survive (`operator.cleanupCRD: false` means no pre-delete hook); the
ClusterPolicy and the operand objects do not — the GPU is gone until the chart is synced again.

The uninstall prints one warning and it is harmless: NFD's post-delete prune Job cannot be created,
because the subchart writes `resources` at pod-spec level and `batch/v1` has no such field. The
consequence is that the `NodeFeature` objects it would have pruned survive the release, and so do
the `feature.node.kubernetes.io/*` labels they put on every node. If the workers no longer run on
`nas`, `nuc0` or `rbp2`, delete those objects:

```bash
kubectl get nodefeature
kubectl delete nodefeature nas nuc0 rbp2   # only for nodes that no longer run an NFD worker
```

## Checking the GPU

Run these after anything that touches the node, the driver or the chart:

```bash
kubectl get node streaming -o jsonpath='{.status.allocatable.nvidia\.com/gpu}'   # expect 1
kubectl -n media-stack exec deploy/plex -- nvidia-smi -L                          # expect the P400
```

Then play a title that needs transcoding and confirm in Plex that it is transcoding rather than
direct playing. That is the only check that proves the whole chain — driver, runtime class, NVENC
(the card's hardware video encoder) — and it takes about a minute.

The metrics side:

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -u "ops:$PROMETHEUS_AUTH_PASSWORD" https://prometheus.kub.internal/api/v1/query \
  --data-urlencode 'query=DCGM_FI_DEV_GPU_TEMP'
```

Expect one series labelled `modelName="Quadro P400"`. It feeds the GPU panels on
**Homelab · Platform** and **Homelab · Showcase**, and the `GpuTemperatureHigh` alert (above 80 °C).

## `nvidia.com/gpu-driver-upgrade-state=pod-restart-required`

This label is **residue, not a fault**. It was written while the driver was still the operator's to
manage, and it stayed when the driver moved to the host.

The operator's upgrade controller cannot clear it: its `cluster-policy` object selects nodes by
`app=nvidia-driver-daemonset`, and with `driver.enabled: false` that DaemonSet no longer exists, so
the controller reports **0 nodes in every state** and has nothing to reconcile. Nothing schedules a
rollout, and nothing needs one.

If it is ever in the way, it can be removed with
`kubectl label node streaming nvidia.com/gpu-driver-upgrade-state- --overwrite`. Removing it changes
nothing else.

## What a node reboot does to these pods

All GPU pods on `streaming` restart with the host. Their last state reads `Unknown` with exit code
255, because kubelet kills the containers as the node goes down; that is a shutdown, not a crash
loop. Measured example: `streaming` rebooted on 2026-11-16 at 03:50 and 2026-11-17 at 04:21, and each
time every pod in `gpu-operator` came back at that instant without intervention.

A pod coming back is not the GPU coming back. On 2026-11-22 the pods were all `Running` and the
node still advertised `nvidia.com/gpu: 0`; the section below is why.

A restart count that climbs on the same days as a reboot needs no investigation. One that climbs on
quiet days does.

## The GPU drops to 0 after a restart

**The fault.** A k3s restart on `streaming` leaves the node advertising `nvidia.com/gpu: 0` while
every pod in `gpu-operator` reads `Running`. The validator writes its readiness markers to
`/run/nvidia/validations`, which is a tmpfs: the restart clears it. The validator pod is not
recreated by a restart, so its init containers — the steps that write the markers — do not run
again, and the device plugin's init container waits forever for `toolkit-ready` instead of failing.

Nothing else notices. Plex reaches the card through `runtimeClassName: nvidia`, so `nvidia-smi -L`
still lists the Quadro P400 and playback works. Only a pod that **asks the scheduler** for
`nvidia.com/gpu` is affected, and it stays `Pending`.

**Detect it.** `GpuNotAllocatable` (Grafana, `homelab-core`, 10 minutes) fires when a node that has
registered the card reports zero allocatable. The command below is also the first line of the K3s
upgrade's `streaming` check:

```bash
kubectl get node streaming -o jsonpath='{.status.allocatable.nvidia\.com/gpu}'   # expect 1
```

**Recover it.** Delete the validator pod; the operator recreates it, its init containers run again,
and the resource returns in about 90 seconds (measured 2026-11-22):

```bash
kubectl -n gpu-operator delete pod -l app=nvidia-operator-validator
kubectl get node streaming -o jsonpath='{.status.allocatable.nvidia\.com/gpu}'   # 1 again
```

**Why this is accepted rather than fixed.** The marker path is hardcoded on both sides: the
validator's `/run/nvidia/validations` is a constant, and the device plugin's gate names the same
path. The validator reads an `OUTPUT_DIR` override, but moving only the writer would strand the
reader, so it is unusable. There is no chart setting for either side. Keeping the markers across a
restart would need a host bind mount onto persistent storage, which is boot-order configuration on
one machine and outside git, next to the hand-installed driver. The alert is what closes the gap: the
state cannot persist unnoticed for more than about fifteen minutes — ten of `for`, plus up to five
to the next check of the `homelab-core` group.

## Related

- The Ansible playbook still does not install the driver — see the open item in
  [`audit/ansible-hosts.md`](../audit/ansible-hosts.md).
