import contextlib
import io
import pathlib
import sys
import unittest

import yaml

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_exposure  # noqa: E402


def violations(fixture):
    docs = [d for d in yaml.safe_load_all((HACK / "fixtures" / fixture).read_text()) if d]
    return check_exposure.check_documents(docs)


class GateTests(unittest.TestCase):
    def test_gated_route_passes(self):
        self.assertEqual(violations("gated.yaml"), [])

    def test_ungated_route_is_reported(self):
        found = violations("ungated.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("sonarr.kub.local", found[0])

    def test_every_route_in_a_document_is_checked(self):
        self.assertEqual(len(violations("duplicate-host.yaml")), 1)

    def test_bare_middleware_name_is_not_a_gate(self):
        self.assertEqual(len(violations("bare-name.yaml")), 1)

    def test_v3_field_is_accepted(self):
        self.assertEqual(violations("ipallowlist.yaml"), [])

    def test_the_old_field_name_is_reported(self):
        found = violations("ipwhitelist-gate.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("ipWhiteList", found[0])

    def test_core_ingress_annotation_is_checked(self):
        found = violations("ingress-annotation.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("koillection", found[0])

    def test_public_host_must_not_be_gated(self):
        found = violations("public-gated.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("public host gated", found[0])

    def test_public_host_without_gate_passes(self):
        found = violations("public-gated.yaml")
        self.assertFalse(any("seerr" in v for v in found))

    def test_traefik_dashboard_requires_the_gate(self):
        found = violations("helmchartconfig.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("traefik dashboard", found[0])
        self.assertIn("traefik:", found[0])

    def test_traefik_values_file_with_the_gate_passes(self):
        self.assertEqual(violations("traefik-values-gated.yaml"), [])

    def test_traefik_values_file_without_the_gate_is_reported(self):
        found = violations("traefik-values-ungated.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("traefik dashboard", found[0])

    def test_traefik_values_nested_under_a_wrapper_key_are_checked(self):
        found = violations("traefik-values-nested-ungated.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("traefik dashboard", found[0])

    def test_nested_traefik_values_file_with_the_gate_passes(self):
        self.assertEqual(violations("traefik-values-nested-gated.yaml"), [])

    def test_a_disabled_dashboard_route_needs_no_gate(self):
        self.assertEqual(violations("traefik-values-nested-disabled.yaml"), [])

    def test_traefik_dashboard_is_checked_when_the_values_do_not_parse(self):
        found = violations("helmchartconfig-malformed.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("traefik dashboard", found[0])

    def test_each_host_in_a_multi_host_route_is_evaluated(self):
        found = violations("mixed-hosts.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("sonarr.kub.local", found[0])

    def test_the_gate_itself_must_hold_both_ranges(self):
        found = violations("empty-gate.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("sourceRange", found[0])

    def test_a_layer_four_route_on_a_forwarded_port_passes(self):
        self.assertEqual(violations("l4-public.yaml"), [])

    def test_a_layer_four_route_on_another_port_is_reported(self):
        found = violations("l4-undeclared.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("minecraft-extra", found[0])

    def test_a_layer_four_route_with_no_entry_point_is_reported(self):
        found = violations("l4-no-entrypoint.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("no entryPoints", found[0])

    def test_only_the_undeclared_entry_point_of_a_layer_four_route_is_named(self):
        found = violations("l4-mixed-entrypoints.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("extra", found[0])
        self.assertNotIn("sttcp", found[0])

    def test_an_entry_point_written_as_a_string_is_read_as_one_name(self):
        self.assertEqual(violations("l4-string-entrypoint.yaml"), [])

    def test_a_layer_four_route_under_another_api_group_is_reported(self):
        found = violations("l4-wrong-api.yaml")
        self.assertEqual(len(found), 1)
        self.assertIn("misplaced-l4", found[0])
        self.assertIn("apiVersion", found[0])


class DispatchTests(unittest.TestCase):
    """One dispatcher decides what is checked and what is counted."""

    def test_a_traefik_http_route_is_http(self):
        doc = {"apiVersion": "traefik.io/v1alpha1", "kind": "IngressRoute"}
        self.assertEqual(check_exposure.route_kind(doc), "http")

    def test_a_traefik_layer_four_route_is_l4(self):
        for kind in ("IngressRouteTCP", "IngressRouteUDP"):
            doc = {"apiVersion": "traefik.io/v1alpha1", "kind": kind}
            self.assertEqual(check_exposure.route_kind(doc), "l4")

    def test_a_route_kind_outside_the_traefik_group_is_not_dispatched(self):
        doc = {"apiVersion": "networking.k8s.io/v1", "kind": "IngressRouteTCP"}
        self.assertIsNone(check_exposure.route_kind(doc))

    def test_a_non_route_kind_is_not_dispatched(self):
        doc = {"apiVersion": "traefik.io/v1alpha1", "kind": "Middleware"}
        self.assertIsNone(check_exposure.route_kind(doc))

    def test_the_counts_are_the_documents_the_checker_dispatches(self):
        docs = [
            {"apiVersion": "traefik.io/v1alpha1", "kind": "IngressRoute"},
            {"apiVersion": "traefik.io/v1alpha1", "kind": "IngressRoute"},
            {"apiVersion": "traefik.io/v1alpha1", "kind": "IngressRouteTCP"},
            {"apiVersion": "traefik.io/v1alpha1", "kind": "IngressRouteUDP"},
            {"apiVersion": "networking.k8s.io/v1", "kind": "IngressRouteTCP"},
            {"apiVersion": "traefik.io/v1alpha1", "kind": "Middleware"},
        ]
        self.assertEqual(check_exposure.route_counts(docs), (2, 2))

    def test_the_counts_ignore_a_route_kind_under_another_api_group(self):
        docs = [{"apiVersion": "networking.k8s.io/v1", "kind": "IngressRouteTCP"}]
        self.assertEqual(check_exposure.route_counts(docs), (0, 0))

    def test_the_counts_command_prints_the_dispatcher_counts(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = check_exposure.main(["--counts", str(HACK / "fixtures" / "gated.yaml")])
        self.assertEqual(status, 0)
        self.assertEqual(output.getvalue().strip(), "1 0")

    def test_the_report_command_prints_counts_then_manifest_and_values_violations(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            manifest = pathlib.Path(tmp) / "manifest.yaml"
            manifest.write_text(
                "apiVersion: traefik.io/v1alpha1\nkind: IngressRoute\n"
                "metadata: {name: exposed, namespace: media}\n"
                "spec:\n  entryPoints: [websecure]\n  routes:\n"
                "    - match: Host(`private.kub.local`)\n      kind: Rule\n"
                "      services: [{name: exposed, port: 80}]\n",
                encoding="utf-8",
            )
            values = pathlib.Path(tmp) / "values.yaml"
            values.write_text(
                "ingressRoute:\n  dashboard:\n    enabled: true\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = check_exposure.main(
                    ["--report", "--values", str(values), str(manifest)]
                )
        lines = output.getvalue().splitlines()
        self.assertEqual(status, 1)
        self.assertEqual(lines[0], "1 0")
        self.assertTrue(any("private.kub.local" in line for line in lines[1:]))
        self.assertTrue(any(line.startswith("values.yaml: ") for line in lines[1:]))


if __name__ == "__main__":
    unittest.main()
