"""The LiteLLM chart renders one ordered model group per lane and no pacing job."""

import pathlib
import subprocess
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/llm/litellm"
NETWORK_POLICY = ROOT / "cluster/helm/platform/network-policy"

EXPECTED_LANES = {
    "build": [
        "openai/deepseek-v4.1-flash",
        "openai/deepseek/deepseek-v4.1-flash",
        "deepseek/deepseek-flash",
        "openai/deepseek-v4.1-flash-free",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "general": [
        "openai/mimo-v2.6-flash",
        "openai/xiaomi/mimo-v2.6-flash",
        "deepseek/deepseek-flash",
        "openai/mimo-v2.6-flash-free",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "summary": [
        "openai/mimo-v2.6-flash",
        "openai/xiaomi/mimo-v2.6-flash",
        "deepseek/deepseek-flash",
        "openai/mimo-v2.6-flash-free",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "summary-paid": [
        "openai/mimo-v2.6-flash",
        "openai/xiaomi/mimo-v2.6-flash",
        "deepseek/deepseek-flash",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "search": [
        "openai/iceman-contributor-free",
        "openai/mimo-v2.6-flash",
        "deepseek/deepseek-flash",
        "openai/deepseek-v4.1-flash-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "title": [
        "openai/iceman-contributor-free",
        "openai/mimo-v2.6-flash",
        "deepseek/deepseek-flash",
        "openai/deepseek-v4.1-flash-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "review": [
        "openai/xiaomi/mimo-v2.6-pro",
        "openai/mimo-v2.6-pro",
        "deepseek/deepseek-v4-pro",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "deep": [
        "openai/xiaomi/mimo-v2.6-pro",
        "openai/mimo-v2.6-pro",
        "deepseek/deepseek-v4-pro",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "audit": [
        "openai/xiaomi/mimo-v2.6-pro",
        "openai/mimo-v2.6-pro",
        "deepseek/deepseek-v4-pro",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
    "opus": [
        "openai/claude-opus-5-6",
        "openai/iceman-contributor-free",
        "openai/stealth/glyph-cluster:free",
    ],
}


def render(chart: pathlib.Path, *extra: str) -> list[dict]:
    out = subprocess.run(
        ["helm", "template", "litellm", str(chart), "--namespace", "litellm", *extra],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


class GatewayConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        docs = render(CHART)
        config = next(
            d for d in docs
            if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "litellm-config"
        )
        cls.config = yaml.safe_load(config["data"]["config.yaml"])

    def deployments_by_lane(self):
        lanes: dict[str, list[dict]] = {}
        for entry in self.config["model_list"]:
            lanes.setdefault(entry["model_name"], []).append(entry)
        return lanes

    def test_only_the_opencode_lanes_are_model_groups(self):
        self.assertEqual(set(self.deployments_by_lane()), set(EXPECTED_LANES))

    def test_each_lane_has_its_expected_deployments_in_priority_order(self):
        for lane, expected in EXPECTED_LANES.items():
            with self.subTest(lane=lane):
                deployments = self.deployments_by_lane()[lane]
                deployments.sort(key=lambda d: d["litellm_params"]["order"])
                self.assertEqual(
                    [d["litellm_params"]["order"] for d in deployments],
                    list(range(1, len(expected) + 1)),
                )
                self.assertEqual(
                    [d["litellm_params"]["model"] for d in deployments],
                    expected,
                )

    def test_opus_starts_on_the_opencode_console_endpoint_and_ends_on_free(self):
        deployments = sorted(
            self.deployments_by_lane()["opus"],
            key=lambda d: d["litellm_params"]["order"],
        )
        console = deployments[0]
        self.assertEqual(console["litellm_params"]["order"], 1)
        self.assertEqual(
            console["litellm_params"]["api_base"],
            "https://opencode.ai/inference/openai/v1",
        )
        self.assertEqual(
            console["litellm_params"]["api_key"],
            "os.environ/OPENCODE_GO_KEY",
        )
        self.assertEqual(
            [d["litellm_params"]["model"] for d in deployments[1:]],
            ["openai/iceman-contributor-free", "openai/stealth/glyph-cluster:free"],
        )

    def test_every_deployment_caps_its_cooldown(self):
        for entry in self.config["model_list"]:
            with self.subTest(
                lane=entry["model_name"], model=entry["litellm_params"]["model"]
            ):
                self.assertEqual(entry["model_info"].get("cooldown_time"), 60)

    def test_opus_declares_costs_the_openai_prefix_hides_from_the_cost_map(self):
        deployments = sorted(
            self.deployments_by_lane()["opus"],
            key=lambda d: d["litellm_params"]["order"],
        )
        console = deployments[0]
        self.assertEqual(console["litellm_params"]["order"], 1)
        info = console["model_info"]
        self.assertEqual(float(info.get("input_cost_per_token")), 4e-06)
        self.assertEqual(float(info.get("output_cost_per_token")), 2e-05)
        self.assertEqual(float(info.get("cache_read_input_token_cost")), 2e-07)

    def test_metered_hops_use_the_deepseek_adapter(self):
        for lane in (
            "build",
            "general",
            "summary",
            "summary-paid",
            "search",
            "title",
            "review",
            "deep",
            "audit",
        ):
            with self.subTest(lane=lane):
                deployments = self.deployments_by_lane()[lane]
                metered = [
                    d for d in deployments
                    if d["litellm_params"]["model"].startswith("deepseek/")
                ]
                self.assertEqual(len(metered), 1, lane)
                self.assertEqual(
                    metered[0]["litellm_params"]["api_base"],
                    "https://api.deepseek.com",
                )

    def test_metered_hops_enable_thinking_mode_by_default(self):
        for entry in self.config["model_list"]:
            if not entry["litellm_params"]["model"].startswith("deepseek/"):
                continue
            with self.subTest(lane=entry["model_name"]):
                self.assertEqual(entry["litellm_params"].get("thinking"), {"type": "enabled"})

    def test_prometheus_excludes_unread_labels_and_metrics(self):
        labels = set(self.config["litellm_settings"]["prometheus_exclude_labels"])
        metrics = set(self.config["litellm_settings"]["prometheus_exclude_metrics"])
        for label in ("client_ip", "user_agent", "hashed_api_key", "model_id", "api_base"):
            self.assertIn(label, labels)
        for label in ("requested_model", "model", "api_key_alias", "exception_status", "exception_class"):
            self.assertNotIn(label, labels)
        for metric in (
            "litellm_deployment_state",
            "litellm_llm_api_latency_metric",
            "litellm_requests_metric",
            "litellm_overhead_latency_metric",
        ):
            self.assertIn(metric, metrics)
        for metric in (
            "litellm_proxy_total_requests_metric",
            "litellm_proxy_failed_requests_metric",
            "litellm_request_total_latency_metric",
            "litellm_llm_api_time_to_first_token_metric",
            "litellm_deployment_total_requests",
            "litellm_deployment_failure_responses",
            "litellm_deployment_successful_fallbacks",
            "litellm_deployment_cooled_down",
            "litellm_in_flight_requests",
            "litellm_spend_metric",
            "litellm_total_tokens_metric",
            "litellm_remaining_api_key_budget_metric",
        ):
            self.assertNotIn(metric, metrics)

    def test_router_relies_on_order_not_fallback_lists(self):
        router = self.config["router_settings"]
        self.assertNotIn("fallbacks", router)
        self.assertNotIn("context_window_fallbacks", router)
        self.assertTrue(router["enable_pre_call_checks"])
        self.assertEqual(router["cooldown_time"], 60)
        self.assertEqual(router["num_retries"], 0)
        self.assertEqual(router["allowed_fails"], 0)

    def test_cooldown_and_timeout_fit_the_client_budget(self):
        self.assertLess(self.config["litellm_settings"]["request_timeout"], 120)
        self.assertEqual(self.config["litellm_settings"]["num_retries"], 0)

    def test_gateway_still_supports_db_models_and_forwarded_session_header(self):
        general = self.config["general_settings"]
        self.assertTrue(general["store_model_in_db"])
        self.assertTrue(general["forward_client_headers_to_llm_api"])


class ChartWithoutPaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render(CHART)

    def test_chart_renders_no_pacing_cronjob_or_script_configmap(self):
        self.assertEqual([d for d in self.docs if d["kind"] == "CronJob"], [])
        names = {d["metadata"]["name"] for d in self.docs if d["kind"] == "ConfigMap"}
        self.assertEqual(names, {"litellm-config"})
        self.assertFalse((CHART / "files/pace.py").exists())
        self.assertFalse((CHART / "templates/cronjob-pace.yaml").exists())
        self.assertFalse((CHART / "templates/configmap-pace.yaml").exists())

    def test_service_selects_only_the_gateway_pod(self):
        service = next(d for d in self.docs if d["kind"] == "Service")
        self.assertEqual(service["spec"]["selector"].get("app.kubernetes.io/component"), "gateway")

    def test_gateway_pod_is_pinned_with_memory_limits(self):
        deployment = next(d for d in self.docs if d["kind"] == "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "nuc0"})
        container = pod["containers"][0]
        self.assertIn("memory", container["resources"]["limits"])
        self.assertIn("memory", container["resources"]["requests"])


class NetworkPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render(
            NETWORK_POLICY,
            "-f",
            str(NETWORK_POLICY / "values/litellm.yaml"),
        )

    def policy(self, name):
        return next(
            d for d in self.docs
            if d["kind"] == "NetworkPolicy" and d["metadata"]["name"] == name
        )

    def test_no_pacing_policy_remains(self):
        names = {d["metadata"]["name"] for d in self.docs if d["kind"] == "NetworkPolicy"}
        self.assertNotIn("allow-egress-litellm-pace", names)
        for doc in self.docs:
            text = yaml.safe_dump(doc)
            with self.subTest(name=doc["metadata"]["name"]):
                self.assertNotIn("component: pace", text)

    def test_gateway_rules_select_only_the_gateway_pod(self):
        gateway_egress = self.policy("allow-egress-litellm")["spec"]["podSelector"]["matchLabels"]
        self.assertEqual(gateway_egress.get("app.kubernetes.io/component"), "gateway")
        gateway_ingress = self.policy("allow-litellm")["spec"]["podSelector"]["matchLabels"]
        self.assertEqual(gateway_ingress.get("app.kubernetes.io/component"), "gateway")

    def test_gateway_ingress_admits_only_traefik_and_prometheus_on_4000(self):
        rules = self.policy("allow-litellm")["spec"]["ingress"]
        peers = [peer for rule in rules for peer in rule.get("from") or []]
        labels = [(p.get("namespaceSelector") or {}).get("matchLabels", {}) for p in peers]
        self.assertIn("kube-system", {label.get("kubernetes.io/metadata.name") for label in labels})
        self.assertIn("monitoring", {label.get("kubernetes.io/metadata.name") for label in labels})
        for peer in peers:
            self.assertNotEqual(
                (peer.get("podSelector") or {}).get("matchLabels", {}).get(
                    "app.kubernetes.io/component"
                ),
                "pace",
            )

    def test_gateway_can_reach_authentik_for_oidc_sign_in(self):
        policy = self.policy("allow-egress-litellm")
        rules = policy["spec"]["egress"]
        peers = [peer for rule in rules for peer in rule.get("to") or []]
        self.assertTrue(
            any(p.get("ipBlock", {}).get("cidr") == "192.168.1.46/32" for p in peers),
            "authentik's LAN address must be allowed on 443",
        )
        self.assertTrue(
            any(
                (p.get("namespaceSelector") or {}).get("matchLabels", {}).get(
                    "kubernetes.io/metadata.name"
                )
                == "kube-system"
                and (p.get("podSelector") or {}).get("matchLabels", {}).get(
                    "app.kubernetes.io/name"
                )
                == "traefik"
                for p in peers
            ),
            "the Traefik pod is the endpoint the authentik hostname DNATs to",
        )

    def test_gateway_pod_carries_the_component_label(self):
        deployment = next(d for d in render(CHART) if d["kind"] == "Deployment")
        labels = deployment["spec"]["template"]["metadata"]["labels"]
        self.assertEqual(labels.get("app.kubernetes.io/component"), "gateway")


class GatewaySsoAndRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render(CHART)
        cls.deployment = next(
            d for d in cls.docs if d["kind"] == "Deployment" and d["metadata"]["name"] == "litellm"
        )
        cls.ingress = [
            d for d in cls.docs if d["kind"] == "IngressRoute"
        ]
        cls.config = next(
            d for d in cls.docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "litellm-config"
        )

    def gateway_env(self):
        container = self.deployment["spec"]["template"]["spec"]["containers"][0]
        return {e["name"]: e for e in container["env"]}

    def test_admin_ui_uses_generic_oidc_against_authentik(self):
        env = self.gateway_env()
        self.assertEqual(env["GENERIC_CLIENT_ID"]["value"], "litellm")
        self.assertEqual(
            env["GENERIC_CLIENT_SECRET"]["valueFrom"]["secretKeyRef"],
            {"name": "litellm-oidc", "key": "CLIENTSECRET"},
        )
        self.assertEqual(env["PROXY_BASE_URL"]["value"], "https://litellm.kub.internal")
        for name in (
            "GENERIC_AUTHORIZATION_ENDPOINT",
            "GENERIC_TOKEN_ENDPOINT",
            "GENERIC_USERINFO_ENDPOINT",
        ):
            self.assertTrue(
                env[name]["value"].startswith(
                    "https://authentik.kub.home.ashudev.com/application/o/"
                )
            )
        self.assertEqual(env["GENERIC_USER_ID_ATTRIBUTE"]["value"], "sub")
        self.assertEqual(env["GENERIC_ROLE_MAPPINGS_GROUP_CLAIM"]["value"], "groups")
        self.assertIn("authentik Admins", env["GENERIC_ROLE_MAPPINGS_ROLES"]["value"])
        self.assertEqual(env["GENERIC_ROLE_MAPPINGS_DEFAULT_ROLE"]["value"], "internal_user_viewer")

    def test_browser_surface_redirects_to_sso_and_docs_are_off(self):
        env = self.gateway_env()
        self.assertEqual(env["AUTO_REDIRECT_UI_LOGIN_TO_SSO"]["value"], "true")
        self.assertEqual(env["NO_DOCS"]["value"], "true")
        self.assertEqual(env["NO_OPENAPI"]["value"], "true")
        self.assertEqual(env["ROOT_REDIRECT_URL"]["value"], "/ui/")
        config = yaml.safe_load(self.config["data"]["config.yaml"])
        self.assertIs(config["general_settings"]["disable_password_login_when_sso_enabled"], True)

    def test_traefik_route_keeps_lan_only_and_blocks_metrics_and_openapi(self):
        self.assertEqual({d["metadata"]["name"] for d in self.ingress}, {"litellm", "litellm-redirect"})
        for route_doc in self.ingress:
            with self.subTest(name=route_doc["metadata"]["name"]):
                route = route_doc["spec"]["routes"][0]
                match = route["match"]
                self.assertIn("Host(`litellm.kub.internal`)", match)
                self.assertIn("!PathPrefix(`/metrics`)", match)
                self.assertIn("!PathPrefix(`/openapi.json`)", match)
                names = [m["name"] for m in route["middlewares"]]
                self.assertIn("kube-system-lan-only@kubernetescrd", names)
                self.assertNotIn("kube-system-authentik-forwardauth@kubernetescrd", names)


if __name__ == "__main__":
    unittest.main()
