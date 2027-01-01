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
APP = ROOT / "cluster/argocd/projects/platform/traefik.yaml"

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
        command = " ".join(self.container["command"] + self.container.get("args", []))
        self.assertIn(HEADER, command)
        self.assertIn(f"middleware.traefik.io/{NAME}", command)

    def test_the_patch_runs_without_a_shell(self):
        # registry.k8s.io/kubectl is distroless: it has no /bin/sh, so an
        # `sh -c` command start-errors on every run. The changing value comes
        # from the downward API instead, expanded by the kubelet into args.
        self.assertEqual(self.container["command"][0], "kubectl")
        self.assertNotIn("sh", self.container["command"])
        command = self.container["command"]
        self.assertIn("customResponseHeaders", " ".join(command))
        self.assertIn("--type=merge", command)
        self.assertIn("$(POD_NAME)", " ".join(command))
        env = {e["name"]: e for e in self.container["env"]}
        self.assertEqual(
            env["POD_NAME"]["valueFrom"]["fieldRef"]["fieldPath"], "metadata.name"
        )
        self.assertEqual(env["HOME"]["value"], "/tmp")

    def test_the_application_excludes_the_canary_field_from_its_diff(self):
        # Self-heal reverts the write within seconds — before Traefik's
        # debounce — so the router only ever builds the configuration it
        # already had. Measured 2026-12-11: two writes per run and no reload.
        app = yaml.safe_load(APP.read_text())
        rules = [
            rule for rule in app["spec"]["ignoreDifferences"]
            if rule.get("group") == "traefik.io"
            and rule.get("kind") == "Middleware"
            and rule.get("name") == NAME
        ]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["namespace"], "kube-system")
        self.assertEqual(
            rules[0]["jsonPointers"],
            [f"/spec/headers/customResponseHeaders/{HEADER}"],
        )

    def test_the_image_is_the_one_values_yaml_pins(self):
        # Pattern D: the wrapper pins every image it renders, so Renovate can
        # move the tag without editing the template or this test.
        values = yaml.safe_load((CHART / "values.yaml").read_text())
        image = values["providerCanary"]["image"]
        self.assertEqual(
            self.container["image"], f"{image['repository']}:{image['tag']}"
        )

    def test_the_job_is_bounded_in_time(self):
        # concurrencyPolicy Forbid plus no deadline is a probe that can hang
        # forever: no later run starts, and the rule's canary guard falls
        # silent exactly while the watch it tests is dead.
        self.assertEqual(self.cronjob["spec"]["jobTemplate"]["spec"]["backoffLimit"], 0)
        self.assertEqual(self.cronjob["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"], 300)
        self.assertEqual(self.cronjob["spec"]["startingDeadlineSeconds"], 300)
        self.assertEqual(self.cronjob["spec"]["failedJobsHistoryLimit"], 3)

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
        self.assertIn("requests", self.container["resources"])
        self.assertIn("limits", self.container["resources"])
        self.assertEqual(self.container["resources"]["limits"]["memory"], "32Mi")
        self.assertEqual(
            self.job["nodeSelector"], {"kubernetes.io/hostname": "nuc0"}
        )
        security = self.container["securityContext"]
        self.assertIs(security["allowPrivilegeEscalation"], False)
        self.assertIs(security["readOnlyRootFilesystem"], True)
        self.assertIs(security["runAsNonRoot"], True)
        self.assertEqual(security["runAsUser"], 65532)
        self.assertEqual(security["capabilities"]["drop"], ["ALL"])
        self.assertEqual(security["seccompProfile"]["type"], "RuntimeDefault")
        # The pod must not wear the router's name label: one selector change in
        # the upstream chart would otherwise adopt it.
        labels = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]
        self.assertEqual(labels["app.kubernetes.io/name"], NAME)
