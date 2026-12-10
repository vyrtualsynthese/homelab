"""The Traefik side of the AppSec call: the vendored plugin, its transport, and the key file.

The middleware in `traefik-gate` reads the key from a path the Traefik pod must
already have mounted; a typo in either file leaves the plugin failing at start-up.
The plugin itself is a local module since card #1241: the chart carries its source
and a ConfigMap mounts it, so nothing is fetched at start-up - which only holds if
the `items` list still names every vendored file.
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/platform/traefik"
VALUES = CHART / "values.yaml"
PLUGIN_DIR = CHART / "files/plugins/crowdsec-bouncer-traefik-plugin"
MODULE = "github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin"


def key_for(relative_path: str) -> str:
    """The ConfigMap key templates/plugin-configmap.yaml derives from a path."""
    key = relative_path.replace("/", "-").replace(".", "-")
    return key[1:] if key.startswith("-") else key


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.traefik = yaml.safe_load(VALUES.read_text())["traefik"]
        self.experimental = self.traefik["experimental"]

    def test_the_plugin_is_a_local_module_and_nothing_is_fetched(self):
        # A remote declaration would download the archive from plugins.traefik.io
        # on every start, into an emptyDir, with no checksum unless one is pinned.
        self.assertNotIn("plugins", self.experimental)
        local = self.experimental["localPlugins"]["crowdsec"]
        self.assertEqual(local["moduleName"], MODULE)
        self.assertEqual(local["type"], "localPath")
        self.assertEqual(local["mountPath"], f"/plugins-local/src/{MODULE}")
        self.assertTrue((PLUGIN_DIR / ".traefik.yml").is_file())

    def test_every_vendored_file_is_mounted_where_the_module_expects_it(self):
        # A ConfigMap volume is flat, so values.yaml rebuilds the tree from the
        # items list. A file missing from it is a module Yaegi cannot import, and
        # the failure surfaces as a 500 on the authentik route, not here.
        volumes = {v["name"]: v for v in self.traefik["deployment"]["additionalVolumes"]}
        local = self.experimental["localPlugins"]["crowdsec"]
        items = volumes[local["volumeName"]]["configMap"]["items"]
        mounted = {item["key"]: item["path"] for item in items}
        vendored = sorted(
            str(p.relative_to(PLUGIN_DIR)) for p in PLUGIN_DIR.rglob("*") if p.is_file()
        )
        self.assertGreater(len(vendored), 0)
        self.assertEqual(sorted(mounted.values()), vendored)
        for path in vendored:
            self.assertEqual(mounted[key_for(path)], path)

    def test_a_plugin_failure_does_not_stop_the_router(self):
        # The router is the house's front door; a plugin that cannot be read
        # must cost the WAF, not the whole cluster's ingress.
        self.assertFalse(self.experimental["abortOnPluginFailure"])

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
