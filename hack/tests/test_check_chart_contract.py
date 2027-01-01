import pathlib
import sys
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_chart_contract  # noqa: E402

LABELS = {
    "app.kubernetes.io/name": "app",
    "app.kubernetes.io/instance": "doc",
}


def manifest(*documents):
    """A rendered manifest with a Helm `# Source:` line per document."""
    parts = []
    for source, body in documents:
        parts.append(f"---\n# Source: {source}\n{body}")
    return "\n".join(parts) + "\n"


def deployment(labels=None, containers=None):
    labels = LABELS if labels is None else labels
    containers = containers if containers is not None else []
    return (
        "apiVersion: apps/v1\n"
        "kind: Deployment\n"
        "metadata:\n"
        "  name: app\n"
        "  labels:\n"
        + "".join(f"    {key}: {value}\n" for key, value in labels.items())
        + "spec:\n"
        "  template:\n"
        "    metadata:\n"
        "      labels:\n"
        + "".join(f"        {key}: {value}\n" for key, value in labels.items())
        + "    spec:\n"
        "      containers: []\n"
    )


def workload(name="app", liveness=None, readiness=None, kind="Deployment"):
    container = {"name": "app", "image": "example/app:1"}
    if liveness is not None:
        container["livenessProbe"] = liveness
    if readiness is not None:
        container["readinessProbe"] = readiness
    return {
        "apiVersion": "apps/v1",
        "kind": kind,
        "metadata": {"name": name, "labels": dict(LABELS)},
        "spec": {
            "template": {
                "metadata": {"labels": dict(LABELS)},
                "spec": {"containers": [container]},
            }
        },
    }


HTTP = {"httpGet": {"path": "/ping", "port": "http"}}


class ParseTests(unittest.TestCase):
    def test_documents_keep_their_source_path(self):
        text = manifest(("app/templates/deployment.yaml", deployment()))
        parsed = check_chart_contract.parse_documents(text)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][0], "app/templates/deployment.yaml")
        self.assertEqual(parsed[0][1]["kind"], "Deployment")

    def test_only_templates_owned_by_the_chart_are_selected(self):
        text = manifest(
            ("app/templates/deployment.yaml", deployment()),
            ("app/charts/dependency/templates/service.yaml", "kind: Service\nmetadata:\n  name: dep\n"),
        )
        parsed = check_chart_contract.parse_documents(text)
        owned = check_chart_contract.owned_documents(parsed, "app")
        self.assertEqual([source for source, _ in owned], ["app/templates/deployment.yaml"])

    def test_a_chart_name_is_read_from_chart_yaml(self):
        directory = pathlib.Path("/tmp/example-chart")
        # chart_name reads the file; use a real temporary path.
        import tempfile
        directory = pathlib.Path(tempfile.mkdtemp())
        (directory / "Chart.yaml").write_text("apiVersion: v2\nname: nfs-provisioner\nversion: 0.1.0\n")
        self.assertEqual(check_chart_contract.chart_name(directory), "nfs-provisioner")


class LabelTests(unittest.TestCase):
    def test_a_labelled_object_passes(self):
        findings = check_chart_contract.validate_labels(
            [("app/templates/deployment.yaml", workload())], chart="cluster/helm/app"
        )
        self.assertEqual(findings, [])

    def test_a_missing_standard_label_is_a_finding(self):
        document = {"kind": "ConfigMap", "metadata": {"name": "settings", "labels": {"app.kubernetes.io/name": "app"}}}
        findings = check_chart_contract.validate_labels([("app/templates/config.yaml", document)], chart="cluster/helm/app")
        self.assertEqual(len(findings), 1)
        self.assertIn("ConfigMap/settings", findings[0])
        self.assertIn("app.kubernetes.io/instance", findings[0])

    def test_an_empty_label_value_does_not_count(self):
        document = {"kind": "Service", "metadata": {"name": "svc", "labels": {
            "app.kubernetes.io/name": "app", "app.kubernetes.io/instance": ""}}}
        findings = check_chart_contract.validate_labels([("app/templates/service.yaml", document)])
        self.assertEqual(len(findings), 1)
        self.assertIn("app.kubernetes.io/instance", findings[0])

    def test_a_pod_template_without_standard_labels_is_a_finding(self):
        document = workload()
        document["spec"]["template"]["metadata"]["labels"] = {"app.kubernetes.io/name": "app"}
        findings = check_chart_contract.validate_labels([("app/templates/deployment.yaml", document)])
        self.assertEqual(len(findings), 1)
        self.assertIn("pod template", findings[0])

    def test_a_helm_test_hook_is_skipped(self):
        document = {
            "kind": "Pod",
            "metadata": {
                "name": "test-app",
                "labels": {},
                "annotations": {"helm.sh/hook": "test"},
            },
        }
        self.assertEqual(check_chart_contract.validate_labels([("app/templates/test.yaml", document)]), [])

    def test_a_sync_hook_is_checked(self):
        document = {
            "kind": "Job",
            "metadata": {
                "name": "migrate",
                "labels": {},
                "annotations": {"helm.sh/hook": "pre-sync"},
            },
        }
        self.assertEqual(len(check_chart_contract.validate_labels([("app/templates/hook.yaml", document)])), 1)


class ReadinessTests(unittest.TestCase):
    def validate(self, document):
        return check_chart_contract.validate_readiness([("app/templates/deployment.yaml", document)])

    def test_a_different_readiness_probe_passes(self):
        document = workload(liveness=HTTP, readiness={"httpGet": {"path": "/ready", "port": "http"}})
        self.assertEqual(self.validate(document), [])

    def test_sharing_the_liveness_endpoint_is_a_finding(self):
        document = workload(liveness=HTTP, readiness={"httpGet": {"path": "/ping", "port": "http"}})
        findings = self.validate(document)
        self.assertEqual(len(findings), 1)
        self.assertIn("duplicates liveness", findings[0])

    def test_timing_fields_do_not_make_probes_different(self):
        document = workload(
            liveness=HTTP,
            readiness={"httpGet": {"path": "/ping", "port": "http"}, "periodSeconds": 5},
        )
        self.assertEqual(len(self.validate(document)), 1)

    def test_a_missing_readiness_probe_is_a_finding(self):
        findings = self.validate(workload(liveness=HTTP))
        self.assertEqual(len(findings), 1)
        self.assertIn("no readinessProbe", findings[0])

    def test_a_container_with_no_liveness_probe_is_not_required_to_have_readiness(self):
        self.assertEqual(self.validate(workload()), [])

    def test_a_batch_job_is_not_checked(self):
        document = workload(liveness=HTTP, kind="CronJob")
        document["spec"] = {"jobTemplate": {"spec": {"template": document["spec"]["template"]}}}
        self.assertEqual(self.validate(document), [])

    def test_every_workload_kind_is_read(self):
        for kind in ("StatefulSet", "DaemonSet", "ReplicaSet", "ReplicationController"):
            with self.subTest(kind=kind):
                self.assertEqual(len(self.validate(workload(liveness=HTTP, kind=kind))), 1)


class ExemptionTests(unittest.TestCase):
    def test_a_reasoned_marker_exempts_readiness_only(self):
        readme = "<!-- chart-contract: readiness exempt — no dependency can fail while it runs -->\n"
        document = workload(liveness=HTTP, readiness=HTTP)
        findings = check_chart_contract.validate_chart(
            [("app/templates/deployment.yaml", document)], "cluster/helm/app", readme
        )
        self.assertEqual(findings, [])

    def test_a_marker_without_a_reason_does_not_exempt(self):
        readme = "<!-- chart-contract: readiness exempt — -->\n"
        document = workload(liveness=HTTP, readiness=HTTP)
        findings = check_chart_contract.validate_chart(
            [("app/templates/deployment.yaml", document)], "cluster/helm/app", readme
        )
        self.assertEqual(len(findings), 2)

    def test_a_marker_does_not_exempt_missing_labels(self):
        readme = "<!-- chart-contract: readiness exempt — no dependency -->\n"
        document = workload(liveness=HTTP, readiness=HTTP)
        document["metadata"]["labels"] = {"app.kubernetes.io/name": "app"}
        findings = check_chart_contract.validate_chart(
            [("app/templates/deployment.yaml", document)], "cluster/helm/app", readme
        )
        self.assertEqual(len(findings), 1)
        self.assertIn("app.kubernetes.io/instance", findings[0])


if __name__ == "__main__":
    unittest.main()
