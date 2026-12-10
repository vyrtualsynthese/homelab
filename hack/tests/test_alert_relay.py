import http.client
import importlib.util
import json
import pathlib
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer

RELAY = pathlib.Path(__file__).resolve().parents[1] / ".." / "cluster" / "helm" / "monitoring" / "alert-relay" / "files" / "relay.py"
spec = importlib.util.spec_from_file_location("relay", RELAY.resolve())
relay = importlib.util.module_from_spec(spec)
sys.modules["relay"] = relay
spec.loader.exec_module(relay)


def payload(status="firing", severity="critical", alerts=None, group="g1"):
    return {
        "status": status,
        "groupKey": group,
        "title": "[FIRING:1] DiskFull",
        "alerts": alerts or [{
            "status": status,
            "fingerprint": "abc123",
            "startsAt": "2026-11-16T20:00:00Z",
            "generatorURL": "https://grafana.kub.local/alerting/rule/1",
            "labels": {"alertname": "DiskFull", "severity": severity, "instance": "nas"},
            "annotations": {"summary": "disk 92% full", "runbook_url": "https://x"},
        }],
    }


class DefaultsTests(unittest.TestCase):
    def test_the_default_board_url_carries_vikunja_s_port(self):
        """Without 3456 the call hangs on port 80 — that was a live outage."""
        self.assertEqual(relay.DEFAULT_BASE, "http://vikunja.vikunja.svc.cluster.local:3456")


class DeliveryLineTests(unittest.TestCase):
    def test_the_line_names_the_rule_and_the_outcome(self):
        self.assertEqual(relay.delivery_line(payload(), "opened #42"),
                         "firing: DiskFull on nas: opened #42")


class KeyTests(unittest.TestCase):
    def test_the_group_key_is_the_incident(self):
        self.assertEqual(relay.incident_key(payload(group="grafana/disk/nas")), "grafana/disk/nas")

    def test_a_payload_without_group_falls_back_to_the_fingerprint(self):
        p = payload()
        p.pop("groupKey")
        self.assertEqual(relay.incident_key(p), "abc123")


class RenderTests(unittest.TestCase):
    def test_title_names_the_rule_and_where(self):
        self.assertEqual(relay.render_title(payload()), "DiskFull on nas")

    def test_the_title_prefers_the_host_over_the_scrape_target(self):
        """A real alert carries instance=10.42.1.198:9902 and host=nas; the pod IP is noise."""
        p = payload()
        p["alerts"][0]["labels"].update({"host": "nas", "instance": "10.42.1.198:9902"})
        self.assertEqual(relay.render_title(p), "DiskFull on nas")

    def test_a_batch_alert_is_titled_after_its_job(self):
        """JobFailed's instance is kube-state-metrics, so the Job's name is the only useful one."""
        p = payload(severity="warning", alerts=[{
            "status": "firing",
            "fingerprint": "def456",
            "startsAt": "2026-11-27T02:36:30Z",
            "labels": {"alertname": "JobFailed", "severity": "warning", "namespace": "databases",
                       "job_name": "postgres-dump-29929110", "instance": "10.42.1.226:8080",
                       "job": "kubernetes-service-endpoints"},
            "annotations": {"summary": "Job databases/postgres-dump-29929110 failed"},
        }])
        self.assertEqual(relay.render_title(p), "JobFailed on databases/postgres-dump-29929110")

    def test_a_batch_alert_without_a_namespace_still_names_the_job(self):
        p = payload(alerts=[{
            "status": "firing",
            "labels": {"alertname": "JobFailed", "job_name": "backup-prune-29922420",
                       "instance": "10.42.1.226:8080"},
            "annotations": {},
        }])
        self.assertEqual(relay.render_title(p), "JobFailed on backup-prune-29922420")

    def test_body_opens_with_the_protocol_block(self):
        body = relay.render_body(payload(), "g1")
        self.assertTrue(body.startswith("repo: vyrtualsynthese/homelab\n"))
        self.assertIn("Alert key: g1", body)


def one_alert(address, status, starts_at, summary):
    return {
        "status": status,
        "fingerprint": address,
        "startsAt": starts_at,
        "generatorURL": "https://grafana.kub.local/alerting/rule/1",
        "labels": {"alertname": "SecurityAttackSustained", "severity": "critical",
                   "instance": address},
        "annotations": {"summary": summary},
    }


def repeat_group(alerts):
    return {"status": "firing", "groupKey": "g-repeat", "title": "[FIRING:2] Security",
            "alerts": alerts}


class RepeatGroupTests(unittest.TestCase):
    """A repeat groups alerts that started at different times, and the first one is
    often the shortest — card #768 was named after an address refused twice."""

    def group(self):
        return repeat_group([
            one_alert("45.138.12.215", "resolved", "2026-11-25T16:32:30Z",
                      "45.138.12.215 was refused 2 times in 10 minutes"),
            one_alert("43.130.174.156", "firing", "2026-11-25T17:20:30Z",
                      "43.130.174.156 was refused 126 times in 10 minutes"),
            one_alert("72.146.28.43", "firing", "2026-11-25T17:21:30Z",
                      "72.146.28.43 was refused 122 times in 10 minutes"),
        ])

    def test_the_title_names_the_latest_firing_alert(self):
        self.assertEqual(relay.render_title(self.group()),
                         "SecurityAttackSustained on 72.146.28.43")

    def test_the_body_shows_the_alert_the_title_names(self):
        body = relay.render_body(self.group(), "g1")
        self.assertIn("Started: 2026-11-25T17:21:30Z", body)
        self.assertIn("72.146.28.43 was refused 122 times", body)
        self.assertNotIn("45.138.12.215 was refused", body)

    def test_the_body_says_more_alerts_carry_the_incident(self):
        body = relay.render_body(self.group(), "g1")
        self.assertIn("3 alerts", body)
        self.assertNotIn("the first is shown", body)

    def test_a_group_with_no_firing_alert_falls_back_to_the_first(self):
        p = repeat_group([
            one_alert("45.138.12.215", "resolved", "2026-11-25T16:32:30Z", "first"),
            one_alert("72.146.28.43", "resolved", "2026-11-25T17:21:30Z", "second"),
        ])
        self.assertEqual(relay.render_title(p),
                         "SecurityAttackSustained on 45.138.12.215")

    def test_a_firing_alert_without_starts_at_does_not_beat_one_with_it(self):
        p = repeat_group([
            {"status": "firing", "labels": {"alertname": "SecurityAttackSustained"},
             "annotations": {"summary": "undated"}},
            one_alert("72.146.28.43", "firing", "2026-11-25T17:21:30Z", "dated"),
        ])
        self.assertEqual(relay.render_title(p),
                         "SecurityAttackSustained on 72.146.28.43")

    def test_body_carries_the_slug_and_the_raw_group(self):
        p = payload(group='{}/{alertname="DiskFull"}:{alertname="DiskFull", instance="nas"}')
        body = relay.render_body(p, relay.key_slug(p))
        self.assertIn(f"Alert key: {relay.key_slug(p)}", body)
        self.assertIn("Group: " + relay.incident_key(p), body)

    def test_body_links_grafana_as_markdown(self):
        body = relay.render_body(payload(), "g1")
        self.assertIn("[open the alert](https://grafana.kub.local/alerting/rule/1)", body)

    def test_body_carries_a_next_step(self):
        self.assertIn("## Next step", relay.render_body(payload(), "g1"))


class QueryTests(unittest.TestCase):
    def test_the_filter_searches_a_hex_slug_not_the_raw_key(self):
        """The board stores a description as HTML: a raw group key's quotes come back
        as &#34; and the search never matches, which opened a card per retry."""
        p = payload(group='{}/{alertname="DiskFull"}:{alertname="DiskFull", instance="nas"}')
        self.assertRegex(relay.find_query(relay.key_slug(p)),
                         r"^description like '[0-9a-f]{16}'$")

    def test_the_slug_is_stable_for_the_same_group(self):
        self.assertEqual(relay.key_slug(payload(group="g1")), relay.key_slug(payload(group="g1")))

    def test_a_quote_in_the_key_cannot_break_the_filter(self):
        self.assertEqual(relay.find_query("a'b"), "description like 'ab'")


class BucketTests(unittest.TestCase):
    def test_the_title_comes_from_the_configured_view(self):
        card = {"id": 7, "buckets": [{"title": "Doing", "project_view_id": 59},
                                     {"title": "List", "project_view_id": 56}]}
        self.assertEqual(relay.bucket_title(card, 59), "Doing")

    def test_a_card_without_a_bucket_fails_loudly(self):
        """Silently opening would duplicate a card that is already in someone's hands."""
        with self.assertRaises(ValueError):
            relay.bucket_title({"id": 7, "buckets": []}, 59)


class BoardCallTests(unittest.TestCase):
    class Stub(relay.Board):
        def __init__(self):
            super().__init__("http://board", "token", 9, 59, 115)
            self.paths, self.calls = [], []

        def call(self, method, path, body=None):
            self.paths.append(path)
            self.calls.append((method, path, body))
            if method == "GET":
                return {"items": [{"id": 9, "done": False,
                                   "buckets": [{"title": "Backlog", "project_view_id": 59}]},
                                  {"id": 7, "done": True,
                                   "buckets": [{"title": "Done", "project_view_id": 59}]}]}
            return {"id": 42}

    def test_the_lookup_asks_for_the_newest_card_with_its_bucket(self):
        board = self.Stub()
        self.assertEqual(board.find_card("abc")["id"], 9)
        self.assertIn("/api/v2/projects/9/tasks", board.paths[0])
        self.assertIn("expand=buckets", board.paths[0])
        self.assertIn("sort_by=id", board.paths[0])
        self.assertIn("order_by=desc", board.paths[0])
        self.assertIn("description%20like", board.paths[0])

    def test_a_new_card_is_created_in_backlog_with_markdown(self):
        board = self.Stub()
        board.open_card("DiskFull on nas", "body")
        method, path, body = board.calls[-1]
        self.assertEqual(method, "POST")
        self.assertIn("/api/v2/projects/9/tasks?format=markdown", path)
        self.assertEqual(body["bucket_id"], 115)


class BoardLabelTests(unittest.TestCase):
    class Stub(relay.Board):
        def __init__(self, titles):
            super().__init__("http://board", "token", 9, 59, 115)
            self.titles, self.written = titles, []

        def call(self, method, path, body=None):
            if path == "/api/v1/labels":
                return [{"id": n, "title": t} for n, t in enumerate(self.titles)]
            self.written.append((method, path, body))
            return None

    def test_a_label_the_board_lacks_is_skipped_not_raised(self):
        """A missing label is decoration; losing the card over it is not acceptable."""
        self.assertFalse(self.Stub(["task"]).label(1, "alert"))

    def test_a_label_the_board_has_is_attached(self):
        board = self.Stub(["task", "alert"])
        self.assertTrue(board.label(1, "alert"))
        self.assertEqual(board.written, [("PUT", "/api/v1/tasks/1/labels", {"label_id": 1})])


class ParseTests(unittest.TestCase):
    def test_non_json_is_refused_with_a_reason(self):
        with self.assertRaises(ValueError) as caught:
            relay.parse_payload(b"not json")
        self.assertIn("not JSON", str(caught.exception))

    def test_a_body_without_alerts_is_refused(self):
        with self.assertRaises(ValueError):
            relay.parse_payload(b'{"status": "firing"}')


class CardLookupTests(unittest.TestCase):
    def test_the_lookup_uses_the_slug_not_the_raw_group(self):
        """A card is found through the description; the raw key never matches there."""
        p = payload(group='{}/{alertname="DiskFull"}:{alertname="DiskFull", instance="nas"}')
        board = FakeBoard()
        relay.handle(p, board)
        self.assertEqual(board.looked_up, [relay.key_slug(p)])
        self.assertIn(f"Alert key: {relay.key_slug(p)}", board.calls[0][2])


def card(id=7, done=False, bucket="Backlog"):
    return {"id": id, "done": done,
            "buckets": [{"title": bucket, "project_view_id": 59}]}


class FakeBoard:
    view = 59

    def __init__(self, card=None):
        self.card, self.calls, self.looked_up = card, [], []

    def find_card(self, key):
        self.looked_up.append(key)
        return self.card

    def open_card(self, title, description):
        self.calls.append(("open", title, description))
        return {"id": 42}

    def label(self, task, name):
        self.calls.append(("label", task, name))


class HandleTests(unittest.TestCase):
    def write_modes(self, board):
        return [c[0] for c in board.calls]

    def test_a_new_alert_opens_one_card(self):
        board = FakeBoard()
        self.assertEqual(relay.handle(payload(), board), "opened #42")
        self.assertEqual(self.write_modes(board), ["open", "label", "label"])

    def test_a_new_card_carries_its_labels(self):
        board = FakeBoard()
        relay.handle(payload(), board)
        self.assertEqual([c[2] for c in board.calls if c[0] == "label"], ["task", "alert"])

    def test_a_card_in_backlog_is_left_alone(self):
        board = FakeBoard(card(bucket="Backlog"))
        self.assertEqual(relay.handle(payload(), board), "ignored, #7 in Backlog")
        self.assertEqual(board.calls, [])

    def test_a_card_in_doing_is_left_alone(self):
        board = FakeBoard(card(bucket="Doing"))
        self.assertEqual(relay.handle(payload(), board), "ignored, #7 in Doing")
        self.assertEqual(board.calls, [])

    def test_a_card_in_validation_opens_a_new_card(self):
        board = FakeBoard(card(bucket="Validation"))
        self.assertEqual(relay.handle(payload(), board), "opened #42")
        self.assertEqual(self.write_modes(board), ["open", "label", "label"])

    def test_a_done_card_opens_a_new_card(self):
        board = FakeBoard(card(done=True, bucket="Done"))
        self.assertEqual(relay.handle(payload(), board), "opened #42")

    def test_an_unknown_column_opens_a_new_card(self):
        board = FakeBoard(card(bucket="Idea"))
        self.assertEqual(relay.handle(payload(), board), "opened #42")

    def test_a_resolve_with_a_card_writes_nothing(self):
        for bucket in ("Backlog", "Doing", "Validation"):
            board = FakeBoard(card(bucket=bucket))
            self.assertEqual(relay.handle(payload(status="resolved"), board),
                             f"resolved, ignored, #7 in {bucket}")
            self.assertEqual(board.calls, [])

    def test_a_resolve_without_a_card_writes_nothing(self):
        board = FakeBoard()
        self.assertEqual(relay.handle(payload(status="resolved"), board), "resolved, no card")
        self.assertEqual(board.calls, [])

    def test_a_capitalised_resolve_is_a_resolve(self):
        board = FakeBoard(card(bucket="Doing"))
        self.assertEqual(relay.handle(payload(status="Resolved"), board),
                         "resolved, ignored, #7 in Doing")
        self.assertEqual(board.calls, [])

    def test_a_mixed_group_keeps_the_warning(self):
        p = payload()
        p["alerts"].append({
            "status": "firing", "fingerprint": "w1",
            "labels": {"alertname": "DiskFull", "severity": "warning", "instance": "nuc0"},
            "annotations": {},
        })
        board = FakeBoard()
        relay.handle(p, board)
        self.assertIn("carries 2 alerts", board.calls[0][2])


class CredentialTests(unittest.TestCase):
    """The endpoint answers 202 only to the bearer token both sides hold."""

    def test_the_configured_bearer_is_accepted(self):
        self.assertTrue(relay.authorized("Bearer s3cret", "s3cret"))

    def test_the_scheme_is_case_insensitive(self):
        self.assertTrue(relay.authorized("bearer s3cret", "s3cret"))

    def test_no_header_is_refused(self):
        self.assertFalse(relay.authorized(None, "s3cret"))

    def test_another_scheme_is_refused(self):
        self.assertFalse(relay.authorized("Basic s3cret", "s3cret"))

    def test_a_wrong_token_is_refused(self):
        self.assertFalse(relay.authorized("Bearer other", "s3cret"))

    def test_an_empty_presented_value_is_refused(self):
        self.assertFalse(relay.authorized("Bearer ", "s3cret"))

    def test_a_non_ascii_value_cannot_raise(self):
        """compare_digest raises on a non-ASCII str, and the header is untrusted."""
        self.assertFalse(relay.authorized("Bearer café", "s3cret"))

    def test_an_unset_token_refuses_everything(self):
        """Fail closed: a relay started without its credential accepts nothing."""
        self.assertFalse(relay.authorized("Bearer ", ""))
        self.assertFalse(relay.authorized("Bearer anything", ""))


class StubBoard:
    """Enough of Board to count cards, and to fail on a board call that must not happen."""

    def __init__(self):
        self.opened = []

    def find_card(self, key):
        return None

    def open_card(self, title, description):
        self.opened.append(title)
        return {"id": 42}

    def label(self, task, name):
        return True


class EndpointTests(unittest.TestCase):
    """The handler, not only the comparison: a refusal never reaches the board."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), relay.Handler)
        relay.Handler.board = StubBoard()
        relay.Handler.token = "s3cret"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        relay.Handler.board.opened.clear()

    def deliver(self, credential=None, body=None):
        headers = {"Content-Type": "application/json"}
        if credential is not None:
            headers["Authorization"] = credential
        payload_bytes = body if isinstance(body, bytes) else json.dumps(body or payload()).encode()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("POST", "/alert", body=payload_bytes, headers=headers)
            answer = connection.getresponse()
            answer.read()
            return answer.status
        finally:
            connection.close()

    def test_no_credential_writes_no_card(self):
        self.assertEqual(self.deliver(), 401)
        self.assertEqual(relay.Handler.board.opened, [])

    def test_a_bogus_credential_writes_no_card(self):
        self.assertEqual(self.deliver(credential="Bearer nope"), 401)
        self.assertEqual(relay.Handler.board.opened, [])

    def test_another_scheme_writes_no_card(self):
        """A Basic credential is not a Bearer one, whatever it encodes."""
        self.assertEqual(self.deliver(credential="Basic dXNlcjpwYXNz"), 401)
        self.assertEqual(relay.Handler.board.opened, [])

    def test_a_non_json_body_from_an_unauthenticated_caller_is_still_401(self):
        """The credential is checked first, so the parser never sees the body."""
        self.assertEqual(self.deliver(body=b"not json"), 401)
        self.assertEqual(relay.Handler.board.opened, [])

    def test_the_configured_credential_opens_one_card(self):
        self.assertEqual(self.deliver(credential="Bearer s3cret"), 202)
        self.assertEqual(len(relay.Handler.board.opened), 1)

    def test_the_probe_needs_no_credential(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", "/healthz")
            answer = connection.getresponse()
            answer.read()
            self.assertEqual(answer.status, 200)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
