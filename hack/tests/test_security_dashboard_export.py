"""The exported security dashboard, checked where a panel changed meaning.

`cluster/helm/monitoring/grafana/export/security/dashboard.json` is a snapshot of
Grafana's database, not a source: nothing applies it. It is still read in a pull
request, so the two defects it carried in December 2026 are pinned here.

The first was one number for two things. `sum(fw_bouncer_banned_ips)` is the
kernel set, which the CAPI blocklist fills with about fifteen thousand entries on
the first pull; the panel called it "Bans active" and the tile read like an
incident count. It is now the local decisions, with the blocklist beside it and
named as such.

The second was the danger state, which could never say "calm": one of its terms
was `sum(fw_bouncer_banned_ips) > 0`, true for as long as a blocklist exists. The
same rule also cannot see a dead agent — the AppSec pod publishes
`cs_parser_hits_ok_total`, so the family-level `absent()` stayed green through the
40-hour outage on 2026-12-03. Both are checked here.
"""

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPORT = ROOT / "cluster/helm/monitoring/grafana/export/security/dashboard.json"

LOCAL = 'cs_active_decisions{origin="crowdsec"}'
AGENT_READY = (
    'sum(kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"})'
    " != bool "
    'sum(kube_daemonset_status_desired_number_scheduled{namespace="security",daemonset="crowdsec-agent"})'
)
APP_SEC = 'sum(absent(cs_features{feature="waf",type="appsec"}))'


class SecurityDashboardExportTests(unittest.TestCase):
    def setUp(self):
        body = json.loads(EXPORT.read_text())
        self.dashboard = body["dashboard"]
        self.panels = {panel["title"]: panel for panel in self.dashboard["panels"]}

    def test_the_danger_state_does_not_treat_the_blocklist_as_an_incident(self):
        # One term, one meaning: a blocklist that exists is not a reason to warn.
        # Checking that the family is *absent* is still a blind term and stays.
        expression = self.panels["Danger state"]["targets"][0]["expr"]
        self.assertNotIn("(sum(fw_bouncer_banned_ips) > bool 0", expression)
        # What is a reason to warn is a ban this installation created.
        self.assertIn(LOCAL, expression)

    def test_the_danger_state_sees_one_dead_agent(self):
        expression = self.panels["Danger state"]["targets"][0]["expr"]
        self.assertIn(AGENT_READY, expression)
        # `!= bool` rather than `<`: a plain comparison keeps the ready count as
        # its value, so `0 < 2` — the whole DaemonSet down — is a `0` the tile
        # reads as calm. The `bool` turns the disagreement into a `1`.
        self.assertNotIn(
            'kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"}) < ',
            expression,
        )
        # `absent()` on a selector carries the selector's labels, and a labelled
        # series is dropped from an arithmetic sum of label-free ones — it has to
        # be summed away, or the term silently does nothing.
        self.assertIn(
            'sum(absent(kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"}))',
            expression,
        )

    def test_the_danger_state_sees_a_dead_appsec_component(self):
        # The WAF is fail-open, so a dead `crowdsec-appsec` blocks nothing and
        # appears in no request count. Its scrape is the only signal, and the
        # term must name the series only it publishes: the LAPI and the agents
        # carry `cs_features{feature="waf"}` too, valued 0.
        expression = self.panels["Danger state"]["targets"][0]["expr"]
        self.assertIn(APP_SEC, expression)
        self.assertNotIn('absent(cs_features{feature="waf"})', expression)

    def test_the_ban_panel_names_the_two_sets_apart(self):
        targets = self.panels["Bans active"]["targets"]
        expressions = [target["expr"] for target in targets]
        legends = [target.get("legendFormat") for target in targets]
        self.assertIn("sum(cs_active_decisions{origin=\"crowdsec\"}) or vector(0)", expressions)
        self.assertIn("sum(fw_bouncer_banned_ips)", expressions)
        self.assertIn("local bans", legends)
        self.assertIn("blocklist", legends)

    def test_the_crowdsec_row_reads_the_detector_itself(self):
        # Six panels, each answering one question about the pipeline. The row
        # was added on 2026-12-11 because the first row says whether the cluster
        # is attacked, never whether the detector still looks.
        row = [p for p in self.dashboard["panels"] if p.get("title") == "CrowdSec"]
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["type"], "row")
        for title in (
            "Active decisions, by scenario and origin",
            "Alerts and bucket overflows, per hour",
            "Parser and node hits, per minute",
            "LAPI requests, by route, per minute",
            "Heartbeat and CAPI pull age",
            "AppSec: the authentik host's WAF",
        ):
            self.assertIn(title, self.panels)

    def test_the_heartbeat_panel_ignores_machines_whose_pod_is_gone(self):
        # The LAPI keeps a machine entry after its pod is removed; two sat 16 h
        # stale on 2026-12-11. A raw age would draw permanent red lines and a
        # rule on it would page once per rollout, so the query joins the running
        # pods. The LAPI keeps its own entry by name; the retired web UI does
        # not. The panel is a table now, and the CAPI pull's zero timestamp is
        # hidden until the next pull instead of drawing a 57-year spike.
        panel = self.panels["Heartbeat and CAPI pull age"]
        self.assertEqual(panel["type"], "table")
        self.assertEqual(panel["targets"][0]["instant"], True)
        expr = panel["targets"][0]["expr"]
        self.assertIn("cs_machines_last_heartbeat_timestamp", expr)
        self.assertIn("on(machine)", expr)
        self.assertIn('created_by_name=~"crowdsec-agent|crowdsec-appsec-.*"', expr)
        self.assertIn("time() - cs_machines_last_heartbeat_timestamp", expr)
        self.assertIn("max by (machine)", expr)
        self.assertNotIn("crowdsec-web-ui", expr)
        # The CAPI pull runs on an exact two-hour cycle; 9000 s is a missed one.
        self.assertIn('time() - cs_capi_last_pull_timestamp{type="lapi"}', expr)
        self.assertIn('max(cs_capi_last_pull_timestamp{type="lapi"}) > 0', expr)

    def test_the_waf_panel_names_the_host_and_splits_the_two_layers(self):
        panel = self.panels["AppSec: the authentik host's WAF"]
        expressions = [target["expr"] for target in panel["targets"]]
        self.assertIn("sum(rate(cs_appsec_reqs_total[5m])) * 60", expressions)
        self.assertIn("sum by (type) (rate(cs_appsec_rule_hits[5m])) * 60", expressions)
        # The LAPI and the agents publish `cs_features{feature="waf"} = 0`, so
        # the running-state query has to name the AppSec pod's own series.
        self.assertIn('max(cs_features{feature="waf",type="appsec"})', expressions)
        self.assertIn("authentik", panel["description"])

    def test_the_danger_state_reads_the_capi_guard(self):
        # A CAPI ban on the LAN and a missing allowlist are both "act now": the
        # first refuses the operator's own network, the second silently removes
        # the filter the next blocklist pull passes through. Each term is
        # `bool` so a false one is still a 0 sample, and `or vector(0)` keeps a
        # family that has never published from blanking the sum.
        expression = self.panels["Danger state"]["targets"][0]["expr"]
        self.assertIn(
            "(sum(homelab_crowdsec_capi_guarded_decisions) > bool 0 or vector(0))",
            expression,
        )
        self.assertIn(
            "(sum(homelab_crowdsec_allowlist_items) != bool 8 or vector(0))",
            expression,
        )

    def test_the_capi_guard_panel_names_the_two_numbers(self):
        panel = self.panels["CAPI guard"]
        self.assertEqual(panel["type"], "stat")
        legends = [target.get("legendFormat") for target in panel["targets"]]
        self.assertEqual(legends, ["guarded", "allowlisted"])
        expressions = [target["expr"] for target in panel["targets"]]
        self.assertIn("sum(homelab_crowdsec_capi_guarded_decisions)", expressions)
        self.assertIn("sum(homelab_crowdsec_allowlist_items)", expressions)

    def test_the_danger_state_sees_an_unarmed_capi_guard(self):
        # The same absent-family case as SecurityStackBlind: with no machine
        # credential the guard publishes nothing, and the tile must not read
        # that as calm.
        expression = self.panels["Danger state"]["targets"][0]["expr"]
        self.assertIn("absent(homelab_crowdsec_allowlist_items)", expression)

    def test_the_detail_row_answers_the_retired_web_ui_questions(self):
        # One named row carrying the four answers the card names: active
        # decisions by scenario/origin/country, top countries and cities in
        # 24 h, and the recent local alerts/decisions with their addresses.
        rows = [p for p in self.dashboard["panels"]
                if p.get("title") == "CrowdSec detail"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["type"], "row")
        titles = (
            "Which scenarios and countries are banned now?",
            "Where did local alerts come from in the last 24 h?",
            "Which cities sent alerts in the last 24 h?",
            "What did local alerts and decisions do recently?",
        )
        for title in titles:
            self.assertIn(title, self.panels)
        for title in (
            "Active decisions, by scenario and origin",
            "CAPI guard",
            "AppSec: the authentik host's WAF",
        ):
            self.assertIn(title, self.panels)

    def test_prometheus_never_carries_the_address_or_the_city(self):
        # Country, scenario and origin are bounded labels; the address and the
        # city are not, and go only to the gated Loki store as JSON lines.
        for title in (
            "Which scenarios and countries are banned now?",
            "Where did local alerts come from in the last 24 h?",
        ):
            target = self.panels[title]["targets"][0]
            self.assertEqual(target["datasource"]["type"], "prometheus")
            expr = target["expr"]
            self.assertIn("homelab_crowdsec_local_", expr)
            self.assertNotIn("ip", expr.lower().split("label_replace")[0])
            self.assertNotIn("city", expr)
            self.assertIn("country", expr)

    def test_top_cities_and_the_recent_table_read_loki_json_lines(self):
        cities = self.panels["Which cities sent alerts in the last 24 h?"]["targets"][0]
        self.assertEqual(cities["datasource"]["type"], "loki")
        self.assertIn('container="exporter"', cities["expr"])
        self.assertNotIn('container="security-exporter"', cities["expr"])
        self.assertIn('event="alert"', cities["expr"])
        self.assertIn('city != "unknown"', cities["expr"])
        recent = self.panels["What did local alerts and decisions do recently?"]
        self.assertEqual(recent["type"], "table")
        target = recent["targets"][0]
        self.assertEqual(target["datasource"]["type"], "loki")
        self.assertIn('container="exporter"', target["expr"])
        self.assertNotIn('container="security-exporter"', target["expr"])
        self.assertIn('event=~"alert|decision"', target["expr"])
        transform_ids = [t["id"] for t in recent.get("transformations", [])]
        self.assertIn("extractFields", transform_ids)

    def test_the_world_map_places_local_alerts_by_country(self):
        panel = self.panels["Where did local alerts come from in the last 24 h?"]
        self.assertEqual(panel["type"], "geomap")
        expr = panel["targets"][0]["expr"]
        self.assertIn("homelab_crowdsec_local_alerts_24h", expr)
        self.assertNotIn("topk", expr)
        layer = panel["options"]["layers"][0]
        self.assertEqual(layer["location"], {"mode": "lookup", "lookup": "lookup"})
        transforms = panel["transformations"]
        self.assertIn("labelsToFields", [t["id"] for t in transforms])
        self.assertEqual(
            transforms[-1]["options"]["renameByName"],
            {"country": "lookup", "Value": "alerts"},
        )

    def test_the_capi_guard_tiles_encode_their_expected_values(self):
        panel = self.panels["CAPI guard"]
        self.assertEqual(panel["options"]["colorMode"], "background")
        overrides = {o["matcher"]["options"]: o for o in panel["fieldConfig"]["overrides"]}
        self.assertEqual(
            overrides["guarded"]["properties"][0]["value"]["steps"][-1],
            {"color": "red", "value": 1},
        )
        allow = overrides["allowlisted"]["properties"][0]["value"]["steps"]
        self.assertEqual(allow[1], {"color": "green", "value": 8})
        self.assertEqual(allow[2], {"color": "red", "value": 9})
        text = [p for p in self.dashboard["panels"] if p["type"] == "text"]
        self.assertEqual(len(text), 1)
        self.assertIn("Guarded must be 0", text[0]["options"]["content"])
        self.assertIn("Allowlisted must be 8", text[0]["options"]["content"])
