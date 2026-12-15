"""The authentik wrapper's container hardening, rendered rather than grepped.

Every container the chart ships must meet requirement 15 of the chart contract,
and the server keeps its AppArmor exception from commit 47859685. The server and
worker also run with a read-only root filesystem, which only works while their
writable mount points stay emptyDirs.
"""

import pathlib
import sys
import unittest

import yaml

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import route_inventory  # noqa: E402

ROOT = HACK.parent
CHART = ROOT / "cluster/helm/authentik"


def manifests():
    rendered = route_inventory.render_chart(CHART)
    return [doc for doc in yaml.safe_load_all(rendered) if doc]


def workload(kind, name):
    for doc in manifests():
        if doc["kind"] == kind and doc["metadata"]["name"].endswith(name):
            return doc
    raise AssertionError(f"{kind}/{name} was not rendered")


class ContainerHardeningTests(unittest.TestCase):
    def test_every_container_drops_every_capability_and_cannot_escalate(self):
        for doc in manifests():
            if doc["kind"] not in ("Deployment", "Job"):
                continue
            spec = doc["spec"]["template"]["spec"]
            self.assertEqual(
                spec["securityContext"]["seccompProfile"]["type"],
                "RuntimeDefault",
                f"{doc['kind']}/{doc['metadata']['name']} pod seccomp",
            )
            containers = spec.get("containers", []) + spec.get("initContainers", [])
            for container in containers:
                with self.subTest(workload=f"{doc['kind']}/{doc['metadata']['name']}", container=container["name"]):
                    context = container["securityContext"]
                    self.assertIs(context["allowPrivilegeEscalation"], False)
                    self.assertEqual(context["capabilities"]["drop"], ["ALL"])

    def test_server_and_worker_run_non_root_on_a_read_only_root(self):
        for name in ("authentik-server", "authentik-worker"):
            deployment = workload("Deployment", name)
            spec = deployment["spec"]["template"]["spec"]
            container = spec["containers"][0]
            with self.subTest(deployment=name):
                self.assertEqual(spec["securityContext"]["fsGroup"], 1000)
                self.assertIs(container["securityContext"]["runAsNonRoot"], True)
                self.assertIs(container["securityContext"]["readOnlyRootFilesystem"], True)
                mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
                self.assertEqual(
                    len(mounts.values()), len(set(mounts.values())), "duplicate mountPath"
                )
                volumes = {v["name"]: v for v in spec["volumes"]}
                for volume, path in (
                    ("data", "/data"),
                    ("media", "/media"),
                    ("certs", "/certs"),
                    ("tmp", "/tmp"),
                ):
                    self.assertEqual(mounts[volume], path)
                    self.assertEqual(volumes[volume], {"name": volume, "emptyDir": {}})

    def test_server_keeps_the_apparmor_exception_and_worker_does_not_get_it(self):
        server = workload("Deployment", "authentik-server")["spec"]["template"]["spec"]["securityContext"]
        worker = workload("Deployment", "authentik-worker")["spec"]["template"]["spec"]["securityContext"]
        self.assertEqual(server["appArmorProfile"]["type"], "Unconfined")
        self.assertNotIn("appArmorProfile", worker)

    def test_worker_reload_hook_runs_non_root_on_a_read_only_root(self):
        spec = workload("Job", "authentik-worker-reload")["spec"]["template"]["spec"]
        self.assertEqual(spec["securityContext"]["seccompProfile"]["type"], "RuntimeDefault")
        self.assertIs(spec["securityContext"]["runAsNonRoot"], True)
        self.assertEqual(spec["securityContext"]["runAsUser"], 65534)
        container = spec["containers"][0]
        self.assertIs(container["securityContext"]["allowPrivilegeEscalation"], False)
        self.assertIs(container["securityContext"]["readOnlyRootFilesystem"], True)
        self.assertEqual(container["env"], [{"name": "HOME", "value": "/tmp"}])
        self.assertEqual(container["volumeMounts"], [{"name": "tmp", "mountPath": "/tmp"}])
        self.assertEqual(spec["volumes"], [{"name": "tmp", "emptyDir": {}}])


if __name__ == "__main__":
    unittest.main()
