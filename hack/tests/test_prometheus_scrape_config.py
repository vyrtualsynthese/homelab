"""The scrape drops that keep the head inside its budget.

`hack/tests` renders charts, but the prometheus wrapper's drop rules live in its values and
are easy to lose: a typo, a reordered entry or a deleted block is invisible to the cluster
until the head grows past the process. The two service-endpoint jobs are the pair that
matters here, because a Service carrying both scrape annotations is found by both.
"""

import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
VALUES = ROOT / "cluster/helm/monitoring/prometheus/values.yaml"

JOBS = ("kubernetes-service-endpoints", "kubernetes-service-endpoints-slow")


class ArgocdDropTests(unittest.TestCase):
    def setUp(self):
        values = yaml.safe_load(VALUES.read_text())
        self.configs = values["prometheus"]["scrapeConfigs"]

    def test_every_per_target_module_reaches_the_prober(self):
        """A job that names its module on the target must forward it.

        blackbox jobs without a `params` block read their module from the target's
        `module` label, which only reaches the prober through the
        `[module] -> __param_module` relabel. Without it the exporter falls back to
        `http_2xx` and probes a nameserver on port 53 with an HTTP GET, so every
        DNS check fails while `up` stays 1.
        """
        for job, config in self.configs.items():
            labels = [
                label
                for static in config.get("static_configs") or []
                for label in (static.get("labels") or {})
            ]
            if "module" not in labels or "module" in (config.get("params") or {}):
                continue
            with self.subTest(job=job):
                self.assertTrue(
                    any(
                        rule.get("source_labels") == ["module"]
                        and rule.get("target_label") == "__param_module"
                        for rule in config.get("relabel_configs") or []
                    ),
                    f"{job} labels each target with a module but never maps it to __param_module",
                )

    def argocd_entries(self, job):
        return [
            rule
            for rule in self.configs[job]["metric_relabel_configs"]
            if rule.get("action") == "drop"
            and rule.get("source_labels") == ["namespace", "__name__"]
            and "argocd;" in (rule.get("regex") or "")
        ]

    def litellm_drop(self, job):
        return [
            rule
            for rule in self.configs[job]["metric_relabel_configs"]
            if rule.get("action") == "drop"
            and rule.get("source_labels") == ["namespace", "__name__"]
            and (rule.get("regex") or "").startswith("litellm;")
        ]

    def test_pods_slow_job_drops_litellm_metadata_and_unemitted_series(self):
        entries = self.litellm_drop("kubernetes-pods-slow")
        self.assertEqual(len(entries), 1)
        regex = entries[0]["regex"]
        for family in (
            "litellm_.*_created",
            "litellm_active_users",
            "litellm_request_total_latency_metric_(count|sum)",
        ):
            self.assertIn(family, regex)

    def test_both_service_endpoint_jobs_drop_the_argocd_runtime_families(self):
        for job in JOBS:
            with self.subTest(job=job):
                entries = self.argocd_entries(job)
                self.assertEqual(len(entries), 1)
                regex = entries[0]["regex"]
                self.assertTrue(regex.startswith("argocd;"))
                for family in ("go_.*", "process_.*", "grpc_server_.*", "workqueue_.*"):
                    self.assertIn(family, regex)


if __name__ == "__main__":
    unittest.main()
