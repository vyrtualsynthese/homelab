"""Tests for the network-policy chart's rendered shapes.

The security floor's one non-pod caller is the CrowdSec firewall bouncer on
`streaming`: a systemd service on the host, so it reaches `crowdsec-lapi-host`
from the node's own address and a NetworkPolicy sees an address, not a pod. The
chart rendered every peer as a selector until 2026-12-10, which left the LAPI
unreachable from `streaming` and the ban layer fail-open; these tests hold that
peer in place and keep the peer shape honest.
"""

import pathlib
import subprocess
import tempfile
import unittest

import yaml

CHART = pathlib.Path(__file__).resolve().parents[2] / "cluster/helm/platform/network-policy"
ROOT = pathlib.Path(__file__).resolve().parents[2]
INVENTORY = ROOT / "ansible/inventory/hosts.yml"
# `streaming`'s flannel address, the source the LAPI sees: kube-proxy
# masquerades Service traffic whose source is outside the cluster CIDR to it.
# `kubectl get node streaming -o jsonpath='{.spec.podCIDR}'` prints
# 10.42.3.0/24; the tunnel takes the subnet's first address.
BOUNCER_SOURCE = "10.42.3.0/32"


def render(values_file, namespace):
    out = subprocess.run(
        ["helm", "template", "network-policy", str(CHART), "-f", str(values_file),
         "--namespace", namespace],
        check=True, capture_output=True, text=True,
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def policy(docs, name):
    return next(d for d in docs if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == name)


class SecurityValuesTests(unittest.TestCase):
    def test_the_lapi_admits_the_host_bouncer_by_address(self):
        docs = render(CHART / "values/security.yaml", "security")
        lapi = policy(docs, "allow-lapi")
        by_cidr = {peer["ipBlock"]["cidr"]: rule["ports"] for rule in lapi["spec"]["ingress"]
                   for peer in rule["from"] if "ipBlock" in peer}
        self.assertIn(BOUNCER_SOURCE, by_cidr)
        self.assertEqual(by_cidr[BOUNCER_SOURCE], [{"protocol": "TCP", "port": 8080}])

    def test_the_exporter_may_reach_the_lapi_for_the_capi_guard(self):
        # The floor denies egress too, so the ingress allow on the LAPI is half
        # the path. Without this entry the login times out and the whole poll
        # raises, which freezes the timestamp SecurityStackBlind reads.
        docs = render(CHART / "values/security.yaml", "security")
        exporter = policy(docs, "allow-egress-security-exporter")
        lapi = [
            rule
            for rule in exporter["spec"]["egress"]
            if any(
                ((peer.get("podSelector") or {}).get("matchLabels") or {}).get("type") == "lapi"
                for peer in rule["to"]
            )
        ]
        self.assertEqual(len(lapi), 1)
        self.assertEqual(
            lapi[0]["to"],
            [{"podSelector": {"matchLabels": {"k8s-app": "crowdsec", "type": "lapi"}}}],
        )
        self.assertEqual(lapi[0]["ports"], [{"protocol": "TCP", "port": 8080}])

    def test_the_lapi_admits_the_security_exporter(self):
        # The CAPI guard reads `/v1/alerts` and `/v1/allowlists` from the LAPI
        # (card #1558). Without this allow the pod is running and the guard is
        # silently blind: the scrape still answers, so nothing else notices.
        docs = render(CHART / "values/security.yaml", "security")
        lapi = policy(docs, "allow-lapi")
        peers = {
            ((peer.get("podSelector") or {}).get("matchLabels") or {}).get(
                "app.kubernetes.io/name"
            ): rule["ports"]
            for rule in lapi["spec"]["ingress"]
            for peer in rule["from"]
        }
        self.assertEqual(peers.get("security-exporter"), [{"protocol": "TCP", "port": 8080}])

    def test_the_peer_is_the_node_pod_network_address_not_the_lan_one(self):
        # The trap this test exists for: kube-proxy SNATs node-originated
        # Service traffic to the node's flannel address, so a peer on the LAN
        # address renders, reads correctly, and changes nothing.
        docs = render(CHART / "values/security.yaml", "security")
        cidrs = {peer["ipBlock"]["cidr"] for rule in policy(docs, "allow-lapi")["spec"]["ingress"]
                 for peer in rule["from"] if "ipBlock" in peer}
        hosts = yaml.safe_load(INVENTORY.read_text())
        lan = hosts["all"]["children"]["cluster"]["hosts"]["streaming"]["ansible_host"]
        self.assertNotIn(f"{lan}/32", cidrs,
                         "the LAPI sees the snat-ed flannel address, never streaming's LAN one")

    def test_backup_streaming_reaches_minecraft_rcon_and_nothing_else(self):
        backup = render(CHART / "values/backup.yaml", "backup")
        egress = policy(backup, "allow-egress-backup-minecraft-rcon")["spec"]["egress"]
        self.assertEqual(len(egress), 1)
        self.assertEqual(egress[0]["to"], [{
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "minecraft"}},
            "podSelector": {"matchLabels": {"app.kubernetes.io/name": "minecraft-server"}},
        }])
        self.assertEqual(egress[0]["ports"], [{"protocol": "TCP", "port": 25575}])

        minecraft = render(CHART / "values/minecraft.yaml", "minecraft")
        accept = policy(minecraft, "allow-minecraft-server")["spec"]["ingress"]
        peers = [peer for rule in accept for peer in rule["from"]
                 if (peer.get("namespaceSelector") or {}).get("matchLabels", {}).get(
                     "kubernetes.io/metadata.name") == "backup"]
        self.assertEqual(peers, [{
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "backup"}},
            "podSelector": {"matchLabels": {
                "app.kubernetes.io/name": "backup",
                "homelab.io/backup-stream": "nodes-streaming",
            }},
        }])

    def test_prometheus_scrapes_minecraft_monitor_and_tickscope_ports(self):
        minecraft = render(CHART / "values/minecraft.yaml", "minecraft")
        accept = policy(minecraft, "allow-minecraft-server")["spec"]["ingress"]
        prometheus_rules = [
            rule
            for rule in accept
            for peer in rule["from"]
            if (peer.get("namespaceSelector") or {}).get("matchLabels", {}).get(
                "kubernetes.io/metadata.name"
            )
            == "monitoring"
        ]
        self.assertEqual(len(prometheus_rules), 1)
        peer = prometheus_rules[0]["from"][0]
        self.assertEqual(
            peer["podSelector"]["matchLabels"],
            {
                "app.kubernetes.io/name": "prometheus",
                "app.kubernetes.io/component": "server",
            },
        )
        self.assertEqual(
            sorted(p["port"] for p in prometheus_rules[0]["ports"]),
            [8080, 9101],
        )

    def test_minecraft_rcon_admits_no_lan_peer(self):
        minecraft = render(CHART / "values/minecraft.yaml", "minecraft")
        accept = policy(minecraft, "allow-minecraft-server")["spec"]["ingress"]
        peers = [peer for rule in accept for peer in rule["from"]]
        self.assertFalse(
            any("ipBlock" in peer for peer in peers),
            "Minecraft RCON is cluster-only; no LAN ipBlock peer may admit it",
        )
        rcon_peers = [peer for rule in accept if
                      any(p.get("port") == 25575 for p in rule.get("ports", []))
                      for peer in rule["from"]]
        self.assertEqual(len(rcon_peers), 1)
        self.assertEqual(
            (rcon_peers[0].get("namespaceSelector") or {}).get("matchLabels", {}).get(
                "kubernetes.io/metadata.name"),
            "backup",
        )

    def test_every_values_file_renders(self):
        for values_file in sorted((CHART / "values").glob("*.yaml")):
            with self.subTest(values_file=values_file.name):
                docs = render(values_file, values_file.stem)
                self.assertTrue(any(d["kind"] == "NetworkPolicy" for d in docs))

    def test_every_values_file_renders_both_floors(self):
        # Two NetworkPolicies in one template file without a `---` between them
        # parse as one document, so the first is silently pruned on sync. The
        # base values.yaml renders neither floor, which is why `check-charts.sh`
        # cannot see it; this reads each Values file an Application actually
        # pins and names the floors by their objects.
        for values_file in sorted((CHART / "values").glob("*.yaml")):
            with self.subTest(values_file=values_file.name):
                values = yaml.safe_load(values_file.read_text()) or {}
                self.assertTrue(values.get("defaultDeny"), "missing the ingress floor")
                self.assertTrue((values.get("egress") or {}).get("defaultDeny"),
                                "missing the egress floor")
                names = {d["metadata"]["name"] for d in render(values_file, values_file.stem)
                         if d["kind"] == "NetworkPolicy"}
                self.assertIn("default-deny-ingress", names)
                self.assertIn("default-deny-egress", names)


class PeerShapeTests(unittest.TestCase):
    def render_values(self, values):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as handle:
            yaml.safe_dump(values, handle)
            return handle.name

    def test_a_peer_without_a_source_is_refused(self):
        path = self.render_values({
            "defaultDeny": True,
            "accept": [{
                "name": "probe",
                "podSelector": {"app.kubernetes.io/name": "probe"},
                "from": [{"ports": [80]}],
            }],
        })
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            render(path, "probe")
        self.assertIn("a peer needs", caught.exception.stderr)

    def test_a_cidr_peer_renders_as_an_ipblock(self):
        path = self.render_values({
            "defaultDeny": True,
            "accept": [{
                "name": "probe",
                "podSelector": {"app.kubernetes.io/name": "probe"},
                "from": [{"cidr": "192.0.2.10/32", "ports": [443]}],
            }],
        })
        ingress = policy(render(path, "probe"), "allow-probe")["spec"]["ingress"]
        self.assertEqual(ingress, [{
            "from": [{"ipBlock": {"cidr": "192.0.2.10/32"}}],
            "ports": [{"protocol": "TCP", "port": 443}],
        }])

    def test_a_range_peer_is_refused(self):
        # One address is the whole justification for a cidr peer; a range
        # admits callers nobody named, and a typo (`0.0.0.0/0`) would open the
        # port to every pod and host the network reaches.
        path = self.render_values({
            "defaultDeny": True,
            "accept": [{
                "name": "probe",
                "podSelector": {"app.kubernetes.io/name": "probe"},
                "from": [{"cidr": "192.0.2.0/24", "ports": [443]}],
            }],
        })
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            render(path, "probe")
        self.assertIn("one address", caught.exception.stderr)

    def test_an_all_namespaces_peer_renders_the_cluster_wide_selector_and_udp(self):
        path = self.render_values({
            "defaultDeny": True,
            "accept": [{
                "name": "dns",
                "podSelector": {"k8s-app": "kube-dns"},
                "from": [{"allNamespaces": True, "ports": [53], "udpPorts": [53]}],
            }],
        })
        ingress = policy(render(path, "kube-system"), "allow-dns")["spec"]["ingress"]
        self.assertEqual(ingress, [{
            "from": [{"namespaceSelector": {}}],
            "ports": [
                {"protocol": "TCP", "port": 53},
                {"protocol": "UDP", "port": 53},
            ],
        }])

    def test_an_all_sources_peer_renders_the_public_ipblock_and_udp(self):
        path = self.render_values({
            "defaultDeny": True,
            "accept": [{
                "name": "entry",
                "podSelector": {"app.kubernetes.io/name": "traefik"},
                "from": [{"allSources": True, "ports": [443], "udpPorts": [53]}],
            }],
        })
        ingress = policy(render(path, "kube-system"), "allow-entry")["spec"]["ingress"]
        self.assertEqual(ingress, [{
            "from": [{"ipBlock": {"cidr": "0.0.0.0/0"}}],
            "ports": [
                {"protocol": "TCP", "port": 443},
                {"protocol": "UDP", "port": 53},
            ],
        }])

    def test_all_namespaces_and_all_sources_name_no_other_shape(self):
        cases = [
            {"allNamespaces": True, "namespace": "monitoring", "ports": [53]},
            {"allNamespaces": True, "allSources": True, "ports": [53]},
            {"allSources": True, "cidr": "192.0.2.10/32", "ports": [80]},
            {"allSources": True, "podSelector": {"app": "x"}, "ports": [80]},
        ]
        for peer in cases:
            with self.subTest(peer=peer):
                path = self.render_values({
                    "defaultDeny": True,
                    "accept": [{
                        "name": "probe",
                        "podSelector": {"app.kubernetes.io/name": "probe"},
                        "from": [peer],
                    }],
                })
                with self.assertRaises(subprocess.CalledProcessError):
                    render(path, "probe")

    def test_an_ingress_peer_without_ports_is_refused(self):
        path = self.render_values({
            "defaultDeny": True,
            "accept": [{
                "name": "probe",
                "podSelector": {"app.kubernetes.io/name": "probe"},
                "from": [{"namespace": "monitoring"}],
            }],
        })
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            render(path, "probe")
        self.assertIn("never opens every port", caught.exception.stderr)

    def test_the_public_servers_admit_udp_only_on_their_public_ports(self):
        docs = render(CHART / "values/kube-system.yaml", "kube-system")
        coredns = policy(docs, "allow-coredns")["spec"]["ingress"]
        self.assertIn(
            {"namespaceSelector": {}},
            [peer for rule in coredns for peer in rule["from"]],
        )
        traefik = policy(docs, "allow-traefik")["spec"]["ingress"]
        public = next(rule for rule in traefik if any("ipBlock" in p for p in rule["from"]))
        self.assertEqual(public["from"], [{"ipBlock": {"cidr": "0.0.0.0/0"}}])
        self.assertIn({"protocol": "UDP", "port": 21027}, public["ports"])
        self.assertNotIn({"protocol": "TCP", "port": 9100}, public["ports"])
        metrics = policy(docs, "allow-metrics-server")["spec"]["ingress"]
        self.assertTrue(all(
            peer.get("ipBlock", {}).get("cidr", "").endswith(".0/32")
            for rule in metrics for peer in rule["from"]
        ))
