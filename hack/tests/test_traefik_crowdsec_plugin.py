"""The Traefik side of the AppSec call: the plugin declaration and the key file.

The middleware in `traefik-gate` reads the key from a path the Traefik pod must
already have mounted; a typo in either file leaves the plugin failing at start-up.
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
VALUES = ROOT / "cluster/helm/platform/traefik/values.yaml"


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.traefik = yaml.safe_load(VALUES.read_text())["traefik"]

    def test_the_plugin_is_pinned_to_the_release_tag(self):
        plugin = self.traefik["experimental"]["plugins"]["crowdsec"]
        self.assertEqual(
            plugin["moduleName"],
            "github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin",
        )
        self.assertEqual(plugin["version"], "v1.8.2")

    def test_a_plugin_failure_does_not_stop_the_router(self):
        # The router is the house's front door; a plugin that cannot be fetched
        # must cost the WAF, not the whole cluster's ingress.
        self.assertFalse(self.traefik["experimental"]["abortOnPluginFailure"])

    def test_the_bouncer_key_is_mounted_from_a_kube_system_secret(self):
        volumes = {v["name"]: v for v in self.traefik["deployment"]["additionalVolumes"]}
        secret = volumes["crowdsec-appsec-key"]["secret"]
        self.assertEqual(secret["secretName"], "crowdsec-bouncer-key")
        self.assertEqual(secret["items"], [{"key": "traefik", "path": "traefik-bouncer-key"}])
        mounts = {m["name"]: m for m in self.traefik["additionalVolumeMounts"]}
        self.assertEqual(mounts["crowdsec-appsec-key"]["mountPath"], "/etc/crowdsec")
        self.assertTrue(mounts["crowdsec-appsec-key"]["readOnly"])


if __name__ == "__main__":
    unittest.main()
