import pathlib
import sys
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_pod_labels  # noqa: E402


def cronjob(template):
    """A CronJob document whose pod template is whatever the test hands in."""
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {"name": "expiry"},
        "spec": {"jobTemplate": {"spec": {"template": template}}},
    }


LABELLED = {
    "metadata": {"labels": {"app.kubernetes.io/name": "renovate"}},
    "spec": {"containers": []},
}


class PodTemplateTests(unittest.TestCase):
    def test_a_labelled_cronjob_is_clean(self):
        self.assertEqual(check_pod_labels.validate([cronjob(LABELLED)]), [])

    def test_a_template_with_no_labels_is_a_finding(self):
        document = cronjob({"metadata": {}, "spec": {}})
        findings = check_pod_labels.validate([document], chart="cluster/helm/renovate")
        self.assertEqual(len(findings), 1)
        self.assertIn("CronJob/expiry", findings[0])
        self.assertIn("no metadata.labels", findings[0])
        self.assertIn("cluster/helm/renovate", findings[0])

    def test_an_empty_labels_map_is_a_finding(self):
        findings = check_pod_labels.validate([cronjob({"metadata": {"labels": {}}})])
        self.assertEqual(len(findings), 1)

    def test_a_key_beside_metadata_is_a_finding(self):
        # The renovate defect: nindent 8 put the include at the template's own
        # level, so the keys parsed as siblings of metadata and spec.
        document = cronjob(
            {
                "metadata": {"labels": {"app.kubernetes.io/name": "renovate"}},
                "spec": {},
                "app.kubernetes.io/instance": "renovate",
            }
        )
        findings = check_pod_labels.validate([document])
        self.assertEqual(len(findings), 1)
        self.assertIn("app.kubernetes.io/instance", findings[0])
        self.assertIn("indentation", findings[0])

    def test_every_workload_kind_is_read(self):
        for kind in ("Deployment", "StatefulSet", "DaemonSet", "Job", "ReplicaSet"):
            document = {
                "kind": kind,
                "metadata": {"name": "app"},
                "spec": {"template": {"metadata": {}, "spec": {}}},
            }
            with self.subTest(kind=kind):
                self.assertEqual(len(check_pod_labels.validate([document])), 1)

    def test_a_pod_is_its_own_template(self):
        document = {"kind": "Pod", "metadata": {"name": "alone"}}
        findings = check_pod_labels.validate([document])
        self.assertEqual(len(findings), 1)
        self.assertIn("Pod/alone", findings[0])

    def test_an_object_with_no_pod_template_is_ignored(self):
        document = {"kind": "ConfigMap", "metadata": {"name": "settings"}}
        self.assertEqual(check_pod_labels.validate([document]), [])

    def test_an_empty_document_is_skipped(self):
        self.assertEqual(check_pod_labels.validate([None]), [])

    def test_a_helm_test_pod_is_skipped(self):
        # The crowdsec dependency renders its `helm test` pods; ArgoCD never
        # runs one, so its missing labels are not a convergence defect.
        document = {
            "kind": "Pod",
            "metadata": {
                "name": "test-agent",
                "annotations": {"helm.sh/hook": "test"},
            },
        }
        self.assertEqual(check_pod_labels.validate([document]), [])

    def test_a_sync_hook_is_still_checked(self):
        document = {
            "kind": "Job",
            "metadata": {
                "name": "migrate",
                "annotations": {"helm.sh/hook": "pre-sync"},
            },
            "spec": {"template": {"metadata": {}, "spec": {}}},
        }
        self.assertEqual(len(check_pod_labels.validate([document])), 1)


if __name__ == "__main__":
    unittest.main()
