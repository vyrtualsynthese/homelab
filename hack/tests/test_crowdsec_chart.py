"""The chart's values, checked where a wrong value is expensive.

Three of them are load bearing and silent when wrong: the agent must run on the
two nodes that write the logs it reads, the acquisitions must set the labels
their parsers filter on, and the whitelist must cover the four ranges and the
four node addresses before any of this bans the operator's own LAN.

`AuthentikLogLevelTests` lives here for the same reason: the authentik parser
is silent without that level, and nothing else would notice.
"""

import ipaddress
import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/security/crowdsec"
APP = ROOT / "cluster/argocd/projects/security/crowdsec.yaml"

WHITELIST_RANGES = ("192.168.1.0/24", "10.8.0.0/24", "10.42.0.0/16", "10.43.0.0/16")


def without_comments(text):
    """A template's comment explains what it must not render; only the rest counts."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.chart = yaml.safe_load((CHART / "Chart.yaml").read_text())
        self.crowdsec = yaml.safe_load((CHART / "values.yaml").read_text())["crowdsec"]

    def test_the_chart_pins_the_upstream_version_and_the_image(self):
        dep = self.chart["dependencies"][0]
        self.assertEqual((dep["name"], dep["version"]), ("crowdsec", "0.24.3"))
        self.assertEqual(self.chart["appVersion"], "1.8.3")
        self.assertRegex(
            self.crowdsec["image"]["tag"], r"^v1\.8\.3@sha256:[0-9a-f]{64}$"
        )

    def test_the_agent_runs_on_the_two_nodes_that_write_the_logs(self):
        agent = self.crowdsec["agent"]
        self.assertFalse(agent["isDeployment"])
        terms = agent["affinity"]["nodeAffinity"][
            "requiredDuringSchedulingIgnoredDuringExecution"
        ]["nodeSelectorTerms"]
        hosts = terms[0]["matchExpressions"][0]
        self.assertEqual(hosts["key"], "kubernetes.io/hostname")
        self.assertEqual(set(hosts["values"]), {"streaming", "nuc0"})
        # Placement is an affinity, not a nodeSelector: a selector can only name
        # one hostname, and this workload has to run on two.
        self.assertNotIn("nodeSelector", agent)

    def test_the_two_host_mounts_are_narrow_and_read_only(self):
        agent = self.crowdsec["agent"]
        volumes = {v["name"]: v for v in agent["extraVolumes"]}
        self.assertEqual(volumes["traefik-logs"]["hostPath"]["path"], "/var/log/traefik")
        # `DirectoryOrCreate` because /var/log/traefik exists on `streaming`
        # only; on `nuc0` it is an empty directory nothing writes to.
        self.assertEqual(volumes["traefik-logs"]["hostPath"]["type"], "DirectoryOrCreate")
        self.assertEqual(volumes["pod-logs"]["hostPath"]["path"], "/var/log/pods")
        mounts = {m["name"]: m for m in agent["extraVolumeMounts"]}
        self.assertEqual(set(mounts), {"traefik-logs", "pod-logs", "crowdsec-data"})
        self.assertTrue(mounts["traefik-logs"]["readOnly"])
        self.assertTrue(mounts["pod-logs"]["readOnly"])
        # The mount path is what the acquisition's `filenames` resolve against: a
        # typo here leaves the parser watching an empty directory while every
        # other assertion passes.
        self.assertEqual(mounts["traefik-logs"]["mountPath"], "/var/log/traefik")
        self.assertEqual(mounts["pod-logs"]["mountPath"], "/var/log/pods")
        # Two files, not the machine: the image's own /var/log mount is off.
        self.assertFalse(agent["hostVarLog"])

    def test_the_lapi_init_container_downloads_hub_data_without_blocking_startup(self):
        inits = self.crowdsec["lapi"]["extraInitContainers"]
        self.assertEqual([c["name"] for c in inits], ["hub-data"])
        init = inits[0]
        self.assertEqual(
            init["image"],
            f"{self.crowdsec['image']['repository']}:{self.crowdsec['image']['tag']}",
        )
        mounts = {m["name"]: m["mountPath"] for m in init["volumeMounts"]}
        self.assertEqual(
            mounts,
            {"crowdsec-config": "/etc/crowdsec", "crowdsec-db": "/var/lib/crowdsec/data"},
        )
        script = " ".join(init["command"] + init.get("args", []))
        self.assertIn("cscli hub update", script)
        self.assertIn("cscli hub upgrade", script)
        self.assertIn("timeout 120", script)
        self.assertEqual(script.count("timeout 120"), 2)
        self.assertGreaterEqual(script.count("|| true"), 3)
        self.assertIn("/staging/etc/crowdsec/.", script)
        self.assertNotIn("cp -nR", script)
        self.assertIn("memory", init["resources"]["requests"])
        self.assertIn("memory", init["resources"]["limits"])

    def test_the_agent_mounts_a_writable_data_volume(self):
        agent = self.crowdsec["agent"]
        volumes = {v["name"]: v for v in agent["extraVolumes"]}
        self.assertEqual(volumes["crowdsec-data"], {"name": "crowdsec-data", "emptyDir": {}})
        mounts = {m["name"]: m for m in agent["extraVolumeMounts"]}
        self.assertEqual(mounts["crowdsec-data"]["mountPath"], "/var/lib/crowdsec/data")
        self.assertFalse(mounts["crowdsec-data"].get("readOnly", False))

    def test_the_acquisitions_name_the_files_and_the_parsers(self):
        acquisition = {
            a["labels"]["program"]: a for a in self.crowdsec["agent"]["additionalAcquisition"]
        }
        self.assertEqual(acquisition["traefik"]["filenames"], ["/var/log/traefik/access.log"])
        # `crowdsecurity/traefik-logs` filters on `evt.Parsed.program startsWith
        # 'traefik'`; the label is what fills that field for a file source.
        self.assertEqual(acquisition["traefik"]["labels"]["type"], "traefik")
        authentik = acquisition["authentik-server"]
        # The CRI envelope is unpacked by `crowdsecurity/cri-logs`, which the
        # image installs itself (`/docker_start.sh:222`) and which filters on
        # `type: containerd`; `program` is what `firix/authentik-logs` matches.
        self.assertEqual(authentik["labels"]["type"], "containerd")
        self.assertEqual(authentik["filenames"], ["/var/log/pods/authentik_*/*/*.log"])

    def test_the_collections_that_supply_the_parsers_are_installed(self):
        env = {e["name"]: e.get("value") for e in self.crowdsec["agent"]["env"]}
        self.assertEqual(
            set(env["COLLECTIONS"].split()), {"crowdsecurity/traefik", "firix/authentik"}
        )

    def test_the_lapi_keeps_its_state_on_local_path(self):
        lapi = self.crowdsec["lapi"]
        self.assertEqual(lapi["nodeSelector"], {"kubernetes.io/hostname": "nas"})
        for name in ("data", "config"):
            claim = lapi["persistentVolume"][name]
            self.assertTrue(claim["enabled"])
            self.assertEqual(claim["storageClassName"], "local-path")

    def test_the_bouncer_key_comes_from_a_secret_and_not_from_values(self):
        env = {e["name"]: e for e in self.crowdsec["lapi"]["env"]}
        ref = env["BOUNCER_KEY_firewall"]["valueFrom"]["secretKeyRef"]
        self.assertEqual((ref["name"], ref["key"]), ("crowdsec-bouncer-key", "api-key"))

    def test_the_lapi_secrets_come_from_one_made_by_hand(self):
        # The chart mints `csLapiSecret` and `registrationToken` at render time
        # and keeps the live values through `lookup`, which ArgoCD cannot do: it
        # renders without a cluster connection, so every refresh produced new
        # values and the Application never settled. Pointing it at a Secret made
        # by hand is what stops the churn.
        external = self.crowdsec["secrets"]["externalSecret"]
        self.assertEqual(external["name"], "crowdsec-lapi-secrets")
        # Unset, so the keys are the chart's defaults and the Secret in the
        # cluster holds exactly what its templates read.
        self.assertFalse(external.get("csLapiSecretKey"))
        self.assertFalse(external.get("registrationTokenKey"))
        # The values themselves are not in git, and neither is a stand-in for
        # them: the chart's own minting path stays off.
        self.assertFalse(self.crowdsec["lapi"].get("secrets"))

    def test_the_central_api_is_on_and_the_identity_lives_on_the_config_claim(self):
        # CAPI is the point of the workstream: the blocklist is what refuses an
        # address before it sends a request. No registration Job is rendered
        # because the chart only renders one when the config claim is *not*
        # persistent; with it, the LAPI's start script registers and writes
        # `online_api_credentials.yaml` to the claim, which the backup matrix
        # already covers, so a rebuild keeps the identity.
        env = {e["name"]: e.get("value") for e in self.crowdsec["lapi"]["env"]}
        self.assertNotIn("DISABLE_ONLINE_API", env)
        self.assertTrue(self.crowdsec["lapi"]["persistentVolume"]["config"]["enabled"])

    def test_the_capi_whitelist_file_is_gone(self):
        # The blocklist filter is the centralized allowlist now. Without the key
        # below the engine never reads the file, but a stray ConfigMap entry is a
        # second, silent control a later reader can mistake for the live one.
        self.assertNotIn("capi_whitelists.yaml", self.crowdsec["config"])

    def test_the_deprecated_blocklist_key_is_gone(self):
        config = yaml.safe_load(self.crowdsec["config"]["config.yaml.local"])
        self.assertNotIn("capi_whitelists_path", config["api"]["server"])

    def test_the_runbook_rebuild_command_repeats_the_recorded_values(self):
        # The runbook's `cscli allowlists add` is the disaster-recovery command:
        # after an empty rebuild it is what re-creates the list. If it drifts from
        # the record block, the record test stays green and the rebuilt allowlist
        # is wrong, so the command is pinned too.
        text = (ROOT / "docs/runbooks/crowdsec.md").read_text()
        records = re.findall(r"^[ \t]*```yaml\n(.*?)^[ \t]*```", text, re.S | re.M)
        record = yaml.safe_load(
            textwrap.dedent([b for b in records if "allowlist: homelab-lan" in b][0])
        )
        bash_blocks = re.findall(r"^[ \t]*```bash\n(.*?)^[ \t]*```", text, re.S | re.M)
        add = [b for b in bash_blocks if "cscli allowlists add homelab-lan" in b]
        self.assertEqual(len(add), 1)
        tokens = re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b", add[0])
        self.assertEqual(set(tokens), set(record["values"]))

    def test_the_runbook_records_the_allowlist_the_postoverflow_names(self):
        # The allowlist lives in the LAPI database, so the runbook is the git
        # record of what it must contain. This fails when either list changes
        # alone, which is the only way the two can drift silently.
        post = yaml.safe_load(
            self.crowdsec["config"]["postoverflows"]["s01-whitelist"]["whitelist-lan.yaml"]
        )["whitelist"]
        text = (ROOT / "docs/runbooks/crowdsec.md").read_text()
        blocks = re.findall(r"^[ \t]*```yaml\n(.*?)^[ \t]*```", text, re.S | re.M)
        records = [b for b in blocks if "allowlist: homelab-lan" in b]
        self.assertEqual(len(records), 1)
        record = yaml.safe_load(textwrap.dedent(records[0]))
        self.assertEqual(set(record["values"]), set(post["ip"]) | set(post["cidr"]))

    def test_the_engine_does_not_share_custom_or_tainted_alerts(self):
        # The official hub scenarios still leave — that is how the full list is
        # earned, and the design states it (§4.3). A local parser or a modified
        # scenario counts for nothing upstream and there is no reason to send it.
        raw = self.crowdsec["config"]["console.yaml"]
        self.assertIsInstance(raw, str)
        console = yaml.safe_load(raw)
        self.assertIs(console["share_custom"], False)
        self.assertIs(console["share_tainted"], False)
        # Absent keys take CrowdSec's own default when `console.yaml` exists:
        # false for these two today, which is why they are written out rather
        # than relied on.
        self.assertIs(console["share_manual_decisions"], False)
        self.assertIs(console["share_context"], False)

    def test_both_workloads_listen_on_6060(self):
        # The chart's probes GET `/metrics` on port 6060 for both workloads, and
        # it configures no listener of its own. An agent without this block never
        # becomes Ready; a LAPI without it does the same.
        agent = self.crowdsec["config"]["agent_config.yaml.local"]
        self.assertIn("listen_port: 6060", agent)
        self.assertIn("listen_addr: 0.0.0.0", agent)
        lapi = self.crowdsec["config"]["config.yaml.local"]
        self.assertIn("listen_port: 6060", lapi)
        self.assertIn("auto_registration", lapi)

    def test_the_lapi_uses_sqlite_wal_mode(self):
        # Without WAL the LAPI logs "sqlite is not using WAL mode, LAPI might
        # become unresponsive when inserting the community blocklist" on every
        # 2-hour CAPI pull, when it inserts ~15,000 decisions in one transaction.
        config = yaml.safe_load(self.crowdsec["config"]["config.yaml.local"])
        self.assertIs(config["db_config"]["use_wal"], True)

    def test_the_runbook_records_the_hub_data_and_the_bot_detection_flag(self):
        # The hub data now installs at start on the LAPI and agents through
        # `hub-data` / the agent entrypoint; bot_detection stays an AppSec
        # challenge-runtime flag in v1.8.3. The runbook is the record.
        text = (ROOT / "docs/runbooks/crowdsec.md").read_text()
        self.assertIn("GeoLite2-City.mmdb", text)
        self.assertIn('cs_features{feature="bot_detection"}', text)
        self.assertIn("hub-data", text)
        self.assertIn("cscli hub upgrade", text)
        self.assertIn("get pods -l type=agent", text)

    def test_the_whitelist_covers_every_range_a_ban_must_never_reach(self):
        files = self.crowdsec["config"]["postoverflows"]["s01-whitelist"]
        self.assertEqual(len(files), 1)
        text = next(iter(files.values()))
        for cidr in WHITELIST_RANGES:
            self.assertIn(cidr, text)
        for node in ("192.168.1.41", "192.168.1.27", "192.168.1.46", "192.168.1.48"):
            self.assertIn(node, text)

    def test_the_whitelist_is_a_postoverflow_so_no_decision_is_ever_created(self):
        # The chart mounts `config.postoverflows.s01-whitelist` in the agent; a
        # whitelist written as a scenario or a parser would excuse a decision
        # instead of preventing it.
        self.assertNotIn("whitelist", self.crowdsec["config"].get("scenarios", {}))
        self.assertNotIn("whitelist", self.crowdsec["config"].get("parsers", {}))

    def test_the_application_deploys_into_security_and_has_no_auto_sync(self):
        app = yaml.safe_load(APP.read_text())
        self.assertEqual(app["spec"]["destination"]["namespace"], "security")
        self.assertEqual(app["spec"]["source"]["path"], "cluster/helm/security/crowdsec")
        self.assertNotIn("automated", yaml.safe_dump(app["spec"]["syncPolicy"]))

    def test_the_host_service_is_a_clusterip_and_publishes_nothing(self):
        # A NodePort answers on every node's LAN address, which puts the LAPI's
        # management surface in front of every device on the house network. A
        # ClusterIP answers the node that runs the bouncer and nothing else.
        spec = without_comments((CHART / "templates/lapi-host-service.yaml").read_text())
        self.assertIn("type: ClusterIP", spec)
        self.assertNotIn("NodePort", spec)
        self.assertNotIn("nodePort", spec)
        self.assertNotIn("192.168.", spec)

    def test_the_host_service_pins_its_address_inside_the_service_network(self):
        # The address is written into the bouncer's host configuration, so it
        # must be fixed in this file rather than allocated at creation.
        spec = without_comments((CHART / "templates/lapi-host-service.yaml").read_text())
        address = re.search(r"^  clusterIP: (\S+)$", spec, re.MULTILINE).group(1)
        self.assertIn(ipaddress.ip_address(address), ipaddress.ip_network("10.43.0.0/16"))

    def test_no_template_publishes_a_port_on_a_node(self):
        templates = sorted((CHART / "templates").glob("*.yaml"))
        self.assertTrue(templates)
        for path in templates:
            spec = without_comments(path.read_text())
            self.assertNotIn("NodePort", spec, path.name)
            self.assertNotIn("nodePort", spec, path.name)

    def test_the_registration_guard_is_enabled_and_targets_the_trap(self):
        # The chart's init container re-registers on every start and answers
        # `403 ... already exist` after an in-place restart (helm-charts#252,
        # fix #266 unmerged). The guard must replace exactly that pod: the
        # registering init container, restarted repeatedly, on a pod that never
        # became Ready — and nothing else.
        guard = yaml.safe_load((CHART / "values.yaml").read_text())["guard"]
        self.assertTrue(guard["enabled"])
        spec = without_comments((CHART / "templates/agent-guard.yaml").read_text())
        self.assertIn("kind: CronJob", spec)
        self.assertIn("wait-for-lapi-and-register", spec)
        # The count is tested as a number, never as a bare `$2 >= 3`: a pod
        # without that init container renders the Ready status into $2, and awk
        # compares the string "False" against 3, which is true. The first
        # version matched every not-Ready pod, its own included.
        self.assertIn("$2 ~ /^[0-9]+$/", spec)
        self.assertIn("$2 + 0 >= 3", spec)
        self.assertNotIn("$2 >= 3", spec)
        self.assertIn('$3 != "True"', spec)
        self.assertIn("delete pod", spec)
        self.assertIn("--ignore-not-found", spec)
        # The Role grants get/list/delete, not watch; a waiting delete answers
        # 403 because of it.
        self.assertIn("--wait=false", spec)

    def test_the_registration_guard_matches_only_the_stuck_pods(self):
        # Run the guard's own awk program over the shapes `kubectl get pods`
        # produces, so a change to the selector is proven rather than described.
        spec = without_comments((CHART / "templates/agent-guard.yaml").read_text())
        program = re.search(r"awk '([^']+)'", spec).group(1)
        cases = {
            "crowdsec-agent-abc 0 True": False,
            "crowdsec-agent-abc 2 False": False,
            "crowdsec-agent-abc 3 False": True,
            "crowdsec-agent-abc 7 False": True,
            "crowdsec-agent-abc 3 True": False,
            # No registering init container: the Ready status lands in $2.
            "crowdsec-agent-guard-abc  False": False,
            "crowdsec-lapi-abc  True": False,
            "crowdsec-web-ui-abc  False": False,
        }
        for line, expected in cases.items():
            result = subprocess.run(
                ["awk", program], input=line + "\n", capture_output=True, text=True, check=True
            )
            self.assertEqual(bool(result.stdout.strip()), expected, line)

    def test_the_registration_guard_can_only_delete_pods_in_its_namespace(self):
        # A workaround should not carry more privilege than its job. It is a
        # namespaced Role with three verbs on pods, never a ClusterRole, and it
        # names no Secret: an agent that could read the LAPI secrets would be a
        # worse bug than the one being papered over.
        spec = without_comments((CHART / "templates/agent-guard.yaml").read_text())
        self.assertIn("kind: Role", spec)
        self.assertNotIn("kind: ClusterRole", spec)
        self.assertIn('resources: ["pods"]', spec)
        self.assertIn('verbs: ["get", "list", "delete"]', spec)
        self.assertNotIn("secrets", spec.lower())

    def test_appsec_is_enabled_on_nas_with_the_designed_size(self):
        appsec = self.crowdsec["appsec"]
        self.assertTrue(appsec["enabled"])
        self.assertEqual(appsec["nodeSelector"], {"kubernetes.io/hostname": "nas"})
        self.assertEqual(appsec["replicas"], 1)
        self.assertEqual(appsec["strategy"]["type"], "Recreate")
        self.assertEqual(appsec["resources"]["requests"]["cpu"], "100m")
        self.assertEqual(appsec["resources"]["requests"]["memory"], "192Mi")
        self.assertEqual(appsec["resources"]["limits"]["memory"], "768Mi")
        # `null` removes the upstream 500m CPU limit the design does not set.
        self.assertIsNone(appsec["resources"]["limits"]["cpu"])

    def test_appsec_runs_the_in_band_rules_beside_the_out_of_band_crs(self):
        acquisitions = self.crowdsec["appsec"]["acquisitions"]
        self.assertEqual(len(acquisitions), 1)
        acquisition = acquisitions[0]
        self.assertEqual(acquisition["source"], "appsec")
        self.assertEqual(acquisition["listen_addr"], "0.0.0.0:7422")
        # `appsec-default` is the in-band pass (virtual patching and generic
        # rules), declared first; `crs` stays out-of-band. This is upstream's
        # sample order, and the singular key must be gone: it names one config.
        self.assertEqual(
            acquisition["appsec_configs"],
            ["crowdsecurity/appsec-default", "crowdsecurity/crs"],
        )
        self.assertNotIn("appsec_config", acquisition)

    def test_the_three_appsec_collections_are_installed(self):
        env = {e["name"]: e.get("value") for e in self.crowdsec["appsec"]["env"]}
        self.assertEqual(
            set(env["COLLECTIONS"].split()),
            {
                "crowdsecurity/appsec-crs",
                "crowdsecurity/appsec-virtual-patching",
                "crowdsecurity/appsec-generic-rules",
            },
        )

    def test_appsec_metrics_are_scraped_by_annotation(self):
        annotations = self.crowdsec["appsec"]["podAnnotations"]
        self.assertEqual(annotations["prometheus.io/scrape"], "true")
        self.assertEqual(annotations["prometheus.io/port"], "6060")

    def test_the_traefik_bouncer_key_is_a_secret_key_not_a_value(self):
        env = {e["name"]: e for e in self.crowdsec["lapi"]["env"]}
        ref = env["BOUNCER_KEY_traefik"]["valueFrom"]["secretKeyRef"]
        self.assertEqual((ref["name"], ref["key"]), ("crowdsec-bouncer-key", "traefik"))

    def test_auto_registration_is_open_to_the_registering_pods_node_subnets_only(self):
        # A registered machine can push alerts that become decisions, so the
        # addresses allowed to register are the registering pods' node CIDRs and
        # no others: not the LAN, not the tunnel inside it, not the pod network
        # at large. Two agents and the AppSec component register, one per node;
        # `rbp2` runs nothing that registers.
        config = yaml.safe_load(self.crowdsec["config"]["config.yaml.local"])
        ranges = config["api"]["server"]["auto_registration"]["allowed_ranges"]
        self.assertEqual(set(ranges), {"10.42.3.0/24", "10.42.2.0/24", "10.42.1.0/24"})
        for wide in (
            "192.168.0.0/16",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "127.0.0.1/32",
            "10.42.0.0/16",
        ):
            self.assertNotIn(wide, ranges)


_RENDER = None


def render():
    """Render the wrapper chart the way ArgoCD does, into its documents.

    `charts/` is gitignored (pattern D), so the chart is copied to a temporary
    directory and its dependency built there before rendering — the same steps
    ArgoCD runs at sync time. Cached: the build fetches from the Helm repo.
    """
    global _RENDER
    if _RENDER is None:
        _RENDER = _render()
    return _RENDER


def _render():
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp) / "crowdsec"
        shutil.copytree(CHART, work)
        # Chart.lock is gitignored scratch: a checkout can carry one that
        # predates the last Chart.yaml bump, and helm would then refuse to build.
        lock = work / "Chart.lock"
        if lock.exists():
            lock.unlink()
        subprocess.run(
            ["helm", "dependency", "build", str(work)],
            check=True,
            capture_output=True,
            text=True,
        )
        out = subprocess.run(
            [
                "helm", "template", "crowdsec", str(work),
                "-n", "security", "-f", str(work / "values.yaml"),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def lapi_pod_spec():
    """The one container spec of the LAPI Deployment, whichever name it keeps."""
    deployments = [d for d in render() if d["kind"] == "Deployment"]
    lapi = next(d for d in deployments if d["metadata"]["name"].endswith("-lapi"))
    return lapi["spec"]["template"]["spec"]["containers"][0]


class CapiRenderTests(unittest.TestCase):
    """CAPI is read from the rendered output, not from the flag that sets it.

    The LAPI is what talks to the Central API: it registers on first start and
    writes `online_api_credentials.yaml` to the config claim, which the backup
    matrix covers, so a rebuild keeps the identity. Chart 0.24.3 renders a
    registration Job *instead* when that claim is not persistent — and that Job
    wants a Secret this repository never makes. Asserting the values flag alone
    would stay green through a chart bump that flips the rendering condition
    (PR #1671); these tests read the manifests the cluster would apply.
    """

    def test_a_chart_bump_that_renders_a_registration_job_fails(self):
        jobs = [d["metadata"]["name"] for d in render() if d["kind"] == "Job"]
        self.assertEqual(
            jobs,
            [],
            "the config claim is not persistent, so the chart renders a CAPI "
            "registration Job that needs a Secret this repository does not make",
        )

    def test_the_lapi_pod_spec_does_not_disable_the_online_api(self):
        # `DISABLE_ONLINE_API` in the LAPI's own spec is the switch that takes
        # CAPI offline; its absence is what makes the blocklist work. The agent
        # and AppSec pods carry it on purpose — they never talk to CAPI
        # directly, the LAPI does — so this reads the LAPI's container alone.
        env = {e["name"] for e in lapi_pod_spec().get("env") or []}
        self.assertNotIn("DISABLE_ONLINE_API", env)

    def test_the_rendered_lapi_runs_the_hub_data_init_container(self):
        deployments = [d for d in render() if d["kind"] == "Deployment"]
        lapi = next(d for d in deployments if d["metadata"]["name"].endswith("-lapi"))
        spec = lapi["spec"]["template"]["spec"]
        init = next(c for c in spec.get("initContainers") or [] if c["name"] == "hub-data")
        volume_names = {v["name"] for v in spec["volumes"]}
        mounts = {m["name"]: m["mountPath"] for m in init["volumeMounts"]}
        self.assertEqual(set(mounts), {"crowdsec-config", "crowdsec-db"})
        self.assertLessEqual(set(mounts), volume_names)
        self.assertEqual(mounts["crowdsec-config"], "/etc/crowdsec")
        self.assertEqual(mounts["crowdsec-db"], "/var/lib/crowdsec/data")

    def test_the_rendered_agent_mounts_the_hub_data_empty_dir(self):
        daemonsets = [d for d in render() if d["kind"] == "DaemonSet"]
        agent_ds = next(
            d for d in daemonsets if d["metadata"]["name"].endswith("-agent")
        )
        spec = agent_ds["spec"]["template"]["spec"]
        volumes = {v["name"]: v for v in spec["volumes"]}
        self.assertIn("emptyDir", volumes["crowdsec-data"])
        agent = next(c for c in spec["containers"] if c["name"] == "crowdsec-agent")
        mounts = {m["name"]: m for m in agent["volumeMounts"]}
        self.assertEqual(mounts["crowdsec-data"]["mountPath"], "/var/lib/crowdsec/data")
        self.assertFalse(mounts["crowdsec-data"].get("readOnly", False))


class AuthentikLogLevelTests(unittest.TestCase):
    """The level is the other half of the detector: `Created Event` is INFO.

    It lives beside the CrowdSec tests because the parser is what needs it. The
    worker keeps `warning`: its info lines are task logs nobody reads, and
    `docs/authentik-worker-deadlocks.md` depends on the quiet.
    """

    def setUp(self):
        path = ROOT / "cluster/helm/authentik/values.yaml"
        self.authentik = yaml.safe_load(path.read_text())["authentik"]

    def _level(self, block):
        env = block.get("env") or []
        levels = [e.get("value") for e in env if e.get("name") == "AUTHENTIK_LOG_LEVEL"]
        self.assertLessEqual(len(levels), 1, "one entry per workload, or the name repeats")
        return levels[0] if levels else None

    def test_the_server_logs_the_event_the_parser_reads(self):
        self.assertEqual(self._level(self.authentik["server"]), "info")

    def test_the_worker_stays_quiet(self):
        self.assertEqual(self._level(self.authentik["worker"]), "warning")

    def test_the_level_appears_once_per_workload(self):
        # `global.env` is prepended to both workloads' lists, so a level there
        # and another in `server.env` puts the same name in one container twice.
        global_env = self.authentik["global"]["env"]
        self.assertNotIn("AUTHENTIK_LOG_LEVEL", {e["name"] for e in global_env})


if __name__ == "__main__":
    unittest.main()
