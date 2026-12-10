"""The Pi-hole liveness probe: what a LAN client depends on, dialled directly.

The pihole-exporter tells you what a Pi-hole reported, not whether it answers
DNS. It also freezes its last values when a fetch fails, so a Pi that answered
once and then stopped is invisible to `absent()`. The blackbox probe dials each
resolver on the address the inventory gives it, so the alert means what a client
experiences. A wrong address, a missing module or a job that quietly probes
nothing is silent until the day a resolver dies, which is what these assertions
prevent.
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
PROMETHEUS = ROOT / "cluster/helm/monitoring/prometheus/values.yaml"
BLACKBOX = ROOT / "cluster/helm/monitoring/blackbox-exporter/values.yaml"
INVENTORY = ROOT / "ansible/inventory/hosts.yml"


def load(path):
    return yaml.safe_load(path.read_text())


def inventory_address(host):
    hosts = load(INVENTORY)["all"]["children"]["edge"]["hosts"]
    return hosts[host]["ansible_host"]


class ModuleTests(unittest.TestCase):
    def setUp(self):
        self.modules = load(BLACKBOX)["blackbox"]["config"]["modules"]

    def test_the_pihole_module_asks_for_a_public_name(self):
        module = self.modules["dns_a_pihole"]
        self.assertEqual(module["prober"], "dns")
        self.assertEqual(module["dns"]["query_name"], "example.com")
        self.assertEqual(module["dns"]["query_type"], "A")
        self.assertEqual(module["dns"]["preferred_ip_protocol"], "ip4")

    def test_the_pihole_module_validates_no_answer(self):
        """Only the exchange matters: the Pi rewrites some names, so pinning an
        address here would fail a healthy resolver."""
        module = self.modules["dns_a_pihole"]
        self.assertNotIn("validate_answer_rrs", module["dns"])

    def test_the_lan_module_asks_a_name_pihole_answers_itself(self):
        """`grafana.kub.internal` comes from `02-my-wildcard-dns.conf`, so it
        never reaches the recursor: a failure here is lost local answers, not a
        dead upstream."""
        module = self.modules["dns_a_lan_kub_internal"]
        self.assertEqual(module["prober"], "dns")
        self.assertEqual(module["dns"]["query_name"], "grafana.kub.internal")
        self.assertEqual(module["dns"]["query_type"], "A")
        self.assertEqual(module["dns"]["preferred_ip_protocol"], "ip4")
        self.assertEqual(
            module["dns"]["validate_answer_rrs"]["fail_if_none_matches_regexp"],
            [r"192\.168\.1\.46"],
        )


class JobTests(unittest.TestCase):
    def setUp(self):
        self.jobs = load(PROMETHEUS)["prometheus"]["scrapeConfigs"]
        self.job = self.jobs["blackbox-pihole"]

    def test_the_job_probes_each_edge_pi_on_its_inventory_address(self):
        self.assertTrue(self.job["enabled"])
        self.assertEqual(self.job["scrape_interval"], "1m")
        self.assertEqual(self.job["metrics_path"], "/probe")
        targets = {}
        for entry in self.job["static_configs"]:
            for target in entry["targets"]:
                targets[(entry["labels"]["host"], entry["labels"]["check"])] = target
        self.assertEqual(
            targets,
            {
                ("rbp0", "public"): f"{inventory_address('rbp0')}:53",
                ("rbp0", "lan"): f"{inventory_address('rbp0')}:53",
                ("rbp1", "public"): f"{inventory_address('rbp1')}:53",
                ("rbp1", "lan"): f"{inventory_address('rbp1')}:53",
            },
        )

    def test_every_target_names_the_module_of_its_check(self):
        # The public question proves the recursor; the LAN one proves dnsmasq's
        # own answers. One module for both would test only one half of the path.
        expected = {"public": "dns_a_pihole", "lan": "dns_a_lan_kub_internal"}
        for entry in self.job["static_configs"]:
            self.assertEqual(
                entry["labels"]["module"], expected[entry["labels"]["check"]]
            )

    def test_the_job_rewrites_the_address_into_the_param(self):
        # The prober answers about whatever it is handed, so the target has to
        # travel as __param_target and the module as __param_module; the scrape
        # address is the prober's Service.
        relabels = self.job["relabel_configs"]
        pairs = [(r.get("source_labels"), r.get("target_label")) for r in relabels]
        self.assertIn((["__address__"], "__param_target"), pairs)
        self.assertIn((["__param_target"], "instance"), pairs)
        self.assertIn((["module"], "__param_module"), pairs)
        addresses = [r["replacement"] for r in relabels if r.get("target_label") == "__address__"]
        self.assertEqual(addresses, ["blackbox-exporter.monitoring.svc:9115"])


if __name__ == "__main__":
    unittest.main()
