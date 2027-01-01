# Audits: three reads of the cluster, taken on 2026-11-10

> **In one line.** On 2026-11-10 three read-only passes went over this homelab and wrote down
> what was true that day — the host layer, ArgoCD and Helm, and observability with storage. The
> findings are kept because they are the evidence behind the plans that fixed them.
>
> **Use it when** a plan or chart cites an audit, or you wonder why something was rebuilt ·
> **Verified** 2026-11-10 · **Kind:** record
>
> **Sources** the three audits it indexes, read from the cluster on 2026-11-10

Later single-subject reads join the table below with their own date in their banner. The three
cluster-wide pages keep the 2026-11-10 date; the media-stack page is a 2026-11-18 read.

These pages are **history**. Each one describes the cluster and the repository on a single day,
before the rebuild work started. None of them is maintained, and none of them is a statement
about the cluster now. Where an audit and the cluster disagree, the cluster is right.

For what is true today, read [Every day](../running-it/every-day.md). That page carries the
date it was read and is refreshed when a workstream lands; these are the receipts it no longer
repeats.

A finding is never edited to record that it was fixed. The plans under `docs/superpowers/plans/`
are what change the cluster, and the audits stay as the record of what those plans were arguing
with. Some defects were fixed, some are still open, and some were overtaken by a different
decision — the audit reads the same in all three cases.

| Audit | What it covered |
|---|---|
| [Ansible and the host layer](ansible-hosts.md) | The playbooks and what they cannot rebuild from this repository: the missing inventory, the backup scripts that have not run since 2024, the runner templates, and the staleness of the host configuration |
| [ArgoCD and Helm drift](argocd-helm.md) | What ArgoCD actually manages, broken `path:` and `$values` references, the chart patterns and their versions, ingress, the secrets the charts expect, and the known chart defects |
| [Observability and storage](observability-storage.md) | The Prometheus, Grafana, Loki and exporter inventory as it stood, the abandoned Longhorn layer and what the data loss took, the NFS provisioners, and the backup story |
| [Media stack (2026-11-18)](media-stack-2026-11-18.md) | The 21 `media-stack` charts against the chart contract: gate coverage per route, probes, sizing, secrets, exporter health, and the stale documents the pass corrected |
| [Traefik (2026-11-21)](traefik-2026-11-21.md) | The Traefik install the day ownership moved from the K3s addon to the repository: readiness for v3, the dashboard's exposure, metric and alert coverage, and the eighteen orphaned certificates in the store |
| [The Livebox (2026-11-26)](livebox-2026-11-26.md) | The house router's own port-forward table, WAN address, DHCP pools and device list, read from the box: twelve forwards, four of them stale and removed the same day, the two Pi-holes its lease hands every client, and the answers to the exposure questions the network page and the security baseline had to leave open |
| [Internal zone pre-flight (2026-11-27)](internal-zone-preflight-2026-11-27.md) | Which resolvers answer `*.kub.local` — both Pi-holes answer, the Livebox does not — what `kub.internal` returns before the rename, the phone rows the operator still has to fill, and why the four nodes' `/etc/resolv.conf` lines are unmeasured |
| [dashboarding trial (2026-12-19)](dashboarding-trial-2026-12-19.md) | The Grafana dashboard-authoring skill against the local observability skill on a new Pi-hole blocking row for `Homelab · Network` — adopted: beat the baseline on correctness, context cost and human effort; adoption parked for the `config` project's pin and skill trim |
| [prometheus-label-strategy trial (2026-12-19)](prometheus-label-strategy-trial-2026-12-19.md) | The Grafana skill against the local observability skill on the live Traefik dashboard's labels and series — rejected for higher context cost and no correctness gain |
| [promql trial (2026-12-19)](promql-trial-2026-12-19.md) | The Grafana PromQL skill against the local observability skill on the real LiteLLMGatewayErrorRate rule — rejected: tied correctness and effort, and did not beat context cost end to end |
| [alerting-irm trial (2026-12-19)](alerting-irm-trial-2026-12-19.md) | The Grafana alerting and incident-routing skill against the local observability skill on the live `DriveWorn` rule and its routing — rejected on correctness and context cost |
| [helm-validator trial (2026-12-19)](helm-validator-trial-2026-12-19.md) | The `cc-devops-skills` Helm validation skill against the local `chart-rebuild` skill on the real `mktxp` chart — rejected: did not beat correctness and cost more context |
| [helm-chart-scaffolding trial (2026-12-19)](helm-chart-scaffolding-trial-2026-12-19.md) | The `wshobson/agents` Helm scaffolding skill against `chart-rebuild` on the `mktxp` chart audit — rejected: marginally more correct, but higher context cost and human effort, so it did not beat the baseline on all three axes |
| [prometheus-cardinality-troubleshooter trial (2026-12-19)](prometheus-cardinality-troubleshooter-trial-2026-12-19.md) | The Grafana cardinality-triage skill against the local observability skill on a Prometheus head-series and drop-rule pass — adopted: beat the baseline on correctness, context cost and human effort; adoption parked for the `config` project's pin and skill trim |

## How to read one

Each audit opens with a three-line banner making the same claim this page does, then numbers its
sections and ends with verdicts or decisions. The verdicts are the part worth reading twice:
they say which defect mattered, not only that it existed.

Findings quote `REBUILD.md` and `TODO.MD`, two files deleted from the repository on 2026-11-11.
Every audit's banner carries the commands that recover them: `git show 6be598ab:REBUILD.md` and
`git show 6be598ab:TODO.MD`.
Decisions taken after an audit are separate, dated records, in
[Decisions](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/index.md).
