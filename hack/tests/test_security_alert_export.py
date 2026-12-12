"""The exported security rules, checked where a rule changed meaning.

`SecurityBanBurst` used to read the size of the kernel's ban set. That set is a
gauge, so the first CAPI blocklist pull raises it by thousands in one step and
the rule fires — on the one alert meant to say "something is happening here".
It now counts the decisions this installation created, which is what a burst is.
"""

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPORT = ROOT / "cluster/helm/monitoring/grafana/export/security/rules.json"

LOCAL_BURST = 'delta(sum(cs_active_decisions{origin="crowdsec"})[10m:1m])'


class SecurityAlertExportTests(unittest.TestCase):
    def setUp(self):
        self.rules = {rule["title"]: rule for rule in json.loads(EXPORT.read_text())}

    def test_the_burst_rule_counts_this_installation_and_not_the_blocklist(self):
        rule = self.rules["SecurityBanBurst"]
        self.assertEqual(rule["data"][0]["model"]["expr"], LOCAL_BURST)
        # The kernel set is what a blocklist pull moves. Reading it here is the
        # defect the expression change removes, so the whole rule is checked.
        self.assertNotIn("fw_bouncer_banned_ips", json.dumps(rule))

    def test_the_burst_threshold_is_still_twenty_in_ten_minutes(self):
        condition = self.rules["SecurityBanBurst"]["data"][1]["model"]["conditions"][0]
        self.assertEqual(condition["evaluator"]["params"], [20])

    def test_the_blind_rule_counts_the_agents_and_not_only_the_metric_family(self):
        # On 2026-12-03 one agent (`streaming`) died and its init container
        # retried registration for 40 hours. The AppSec pod kept publishing
        # `cs_parser_hits_ok_total`, so `absent(...)` over the whole family stayed
        # green while half the pipeline was blind. The DaemonSet's ready count is
        # the per-agent signal, and it is compared to the desired count so a third
        # node joins the check on its own.
        expression = self.rules["SecurityStackBlind"]["data"][0]["model"]["expr"]
        self.assertIn(
            'sum(kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"})'
            " != bool "
            'sum(kube_daemonset_status_desired_number_scheduled{namespace="security",daemonset="crowdsec-agent"})',
            expression,
        )
        # `<` would keep the ready count as the sample's value, so `0 < 2` — the
        # whole DaemonSet down — is a `0` the rule reads as healthy. `!= bool`
        # makes it a clean `1`.
        self.assertNotIn(
            'kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"} < ',
            expression,
        )
        # Nothing may publish a zero for the missing DaemonSet either: alert on
        # absence rather than read it as healthy.
        self.assertIn(
            'absent(kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"})',
            expression,
        )

    def test_the_blind_rule_reads_the_appsec_scrape(self):
        # The AppSec middleware is fail-open: if the component dies the sign-in
        # route keeps answering and nothing else notices. Its scrape is the
        # signal, and the term has to name the series only *it* publishes. The
        # LAPI and both agents also carry `cs_features{feature="waf"}`, valued
        # 0, so a bare `absent(cs_features{feature="waf"})` stays green while
        # the AppSec pod is gone (measured 2026-12-10: four series, one of them
        # `type="appsec"`).
        expression = self.rules["SecurityStackBlind"]["data"][0]["model"]["expr"]
        self.assertIn('absent(cs_features{feature="waf",type="appsec"})', expression)
        self.assertNotIn('absent(cs_features{feature="waf"})', expression)

    def test_the_heartbeat_rule_counts_live_machines_and_the_capi_pull(self):
        # Added 2026-12-11: a Running-but-silent agent keeps every readiness
        # signal green, and nothing watched a machine that stopped reporting.
        # The LAPI keeps entries for removed pods (two were 16 h stale), so the
        # rule joins the running pods instead of reading every machine age.
        rule = self.rules["SecurityHeartbeatStalled"]
        expression = rule["data"][0]["model"]["expr"]
        self.assertIn("time() - (", expression)
        self.assertIn("cs_machines_last_heartbeat_timestamp", expression)
        self.assertIn('created_by_name=~"crowdsec-agent|crowdsec-appsec-.*"', expression)
        self.assertIn("> 300", expression)
        # The CAPI pull runs every 7200 s exactly; 9000 s is a missed pull.
        self.assertIn('cs_capi_last_pull_timestamp{type="lapi"} > 9000', expression)
        # One rule, two causes: the CAPI series is relabelled so the message can
        # name it as the machine.
        self.assertIn('"machine", "CAPI pull"', expression)
        condition = rule["data"][1]["model"]["conditions"][0]
        self.assertEqual(condition["evaluator"]["params"], [0])
        self.assertEqual(rule["for"], "5m")
        self.assertEqual(rule["noDataState"], "OK")
        # A missing family is SecurityStackBlind's case, not this rule's.
        self.assertNotIn("absent(", expression)

    def test_the_capi_pull_term_ignores_a_restarted_lapi_zero(self):
        # `cs_capi_last_pull_timestamp` reads 0 until the new process pulls, even
        # when the LAPI's database holds a recent pull; on 2026-12-12 a 21:36
        # restart skipped the pull (its predecessor was 20:38, under the 1h30
        # skip) and scheduled the next for 23:33, and the rule fired at 21:42
        # because `time() - 0` is never small. A zero sample is therefore read
        # only once the pod is 2.5 h old; a set timestamp is read unguarded.
        expression = self.rules["SecurityHeartbeatStalled"]["data"][0]["model"]["expr"]
        self.assertIn('cs_capi_last_pull_timestamp{type="lapi"} > 0', expression)
        self.assertIn(
            'time() - kube_pod_start_time{pod=~"crowdsec-lapi.*"}', expression
        )
        # The grace is the same 2.5 h as the pull threshold.
        self.assertEqual(
            expression.count('> 9000'),
            2,
            "one threshold for a set pull, one for a fresh pod's zero",
        )

    def test_the_capi_guard_sums_its_two_halves_instead_of_oring_them(self):
        # The rule answers two different failures: a CAPI ban on a guarded
        # address, and the allowlist leaving its expected size. The halves are
        # **added**, not `or`-ed: both are `sum()`s, so both sides carry an empty
        # label set, and `A or B` returns A's sample whenever A exists — a
        # guarded count of 0 would suppress a size of 7 and the rule would stay
        # silent for the one case it exists for. `bool` keeps each half a clean
        # 0/1, and `!= bool 8` rather than `!= 8` keeps a missing list (0) a
        # false sample rather than the matched value.
        rule = self.rules["SecurityCapiLanBan"]
        expression = rule["data"][0]["model"]["expr"]
        self.assertEqual(
            expression,
            "((sum(homelab_crowdsec_capi_guarded_decisions) > bool 0)"
            " + (sum(homelab_crowdsec_allowlist_items) != bool 8)) > bool 0",
        )
        self.assertNotIn(") or (sum(homelab_crowdsec_allowlist_items", expression)
        self.assertEqual(rule["for"], "5m")
        self.assertEqual(rule["labels"]["severity"], "critical")

    def test_the_blind_rule_reads_the_capi_guard_family(self):
        # The guard is off when the machine Secret is missing, and the exporter
        # publishes no family in that case. A rule that only reads the gauges
        # would be quiet for exactly that state, so the blind rule names the
        # family: absent means a guard nobody armed, not a quiet night.
        expression = self.rules["SecurityStackBlind"]["data"][0]["model"]["expr"]
        self.assertIn("absent(homelab_crowdsec_allowlist_items)", expression)
