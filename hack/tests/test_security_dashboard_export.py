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
    'kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"}'
    " < "
    'kube_daemonset_status_desired_number_scheduled{namespace="security",daemonset="crowdsec-agent"}'
)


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

    def test_the_ban_panel_names_the_two_sets_apart(self):
        targets = self.panels["Bans active"]["targets"]
        expressions = [target["expr"] for target in targets]
        legends = [target.get("legendFormat") for target in targets]
        self.assertIn("sum(cs_active_decisions{origin=\"crowdsec\"}) or vector(0)", expressions)
        self.assertIn("sum(fw_bouncer_banned_ips)", expressions)
        self.assertIn("local bans", legends)
        self.assertIn("blocklist", legends)
