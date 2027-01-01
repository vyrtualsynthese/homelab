"""The AppSec middleware, rendered: the one object the authentik route attaches."""

import pathlib
import subprocess
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/platform/traefik-gate"


def render():
    out = subprocess.run(
        ["helm", "template", "test", str(CHART), "-f", str(CHART / "values.yaml")],
        check=True, capture_output=True, text=True,
    )
    return [d for d in yaml.safe_load_all(out.stdout) if d]


class AppSecMiddlewareTests(unittest.TestCase):
    def setUp(self):
        docs = render()
        self.middlewares = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Middleware"}
        self.middleware = self.middlewares["crowdsec-appsec"]
        self.plugin = self.middleware["spec"]["plugin"]["crowdsec"]

    def test_it_calls_the_appsec_service_in_appsec_mode(self):
        self.assertIs(self.plugin["enabled"], True)
        self.assertEqual(self.plugin["crowdsecMode"], "appsec")
        self.assertIs(self.plugin["crowdsecAppsecEnabled"], True)
        self.assertEqual(
            self.plugin["crowdsecAppsecHost"], "crowdsec-appsec-service.security:7422"
        )

    def test_every_failure_path_lets_the_sign_in_through(self):
        self.assertIs(self.plugin["crowdsecAppsecFailureBlock"], False)
        self.assertIs(self.plugin["crowdsecAppsecUnreachableBlock"], False)
        self.assertIs(self.plugin["crowdsecAppsecUnreadableBodyBlock"], False)
        # The cap is 1 MiB rather than the 10 MB default: the plugin buffers
        # what it inspects inside the router process, and this route answers
        # the internet. See the template's comment.
        self.assertEqual(self.plugin["crowdsecAppsecBodyLimit"], 1048576)

    def test_the_key_comes_from_the_mounted_file(self):
        self.assertEqual(
            self.plugin["crowdsecLapiKeyFile"], "/etc/crowdsec/traefik-bouncer-key"
        )
        self.assertNotIn("crowdsecLapiKey", self.plugin)


if __name__ == "__main__":
    unittest.main()
