"""No chart configures a public resolver other than DNS4EU's unfiltered pair.

A resolver sees every name the house asks for, so the EU-only provider rule
covers it, and Pi-hole is the only filter in the path. Two pods carry their own
resolvers because they must not resolve through the cluster, which makes their
`values.yaml` the one place a resolver address is written down: `blackbox-exporter`
asks DNS4EU, and `qbittorrent` asks the resolver inside its AirVPN tunnel. The
edge Pi-holes carry none: since 2026-12-10 they forward to Unbound, the recursor
in their own stack, which walks from the root servers.

The decision is `https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-27-public-dns-is-dns4eu-unfiltered.md`.
This test holds the chart half of it: the DNS4EU pair is the only public one
allowed, and each chart carries the resolver it is meant to.
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
HELM = ROOT / "cluster/helm"

DNS4EU = ["86.54.11.100", "86.54.11.200"]
AIRVPN = ["10.4.0.1"]
BANNED = {
    "1.1.1.1",
    "1.0.0.1",
    "1.1.1.2",
    "1.1.1.3",
    "9.9.9.9",
    "149.112.112.112",
    "8.8.8.8",
    "8.8.4.4",
}


def leaves(node, path=""):
    """Every scalar in a parsed YAML tree, with the path that reaches it."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from leaves(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from leaves(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


class NoForeignPublicResolver(unittest.TestCase):
    def test_no_chart_values_names_cloudflare_google_or_quad9(self):
        findings = []
        for path in sorted(HELM.rglob("values.yaml")):
            data = yaml.safe_load(path.read_text()) or {}
            for leaf_path, value in leaves(data):
                if value.strip() in BANNED:
                    findings.append(f"{path.relative_to(ROOT)}: {leaf_path} = {value}")
        self.assertEqual(
            findings,
            [],
            "a public resolver other than DNS4EU's unfiltered pair is configured:\n"
            + "\n".join(findings),
        )

    def test_blackbox_exporter_probes_through_dns4eu(self):
        chart = HELM / "monitoring/blackbox-exporter"
        data = yaml.safe_load((chart / "values.yaml").read_text())
        dns = data["blackbox"]["dnsConfig"]
        self.assertEqual(dns["nameservers"], DNS4EU)

    def test_qbittorrent_resolves_through_its_tunnel(self):
        chart = HELM / "media-stack/qbittorrent"
        data = yaml.safe_load((chart / "values.yaml").read_text())
        self.assertEqual(data["dns"]["nameservers"], AIRVPN)

    def test_pi_hole_forwards_to_its_recursor(self):
        settings = (
            ROOT / "ansible/playbooks/templates/runners/pihole.settings"
        ).read_text()
        self.assertIn("FTLCONF_dns_upstreams=127.0.0.1#5335\n", settings)
        self.assertNotIn("86.54.11.", settings, (
            "a public resolver beside the Pi-hole answers around the blocklist, "
            "and the recursor replaced it"
        ))
        compose = yaml.safe_load(
            (ROOT / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
        )
        self.assertIn("unbound", compose["services"], (
            "the recursor is the service the upstream name points at"
        ))

    def test_the_recursor_is_not_published_to_the_lan(self):
        compose = yaml.safe_load(
            (ROOT / "ansible/playbooks/templates/runners/docker-compose.yml").read_text()
        )
        for port in compose["services"]["unbound"]["ports"]:
            self.assertTrue(port.startswith("127.0.0.1:"), port)


if __name__ == "__main__":
    unittest.main()
