"""The first and only route the WAF inspects, read from the template itself.

The authentik chart depends on the upstream chart, so this test reads the local
template rather than building the dependency tree: the route is this repo's
object and the middleware names are the interface.
"""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ROUTE = ROOT / "cluster/helm/authentik/templates/ingressroute.yaml"


class AppSecRouteTests(unittest.TestCase):
    def setUp(self):
        self.text = ROUTE.read_text()

    def test_the_websecure_route_attaches_the_waf(self):
        self.assertIn("name: kube-system-crowdsec-appsec@kubernetescrd", self.text)

    def test_the_redirect_router_does_not(self):
        # The `web` router only answers a 301; buffering a body to inspect it
        # there is work for no decision, and it is not the route the design
        # measured.
        redirect = self.text.split("authentik-kub-home-redirect", 1)[1]
        self.assertNotIn("crowdsec-appsec", redirect)

    def test_the_public_route_does_not_gain_the_lan_gate(self):
        self.assertNotIn("lan-only", self.text)


if __name__ == "__main__":
    unittest.main()
