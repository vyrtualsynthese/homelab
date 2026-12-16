"""The LiteLLM chart carries the pacing CronJob and its network policy."""

import pathlib
import subprocess
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/llm/litellm"
NETWORK_POLICY = ROOT / "cluster/helm/platform/network-policy"


def render(chart: pathlib.Path, *extra: str) -> list[dict]:
    out = subprocess.run(
        ["helm", "template", "litellm", str(chart), "--namespace", "litellm", *extra],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


class PaceCronJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = render(CHART)
        cls.cronjob = next(d for d in cls.docs if d["kind"] == "CronJob")

    def test_schedule_is_every_ten_minutes_paris_time(self):
        spec = self.cronjob["spec"]
        self.assertEqual(spec["schedule"], "*/10 * * * *")
        self.assertEqual(spec["timeZone"], "Europe/Paris")
        self.assertEqual(spec["concurrencyPolicy"], "Forbid")

    def test_job_has_no_api_token_and_is_pinned_with_memory_limits(self):
        pod = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "nuc0"})
        container = pod["containers"][0]
        self.assertIn("limits", container["resources"])
        self.assertIn("memory", container["resources"]["limits"])
        self.assertIn("requests", container["resources"])
        self.assertIn("memory", container["resources"]["requests"])

    def test_script_is_mounted_from_a_configmap_and_its_checksum_rolls_the_job(self):
        pod_template = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]
        self.assertIn("checksum/pace-script", pod_template["metadata"]["annotations"])
        pod = pod_template["spec"]
        mounts = pod["containers"][0]["volumeMounts"]
        script = next(m for m in mounts if m["mountPath"] == "/scripts")
        volume = next(v for v in pod["volumes"] if v["name"] == script["name"])
        configmap = next(
            d for d in self.docs
            if d["kind"] == "ConfigMap" and d["metadata"]["name"] == volume["configMap"]["name"]
        )
        self.assertEqual(
            configmap["data"]["pace.py"],
            (CHART / "files/pace.py").read_text(),
        )

    def test_pod_reads_its_secrets_and_gateway_url(self):
        pod = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        container = pod["containers"][0]
        env = {e["name"]: e for e in container["env"]}
        self.assertEqual(
            env["LITELLM_MASTER_KEY"]["valueFrom"]["secretKeyRef"],
            {"name": "litellm", "key": "LITELLM_MASTER_KEY"},
        )
        self.assertEqual(
            env["DEEPSEEK_KEY"]["valueFrom"]["secretKeyRef"],
            {"name": "litellm", "key": "DEEPSEEK_KEY"},
        )
        self.assertEqual(
            env["DISCORD_WEBHOOK_URL"]["valueFrom"]["secretKeyRef"],
            {"name": "litellm-pace", "key": "DISCORD_WEBHOOK_URL"},
        )
        self.assertEqual(
            env["LITELLM_OPENCODE_KEY"]["valueFrom"]["secretKeyRef"],
            {"name": "litellm-pace", "key": "LITELLM_OPENCODE_KEY"},
        )
        self.assertIn("litellm.litellm.svc.cluster.local", env["LITELLM_GATEWAY"]["value"])

    def test_pace_image_is_pinned_by_digest(self):
        pod = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        image = pod["containers"][0]["image"]
        self.assertIn("@sha256:", image)

    def test_service_selects_only_the_gateway_pod(self):
        service = next(d for d in self.docs if d["kind"] == "Service")
        selector = service["spec"]["selector"]
        self.assertEqual(selector.get("app.kubernetes.io/component"), "gateway")
        pace_labels = self.cronjob["spec"]["jobTemplate"]["spec"]["template"]["metadata"]["labels"]
        self.assertFalse(
            all(pace_labels.get(k) == v for k, v in selector.items()),
            "the Service selector must not match the pacing CronJob pods",
        )


class PaceNetworkPolicyTests(unittest.TestCase):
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

    def test_pace_pod_reaches_the_gateway_and_the_internet_on_443(self):
        policy = self.policy("allow-egress-litellm-pace")
        self.assertEqual(
            policy["spec"]["podSelector"]["matchLabels"].get("app.kubernetes.io/component"),
            "pace",
        )
        peers = [rule["to"][0] for rule in policy["spec"]["egress"]]
        self.assertTrue(any("podSelector" in p for p in peers))
        self.assertTrue(any(p.get("ipBlock", {}).get("cidr") == "0.0.0.0/0" for p in peers))

    def test_gateway_rules_do_not_also_select_the_pace_pod(self):
        gateway_egress = self.policy("allow-egress-litellm")["spec"]["podSelector"]["matchLabels"]
        self.assertEqual(gateway_egress.get("app.kubernetes.io/component"), "gateway")
        gateway_ingress = self.policy("allow-litellm")["spec"]["podSelector"]["matchLabels"]
        self.assertEqual(gateway_ingress.get("app.kubernetes.io/component"), "gateway")
        peer = self.policy("allow-egress-litellm-pace")["spec"]["egress"][0]["to"][0]
        self.assertEqual(peer["podSelector"]["matchLabels"].get("app.kubernetes.io/component"), "gateway")

    def test_gateway_ingress_admits_the_pace_pod_on_4000(self):
        rules = self.policy("allow-litellm")["spec"]["ingress"]
        pace_peers = [
            (peer, rule.get("ports") or [])
            for rule in rules
            for peer in rule.get("from") or []
            if (peer.get("podSelector") or {}).get("matchLabels", {}).get(
                "app.kubernetes.io/component"
            )
            == "pace"
        ]
        self.assertEqual(len(pace_peers), 1)
        _, ports = pace_peers[0]
        self.assertEqual(ports, [{"protocol": "TCP", "port": 4000}])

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

    def test_router_cooldown_and_timeout_fit_the_client_budget(self):
        config = yaml.safe_load(self.config["data"]["config.yaml"])
        self.assertEqual(config["router_settings"]["cooldown_time"], 60)
        self.assertLess(config["litellm_settings"]["request_timeout"], 120)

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
