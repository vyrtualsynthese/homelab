"""The synthetic reload canary: one object patched, one grant, one name across all of them."""

import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/platform/traefik"
NAME = "traefik-provider-canary"
HEADER = "X-Provider-Canary"

_RENDER = None


def render():
    global _RENDER
    if _RENDER is None:
        _RENDER = _render()
    return _RENDER


def _render():
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp) / "traefik"
        shutil.copytree(CHART, work)
        lock = work / "Chart.lock"
        if lock.exists():
            lock.unlink()
        subprocess.run(
            ["helm", "dependency", "build", str(work)],
            check=True, capture_output=True, text=True,
        )
        out = subprocess.run(
            ["helm", "template", "traefik", str(work),
             "-n", "kube-system", "-f", str(work / "values.yaml")],
            check=True, capture_output=True, text=True,
        ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def by_kind(kind):
    return [doc for doc in render() if doc["kind"] == kind]


class ProviderCanaryTests(unittest.TestCase):
    def setUp(self):
        self.middleware = {d["metadata"]["name"]: d for d in by_kind("Middleware")}[NAME]
        self.cronjob = {d["metadata"]["name"]: d for d in by_kind("CronJob")}[NAME]
        self.job = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.container = self.job["containers"][0]
        self.role = {d["metadata"]["name"]: d for d in by_kind("Role")}[NAME]

    def test_the_middleware_carries_the_header_the_job_rewrites(self):
        headers = self.middleware["spec"]["headers"]["customResponseHeaders"]
        self.assertIn(HEADER, headers)
        command = " ".join(self.container["command"] + self.container["args"])
        self.assertIn(HEADER, command)
        self.assertIn(f"middleware.traefik.io/{NAME}", command)

    def test_the_grant_names_one_object_and_two_verbs(self):
        rule = self.role["rules"][0]
        self.assertEqual(rule["apiGroups"], ["traefik.io"])
        self.assertEqual(rule["resources"], ["middlewares"])
        self.assertEqual(rule["resourceNames"], [NAME])
        self.assertEqual(sorted(rule["verbs"]), ["get", "patch"])

    def test_the_job_runs_every_ten_minutes_and_never_overlaps(self):
        self.assertEqual(self.cronjob["spec"]["schedule"], "*/10 * * * *")
        self.assertEqual(self.cronjob["spec"]["concurrencyPolicy"], "Forbid")
        self.assertEqual(self.job["serviceAccountName"], NAME)
        self.assertEqual(self.job["restartPolicy"], "Never")

    def test_the_container_is_bounded_and_pinned(self):
        self.assertEqual(self.container["image"], "registry.k8s.io/kubectl:v1.37.4")
        self.assertIn("requests", self.container["resources"])
        self.assertIn("limits", self.container["resources"])
        self.assertEqual(
            self.job["nodeSelector"], {"kubernetes.io/hostname": "nuc0"}
        )
        self.assertIs(self.container["securityContext"]["allowPrivilegeEscalation"], False)
