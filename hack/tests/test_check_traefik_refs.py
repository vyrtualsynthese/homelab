import pathlib
import sys
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_traefik_refs  # noqa: E402


def route(name, middlewares, tls=None):
    document = {
        "apiVersion": "traefik.io/v1alpha1",
        "kind": "IngressRoute",
        "metadata": {"name": name, "namespace": "default"},
        "spec": {"routes": [{"match": "Host(`app.kub.internal`)", "middlewares": middlewares}]},
    }
    if tls is not None:
        document["spec"]["tls"] = tls
    return document


def middleware(name, namespace="kube-system"):
    metadata = {"name": name}
    if namespace is not None:
        metadata["namespace"] = namespace
    return {
        "apiVersion": "traefik.io/v1alpha1",
        "kind": "Middleware",
        "metadata": metadata,
    }


def tls_option(name, namespace="kube-system"):
    metadata = {"name": name}
    if namespace is not None:
        metadata["namespace"] = namespace
    return {
        "apiVersion": "traefik.io/v1alpha1",
        "kind": "TLSOption",
        "metadata": metadata,
    }


class DefinitionTests(unittest.TestCase):
    def test_a_kube_system_middleware_is_collected(self):
        definitions = check_traefik_refs.collect_definitions([middleware("lan-only")])
        self.assertIn(("Middleware", "kube-system", "lan-only"), definitions)

    def test_a_namespace_less_object_takes_the_file_default(self):
        definitions = check_traefik_refs.collect_definitions(
            [middleware("traefik-dashboard", namespace=None)],
            default_namespace="kube-system",
        )
        self.assertIn(("Middleware", "kube-system", "traefik-dashboard"), definitions)

    def test_an_object_of_another_kind_is_not_a_definition(self):
        definitions = check_traefik_refs.collect_definitions(
            [
                {
                    "apiVersion": "v1",
                    "kind": "ConfigMap",
                    "metadata": {"name": "lan-only", "namespace": "kube-system"},
                }
            ]
        )
        self.assertEqual(definitions, set())


class ReferenceTests(unittest.TestCase):
    def check(self, documents, definitions):
        return check_traefik_refs.validate(
            documents, definitions, source="cluster/helm/media-stack/sonarr"
        )

    def test_a_defined_middleware_satisfies_a_cross_namespace_reference(self):
        docs = [route("sonarr", [{"name": "kube-system-lan-only@kubernetescrd"}])]
        definitions = {("Middleware", "kube-system", "lan-only")}
        self.assertEqual(self.check(docs, definitions), [])

    def test_a_missing_middleware_is_reported_with_chart_and_name(self):
        docs = [route("sonarr", [{"name": "kube-system-lan-only@kubernetescrd"}])]
        findings = self.check(docs, set())
        self.assertEqual(len(findings), 1)
        self.assertIn("cluster/helm/media-stack/sonarr", findings[0])
        self.assertIn("IngressRoute/sonarr", findings[0])
        self.assertIn("lan-only", findings[0])
        self.assertIn("kube-system", findings[0])

    def test_a_hyphenated_middleware_name_is_parsed_whole(self):
        docs = [
            route(
                "legacy",
                [{"name": "kube-system-redirect-to-internal-tls@kubernetescrd"}],
            )
        ]
        definitions = {("Middleware", "kube-system", "redirect-to-internal-tls")}
        self.assertEqual(self.check(docs, definitions), [])

    def test_a_plain_name_and_namespace_reference_is_checked(self):
        docs = [
            route(
                "sonarr",
                [{"name": "lan-only", "namespace": "kube-system"}],
            )
        ]
        self.assertEqual(len(self.check(docs, set())), 1)
        self.assertEqual(
            self.check(docs, {("Middleware", "kube-system", "lan-only")}),
            [],
        )

    def test_a_middleware_in_another_namespace_does_not_satisfy_the_reference(self):
        docs = [route("sonarr", [{"name": "kube-system-lan-only@kubernetescrd"}])]
        definitions = {("Middleware", "default", "lan-only")}
        self.assertEqual(len(self.check(docs, definitions)), 1)

    def test_a_tls_option_reference_requires_a_tls_option(self):
        docs = [route("sonarr", [], tls={"options": {"name": "internal-tls", "namespace": "kube-system"}})]
        self.assertEqual(len(self.check(docs, {("Middleware", "kube-system", "internal-tls")})), 1)
        self.assertEqual(
            self.check(docs, {("TLSOption", "kube-system", "internal-tls")}),
            [],
        )

    def test_a_tls_option_in_another_namespace_does_not_satisfy_the_reference(self):
        docs = [route("sonarr", [], tls={"options": {"name": "internal-tls", "namespace": "kube-system"}})]
        self.assertEqual(len(self.check(docs, {("TLSOption", "default", "internal-tls")})), 1)

    def test_a_middleware_annotation_is_checked(self):
        docs = [
            {
                "apiVersion": "v1",
                "kind": "Service",
                "metadata": {
                    "name": "dashy",
                    "annotations": {
                        "traefik.ingress.kubernetes.io/router.middlewares": (
                            "kube-system-authentik-forwardauth@kubernetescrd,"
                            "kube-system-security@kubernetescrd"
                        )
                    },
                },
            }
        ]
        findings = self.check(docs, {("Middleware", "kube-system", "authentik-forwardauth")})
        self.assertEqual(len(findings), 1)
        self.assertIn("security", findings[0])

    def test_an_internal_reference_is_ignored(self):
        docs = [route("redirect", [{"name": "noop@internal"}])]
        self.assertEqual(self.check(docs, set()), [])

    def test_an_unrelated_namespace_reference_is_not_this_check(self):
        docs = [route("redirect", [{"name": "media-stack-plex-security@kubernetescrd"}])]
        self.assertEqual(self.check(docs, set()), [])


if __name__ == "__main__":
    unittest.main()
