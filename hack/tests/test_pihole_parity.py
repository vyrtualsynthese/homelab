import json
import pathlib
import sys

import pytest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_pihole_parity as parity  # noqa: E402


def panel(block_ttl=2, listening="ALL", lists=("https://example.test/a.txt",)):
    return parity.snapshot(
        {
            "dns": {"blockTTL": block_ttl, "listeningMode": listening},
            "webserver": {"api": {"app_pwhash": "secret-value"}},
        },
        [{"address": address} for address in lists],
    )


def leaf(value, default=None, env_var=True, kind="string", modified=None):
    """One leaf of `/api/config?detailed=true`, as the panel answers it."""
    if default is None:
        default = value
    return {
        "value": value,
        "default": default,
        "modified": value != default if modified is None else modified,
        "type": kind,
        "flags": {"env_var": env_var},
    }


def detailed_panel(block_ttl=2, bogus_priv=True, upstreams=("86.54.11.100", "86.54.11.200")):
    """A snapshot whose config carries the typed leaves of `detailed=true`."""
    return {
        "config": {
            "dns": {
                "blockTTL": leaf(block_ttl, kind="unsigned integer"),
                "bogusPriv": leaf(bogus_priv, default=True, env_var=False, kind="boolean"),
                "upstreams": leaf(list(upstreams), kind="string array"),
                "revServers": leaf(
                    ["true,192.168.1.0/24,192.168.1.1,local"], kind="string array"
                ),
            },
            "misc": {"etc_dnsmasq_d": leaf(True, kind="boolean")},
            "webserver": {
                "api": {"max_sessions": leaf(64, kind="unsigned integer")},
                "tls": {"cert": leaf("/certs/pihole.pem")},
            },
        },
        "lists": [],
        "domains": [],
    }


def test_identical_panels_produce_no_diff():
    assert parity.diff_panels(panel(), panel()) == []


def test_diff_names_the_settings_that_differ():
    differences = parity.diff_panels(panel(block_ttl=86400), panel(block_ttl=2))

    assert len(differences) == 1
    assert "dns.blockTTL" in differences[0]
    assert "86400" in differences[0] and "2" in differences[0]


def test_diff_names_the_blocklists_that_differ():
    differences = parity.diff_panels(
        panel(lists=("https://example.test/a.txt", "https://example.test/b.txt")),
        panel(lists=("https://example.test/a.txt",)),
    )

    assert len(differences) == 1
    assert "lists" in differences[0]


def test_a_password_hash_is_not_printed_and_not_called_drift():
    """The two panels must hold different hashes — the app password is per host."""
    differences = parity.diff_panels(panel(), panel())

    assert differences == []
    source = panel()
    replica = panel()
    source["config"]["webserver"]["api"]["app_pwhash"] = "one"
    replica["config"]["webserver"]["api"]["app_pwhash"] = "two"
    printed = " ".join(parity.diff_panels(source, replica))
    assert "one" not in printed and "two" not in printed
    assert "contents not compared" in printed


def test_the_clean_line_counts_a_tree_that_holds_lists():
    """`flatten` yields (key, value) pairs and a value can be a list, which is
    what the adlist set is: counting them in a set raised on the first panel that
    agreed."""
    assert parity.count_settings(panel()) > 0


def test_a_domain_on_one_panel_only_is_named_by_its_own_name():
    """`/api/domains` holds the allow and deny entries the updater manages; a
    difference there is a finding, not a list dump."""
    source = panel()
    replica = panel()
    source["domains"] = [("deny", "regex", "(^|\\.)ads\\.test$", True)]

    differences = parity.diff_panels(source, replica)

    assert len(differences) == 1
    assert "(^|\\.)ads\\.test$" in differences[0]
    assert "rbp0" in differences[0]


def test_a_domain_whose_enabled_flag_flips_is_named():
    source = panel()
    replica = panel()
    source["domains"] = [("allow", "exact", "kept.test", True)]
    replica["domains"] = [("allow", "exact", "kept.test", False)]

    differences = parity.diff_panels(source, replica)

    assert len(differences) == 1
    assert "kept.test" in differences[0] and "enabled" in differences[0]


def test_a_panel_that_matches_the_rendered_file_is_clean():
    rendered = {
        "dns_blockTTL": "2",
        "dns_upstreams": "86.54.11.100;86.54.11.200",
        "dns_revServers": "true,192.168.1.0/24,192.168.1.1,local",
        "misc_etc_dnsmasq_d": "true",
        "webserver_api_max_sessions": "64",
        "webserver_tls_cert": "/certs/pihole.pem",
    }

    assert parity.diff_rendered(detailed_panel(), rendered) == []


def test_a_panel_value_that_differs_from_the_rendered_file_is_named():
    """The check must compare with git, not only with the other panel: a value
    both panels share but the file does not set is still drift."""
    rendered = {"dns_blockTTL": "2"}

    differences = parity.diff_rendered(detailed_panel(block_ttl=86400), rendered)

    assert len(differences) == 1
    assert "dns.blockTTL" in differences[0]
    assert "86400" in differences[0] and "2" in differences[0]


def test_a_setting_the_file_never_declares_is_named_even_when_both_panels_agree():
    """`dns.bogusPriv` is false on both panels against FTL's default true, and
    in no rendered file: the panel-to-panel check passes it, this one must not."""
    differences = parity.diff_rendered(detailed_panel(bogus_priv=False), {})

    assert len(differences) == 1
    assert "dns.bogusPriv" in differences[0]
    assert "no rendered line" in differences[0]


def test_a_rendered_key_with_no_config_key_sets_nothing_and_is_named():
    """`FTLCONF_MAXNETAGE` is a v5 name: v6 has no such key, so the line is dead."""
    differences = parity.diff_rendered(detailed_panel(), {"MAXNETAGE": "30"})

    assert len(differences) == 1
    assert "FTLCONF_MAXNETAGE" in differences[0]
    assert "no key" in differences[0]


def test_a_rendered_key_the_container_has_not_picked_up_is_named():
    """`flags.env_var` is the state "an environment variable provides this now",
    not the capability "the environment cannot set it". The environment is baked
    into the container when compose creates it, and `hosts-pi.sh setup` rewrites
    `pihole.settings` and force-recreates pihole in the same run — so a plain
    restart or a reboot keeps the old environment, and the remedy the message
    must name is `setup`, not a container start."""
    differences = parity.diff_rendered(detailed_panel(), {"dns_bogusPriv": "true"})

    assert len(differences) == 1
    assert "dns.bogusPriv" in differences[0]
    assert "next `setup`" in differences[0]
    assert "next container start" not in differences[0]


def test_a_rendered_secret_key_is_never_printed():
    """The settings file does not carry a secret today, but the check must not
    print one if a later line names a key whose value it would compare."""
    snapshot = detailed_panel()
    snapshot["config"]["webserver"]["api"]["password"] = leaf("panel-secret")

    differences = parity.diff_rendered(
        snapshot, {"webserver_api_password": "rendered-secret"}
    )

    printed = " ".join(differences)
    assert "rendered-secret" not in printed and "panel-secret" not in printed


def test_a_secret_leaf_is_never_printed():
    snapshot = detailed_panel()
    snapshot["config"]["webserver"]["api"] = {
        "app_pwhash": leaf("********", default="", env_var=False, modified=True)
    }

    differences = parity.diff_rendered(snapshot, {})

    printed = " ".join(differences)
    assert "pwhash" not in printed and "****" not in printed


def test_the_rendered_settings_are_read_as_environment_keys():
    path = HACK.parent / "ansible/playbooks/templates/runners/pihole.settings"

    rendered = parity.read_rendered_settings(path)

    assert rendered["dns_blockTTL"] == "2"
    # Card #872 moved the upstream to the Pi's own Unbound recursor.
    assert rendered["dns_upstreams"] == "127.0.0.1#5335"
    assert "FTLCONF_" not in "".join(rendered)
    assert "TZ" not in rendered


class Answer:
    """A urlopen answer holding only what `_call` reads from it."""

    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def fake_panel(monkeypatch, answers):
    """urlopen as the panel would answer it, recording each request and context.

    An item of `answers` that is an exception is raised by the call it belongs
    to, which is how a failing read is driven.
    """
    calls = []

    def fake_urlopen(request, timeout=None, context=None):
        calls.append((request, context))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Answer(answer)

    monkeypatch.setattr(parity.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_the_api_key_is_posted_over_https_only(monkeypatch):
    """The panel answers HTTPS on the same address, so the scheme is a choice,
    and over http an on-path LAN device reads a live app password."""
    calls = fake_panel(
        monkeypatch,
        [
            {"session": {"sid": "s1"}},
            {"config": {"dns": {"blockTTL": 2}}},
            {"lists": []},
            {"domains": []},
            {},
        ],
    )

    parity.read_panel("rbp0", "dummy-key")

    assert [request.full_url for request, _ in calls] == [
        "https://192.168.1.22/api/auth",
        "https://192.168.1.22/api/config?detailed=true",
        "https://192.168.1.22/api/lists",
        "https://192.168.1.22/api/domains",
        "https://192.168.1.22/api/auth",
    ]
    assert b"dummy-key" in calls[0][0].data
    assert all(context is not None for _, context in calls)


def test_the_connection_trusts_only_the_panels_pinned_certificate():
    """The leaf carries pihole-rbp0.kub.local, not the address this check dials,
    so a name check can never pass: the committed leaf is the whole trust store
    instead, and a server without its key cannot complete the handshake."""
    context = parity._context("rbp0")

    assert context.cert_store_stats()["x509"] == 1
    assert context.check_hostname is False
    assert parity.CERTIFICATES["rbp0"].read_text() != parity.CERTIFICATES["rbp1"].read_text()


def test_a_pin_that_cannot_be_read_stops_the_check(monkeypatch, tmp_path):
    """No pin means no verified connection: the read fails, it does not fall back
    to plain http or to an unverified context."""
    monkeypatch.setitem(parity.CERTIFICATES, "rbp0", tmp_path / "missing.pem")

    with pytest.raises(RuntimeError, match="pinned certificate"):
        parity.read_panel("rbp0", "dummy-key")


def test_the_session_is_closed_at_the_address_an_app_password_may_delete(monkeypatch):
    """`DELETE /api/auth` with the sid answers 204; the address-keyed logout
    (`/api/auth/session/{sid}`) answers 403 to an app password, so every run of
    the old call leaked a seat for the 30 minutes a session lasts, and the panel
    answered 429 once sixteen were gone."""
    calls = fake_panel(
        monkeypatch,
        [
            {"session": {"sid": "s1"}},
            {"config": {}},
            {"lists": []},
            {"domains": []},
            {},
        ],
    )

    parity.read_panel("rbp0", "dummy-key")

    close, _ = calls[-1]
    assert close.get_method() == "DELETE"
    assert close.full_url == "https://192.168.1.22/api/auth"
    assert close.get_header("X-ftl-sid") == "s1"
    assert not any("/api/auth/session/" in request.full_url for request, _ in calls)


def test_the_session_is_closed_when_the_read_fails(monkeypatch):
    """A run that dies mid-read is the one that used to leak: the close lives in
    a `finally`, so the seat goes back even though `main` reports the failure."""
    calls = fake_panel(
        monkeypatch,
        [
            {"session": {"sid": "s1"}},
            parity.urllib.error.URLError("the panel stopped answering"),
            {},
        ],
    )

    with pytest.raises(parity.urllib.error.URLError, match="stopped answering"):
        parity.read_panel("rbp0", "dummy-key")

    close, _ = calls[-1]
    assert close.get_method() == "DELETE"
    assert close.full_url == "https://192.168.1.22/api/auth"


def test_a_close_that_fails_is_named_instead_of_swallowed(monkeypatch, capsys):
    """A logout the panel refuses costs a seat for half an hour. The read that
    already succeeded still returns its snapshot, and the failure is printed so
    a run that leaks does not look clean."""
    fake_panel(
        monkeypatch,
        [
            {"session": {"sid": "s1"}},
            {"config": {}},
            {"lists": []},
            {"domains": []},
            parity.urllib.error.URLError("the panel went away"),
            {},
        ],
    )

    snapshot = parity.read_panel("rbp0", "dummy-key")

    assert snapshot["config"] == {}
    warning = capsys.readouterr().err
    assert "could not close its API session" in warning
    assert "s1" not in warning and "dummy-key" not in warning
