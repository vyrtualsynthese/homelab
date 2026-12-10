"""The docs-site builder runs as one unprivileged uid, and root only hands the claim over.

The builder parses every repository's `mkdocs.yml`, so the process that reads
untrusted input must not be root and must not own anything outside the volume it
writes. Every claim here is read from the rendered chart:

* the CronJob's whole pod runs as the uid in the values, with `runAsNonRoot` and
  the default seccomp profile;
* the builder container adds no capability — no `SETUID`/`SETGID` to become
  another user, no `DAC_OVERRIDE` to finish what that user produced;
* the one root left is the init container that takes the claim from whatever
  root-owned revision wrote it, and it holds `CHOWN` and nothing else;
* the Deployment prepares the site as the same uid, so the placeholder it writes
  belongs to the user the builder writes with;
* the pod still mounts no service-account token.
"""

import pathlib
import subprocess
import unittest

import yaml

CHART = pathlib.Path(__file__).resolve().parents[2] / "cluster" / "helm" / "docs-site"


def values():
    return yaml.safe_load((CHART / "values.yaml").read_text())


def docs():
    """The chart's rendered documents; a template error fails the test."""
    command = ["helm", "template", "docs-site", str(CHART), "-n", "docs"]
    out = subprocess.run(command, check=True, capture_output=True, text=True)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def by_kind(kind):
    return [d for d in docs() if d["kind"] == kind]


def pod_spec(document):
    if document["kind"] == "CronJob":
        return document["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    return document["spec"]["template"]["spec"]


def containers(spec):
    return (spec.get("initContainers") or []) + spec["containers"]


def named(spec, name):
    return next(c for c in containers(spec) if c["name"] == name)


class BuilderUidTests(unittest.TestCase):
    def test_the_builder_pod_is_the_uid_in_the_values(self):
        kubernetes = values()["builder"]
        spec = pod_spec(by_kind("CronJob")[0])
        self.assertEqual(spec["securityContext"]["runAsUser"], kubernetes["uid"])
        self.assertEqual(spec["securityContext"]["runAsGroup"], kubernetes["gid"])
        self.assertTrue(spec["securityContext"]["runAsNonRoot"])
        self.assertEqual(
            spec["securityContext"]["seccompProfile"]["type"], "RuntimeDefault"
        )

    def test_the_uid_is_not_root(self):
        self.assertNotEqual(values()["builder"]["uid"], 0)

    def test_the_builder_adds_no_capability(self):
        """`drop: [ALL]` with an `add` is the root shape this card removed."""
        builder = named(pod_spec(by_kind("CronJob")[0]), "builder")
        capabilities = builder["securityContext"]["capabilities"]
        self.assertEqual(capabilities["drop"], ["ALL"])
        self.assertNotIn("add", capabilities)
        self.assertFalse(builder["securityContext"]["allowPrivilegeEscalation"])

    def test_only_the_claim_hand_over_is_root(self):
        for document in by_kind("CronJob") + by_kind("Deployment"):
            spec = pod_spec(document)
            default = spec.get("securityContext", {}).get("runAsUser", 0)
            for container in containers(spec):
                uid = container.get("securityContext", {}).get("runAsUser", default)
                with self.subTest(document=document["kind"], container=container["name"]):
                    if container["name"] == "claim-ownership":
                        self.assertEqual(uid, 0)
                    else:
                        self.assertNotEqual(uid, 0, "a container runs as root")

    def test_the_claim_hand_over_holds_chown_and_nothing_else(self):
        init = named(pod_spec(by_kind("CronJob")[0]), "claim-ownership")
        capabilities = init["securityContext"]["capabilities"]
        self.assertEqual(capabilities["drop"], ["ALL"])
        self.assertEqual(capabilities["add"], ["CHOWN"])

    def test_the_hand_over_targets_the_build_uid(self):
        kubernetes = values()["builder"]
        target = f"chown -R {kubernetes['uid']}:{kubernetes['gid']} /data"
        for document in by_kind("CronJob") + by_kind("Deployment"):
            init = named(pod_spec(document), "claim-ownership")
            with self.subTest(document=document["kind"]):
                self.assertIn(target, init["command"][2])

    def test_the_deployment_prepares_the_site_as_the_build_uid(self):
        init = named(pod_spec(by_kind("Deployment")[0]), "prepare-site")
        context = init["securityContext"]
        self.assertEqual(context["runAsUser"], values()["builder"]["uid"])
        self.assertTrue(context["runAsNonRoot"])

    def test_the_job_mounts_no_service_account_token(self):
        spec = pod_spec(by_kind("CronJob")[0])
        self.assertFalse(spec["automountServiceAccountToken"])


if __name__ == "__main__":
    unittest.main()
