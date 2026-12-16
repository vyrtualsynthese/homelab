"""Tests for cluster/helm/llm/litellm/files/pace.py — the in-cluster pacing job."""

import errno
import importlib.util
import io
import pathlib
import sys
from datetime import date, datetime, timezone

import pytest

PACE = pathlib.Path(__file__).resolve().parents[2] / "cluster/helm/llm/litellm/files/pace.py"
_spec = importlib.util.spec_from_file_location("pace", PACE)
pace = importlib.util.module_from_spec(_spec)
sys.modules["pace"] = pace
_spec.loader.exec_module(pace)

from pace import (
    UnknownSpend,
    balance_bucket,
    decide,
    desired_models,
    ensure_key,
    group_spend,
    reader_blocks,
    reader_deployments,
    month_length,
    pacing_line,
    paris_today,
    run_once,
    transitions,
    wallet_of,
    wallet_spend,
)


# ---- the line ------------------------------------------------------------


def test_line_day_one_of_31():
    assert pacing_line(1, 31) == pytest.approx(98 * 1 / 31)


def test_line_last_day_of_31():
    assert pacing_line(31, 31) == pytest.approx(98.0)


def test_line_last_day_of_28():
    assert pacing_line(28, 28) == pytest.approx(98.0)


def test_line_leap_february_midmonth():
    assert pacing_line(15, 29) == pytest.approx(98 * 15 / 29)


def test_paris_month_boundary_at_new_year():
    # 2026-12-31T23:30Z is already 2027-01-01 in Paris
    today = paris_today(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc))
    assert today == date(2027, 1, 1)
    assert month_length(today) == 31


def test_paris_last_day_february_2028():
    today = paris_today(datetime(2028, 2, 28, 12, 0, tzinfo=timezone.utc))
    assert today.day == 28
    assert month_length(today) == 29


# ---- the wallets ---------------------------------------------------------


def test_wallet_of_known_models():
    assert wallet_of("openai/deepseek-v4.1-flash") == "go"
    assert wallet_of("openai/xiaomi/mimo-v2.6-pro") == "goat"
    assert wallet_of("openai/deepseek-flash") == "metered"
    assert wallet_of("deepseek/deepseek-flash") == "metered"
    assert wallet_of("deepseek/deepseek-v4-pro") == "metered"
    assert wallet_of("openai/deepseek-v4.1-flash-free") is None
    assert wallet_of("openai/claude-opus-5-5") is None


def test_wallet_spend_sums_by_wallet():
    days = [
        {
            "startTime": "2026-12-03",
            "models": {
                "openai/deepseek-v4.1-flash": 1.5,
                "openai/mimo-v2.6-pro": 2.0,
                "openai/xiaomi/mimo-v2.6-flash": 4.0,
                "openai/deepseek-flash": 0.25,
                "openai/deepseek-v4.1-flash-free": 0.0,
            },
        },
        {"startTime": "2026-12-04", "models": {"openai/deepseek-v4.1-flash": 0.5}},
    ]
    assert wallet_spend(days) == pytest.approx({"go": 4.0, "goat": 4.0, "metered": 0.25})


def test_wallets_with_no_rows_are_zero():
    assert wallet_spend([]) == {"go": 0.0, "goat": 0.0, "metered": 0.0}


def test_unknown_model_with_spend_stops_the_run():
    days = [{"startTime": "2026-12-04", "models": {"openai/new-hop": 3.0}}]
    with pytest.raises(UnknownSpend) as err:
        wallet_spend(days)
    assert "openai/new-hop" in str(err.value)


def test_unknown_model_with_zero_spend_is_ignored():
    days = [{"startTime": "2026-12-04", "models": {"openai/new-hop": 0.0}}]
    assert wallet_spend(days) == {"go": 0.0, "goat": 0.0, "metered": 0.0}


def test_lane_group_row_is_reported_not_fatal():
    """A broken stream is logged under the lane group, not the hop (card #1538).

    The row of 2026-12-11 carried `model: build` and Go Flash's price with no
    `api_base`, so no wallet can claim it. Raising stopped the pacing job for
    every run until the row aged out of the month.
    """
    days = [{"startTime": "2026-12-11", "models": {"build": 0.0923787}}]
    assert wallet_spend(days) == {"go": 0.0, "goat": 0.0, "metered": 0.0}
    assert group_spend(days) == {"build": pytest.approx(0.0923787)}


def test_a_lane_group_row_is_not_mistaken_for_a_deployment():
    days = [{"startTime": "2026-12-11", "models": {"review": 1.5}}]
    assert wallet_spend(days)["go"] == 0.0
    assert group_spend(days) == {"review": 1.5}


def test_console_opus_spend_is_not_paced():
    # The critic lane is deliberately outside the pools: it is not a wallet.
    days = [{"startTime": "2026-12-04", "models": {"openai/claude-opus-5-5": 0.88}}]
    assert wallet_spend(days) == {"go": 0.0, "goat": 0.0, "metered": 0.0}


def test_reader_deployments_split_by_wallet():
    entries = [
        {
            "model_name": "review",
            "litellm_params": {"api_base": "https://api.commandcode.ai/provider/v1"},
            "model_info": {"id": "a", "db_model": True, "blocked": False},
        },
        {
            "model_name": "audit",
            "litellm_params": {"api_base": "https://opencode.ai/inference/go/openai/v1"},
            "model_info": {"id": "b", "db_model": True, "blocked": True},
        },
        {
            "model_name": "build",
            "litellm_params": {"api_base": "https://opencode.ai/inference/go/openai/v1"},
            "model_info": {"id": "c", "db_model": False},
        },
    ]
    assert reader_deployments(entries) == {"go": [("b", True)], "goat": [("a", False)]}


def test_reader_blocks_changes_only_what_moved():
    deployments = {"go": [("a", False), ("b", True)], "goat": [("c", False)]}
    closed = {"go": True, "goat": False, "metered": False}
    assert reader_blocks(deployments, closed) == [("a", True)]


def test_a_config_deployment_is_never_blocked():
    entries = [
        {
            "model_name": "review",
            "litellm_params": {"api_base": "https://api.commandcode.ai/provider/v1"},
            "model_info": {"id": "x", "db_model": False, "blocked": False},
        }
    ]
    assert reader_deployments(entries) == {"go": [], "goat": []}


# ---- the decision --------------------------------------------------------


def test_decide_closes_at_or_above_the_line():
    assert decide({"go": 4.0, "goat": 3.0, "metered": 0.0}, 4.0)["go"] is True
    assert decide({"go": 3.99, "goat": 3.0, "metered": 0.0}, 4.0)["go"] is False


def test_decide_never_closes_the_metered_valve():
    assert decide({"go": 0.0, "goat": 0.0, "metered": 999.0}, 4.0)["metered"] is False


def test_all_lane_names_survive_any_closed_wallet():
    from pace import WALLET_HOPS

    names = [
        "build", "title", "review", "ds-flash", "ds-pro", "go-flash",
        "go-mimo-flash", "go-mimo-pro", "cc-flash", "cc-mimo-flash",
        "cc-mimo-pro", "free-go",
    ]
    both_closed = desired_models(names, {"go": True, "goat": True})
    assert "build" in both_closed and "title" in both_closed and "review" in both_closed
    assert "ds-flash" in both_closed and "ds-pro" in both_closed and "free-go" in both_closed
    for hop in WALLET_HOPS["go"] + WALLET_HOPS["goat"]:
        assert hop not in both_closed


def test_open_wallet_names_are_restored():
    names = ["build", "go-flash", "cc-flash"]
    assert desired_models(names, {"go": True, "goat": False}) == ["build", "cc-flash"]
    assert desired_models(names, {"go": False, "goat": True}) == ["build", "go-flash"]


def test_desired_models_is_sorted_and_unique():
    assert desired_models(["b", "a", "b"], {"go": False, "goat": False}) == ["a", "b"]


# ---- the messages --------------------------------------------------------


def test_transition_message_on_close():
    out = transitions(
        {"go": False, "goat": False},
        {"go": True, "goat": False},
        {"go": 4.02, "goat": 1.0},
        4.0,
    )
    assert out == ["Go at its line (4.0 spent, line 4.0 of 100) — traffic moved to GOAT"]


def test_transition_message_on_reopen():
    out = transitions(
        {"go": True, "goat": False},
        {"go": False, "goat": False},
        {"go": 3.0, "goat": 1.0},
        4.0,
    )
    assert out == ["Go under its line again (3.0 spent, line 4.0 of 100) — back on Go"]


def test_no_message_without_a_transition():
    assert transitions({"go": True}, {"go": True}, {"go": 9.0}, 4.0) == []


def test_balance_buckets():
    assert balance_bucket(5.0, "ok") == ("ok", None)
    assert balance_bucket(0.8, "ok")[0] == "low"
    assert balance_bucket(0.8, "low") == ("low", None)
    assert balance_bucket(0.01, "low")[0] == "empty"


def test_webhook_failure_does_not_raise():
    from pace import notify

    notify("hello", webhook=None)  # no webhook configured
    notify("hello", webhook="http://127.0.0.1:9/never")  # connection refused


# ---- one pass ------------------------------------------------------------


class FakeGateway:
    def __init__(self, fail_at=None):
        self.fail_at = fail_at
        self.updates = []
        self.blocks = []

    def model_names(self):
        if self.fail_at == "model_names":
            raise RuntimeError("gateway down")
        return ["build", "title", "go-flash", "cc-flash", "ds-flash"]

    def spend_days(self, start, end):
        return [{"startTime": "2026-12-04", "models": {"openai/deepseek-v4.1-flash": 9.0}}]

    def key_models(self, key):
        return ["build", "title", "go-flash", "cc-flash", "ds-flash"]

    def set_key_models(self, key, models):
        self.updates.append((key, models))

    def model_entries(self):
        return [
            {
                "model_name": lane,
                "litellm_params": {"api_base": base},
                "model_info": {"id": model_id, "db_model": True, "blocked": False},
            }
            for lane, model_id, base in (
                ("review", "review-goat", "https://api.commandcode.ai/provider/v1"),
                ("review", "review-go", "https://opencode.ai/inference/go/openai/v1"),
                ("build", "build-config", "https://opencode.ai/inference/go/openai/v1"),
            )
        ]

    def set_blocked(self, model_id, blocked):
        self.blocks.append((model_id, blocked))


def test_failure_leaves_the_key_alone():
    g = FakeGateway(fail_at="model_names")
    with pytest.raises(RuntimeError):
        run_once(g, "sk-x", 4.0, date(2026, 12, 4), {})
    assert g.updates == []


def test_run_once_closes_go_and_reports_once():
    g = FakeGateway()
    state, messages = run_once(g, "sk-x", 4.0, date(2026, 12, 4), {})
    assert g.updates == [("sk-x", ["build", "cc-flash", "ds-flash", "title"])]
    assert g.blocks == [("review-go", True)]
    assert state["closed"] == {"go": True, "goat": False, "metered": False}
    assert messages == ["Go at its line (9.0 spent, line 4.0 of 100) — traffic moved to GOAT"]


class ProvisioningGateway:
    def __init__(self, exists=False):
        self.exists = exists
        self.created = []

    def model_names(self):
        return ["build", "go-flash"]

    def key_exists(self, key):
        return self.exists

    def create_key(self, key, models):
        self.created.append((key, models))
        self.exists = True


def test_missing_key_is_recreated_from_env_value():
    g = ProvisioningGateway(exists=False)
    assert ensure_key(g, "sk-x") is True
    assert g.created == [("sk-x", ["build", "go-flash"])]


def test_existing_key_is_left_alone():
    g = ProvisioningGateway(exists=True)
    assert ensure_key(g, "sk-x") is False
    assert g.created == []


def test_dry_run_reports_a_missing_key_without_creating_it():
    g = ProvisioningGateway(exists=False)
    assert ensure_key(g, "sk-x", apply=False) is True
    assert g.created == []


def test_run_once_accepts_an_empty_current_for_a_missing_key():
    g = FakeGateway()
    state, _ = run_once(g, "sk-x", 4.0, date(2026, 12, 4), {}, current=[])
    assert g.updates == [("sk-x", ["build", "cc-flash", "ds-flash", "title"])]


def test_new_period_starts_from_every_wallet_open():
    g = FakeGateway()
    state, messages = run_once(
        g, "sk-x", 4.0, date(2026, 12, 4), {"period": "2026-11", "closed": {"go": True}}
    )
    assert state["closed"]["go"] is True
    assert messages == ["Go at its line (9.0 spent, line 4.0 of 100) — traffic moved to GOAT"]


def test_webhook_target_strips_discord_suffixes():
    from pace import webhook_target

    base = "https://discord.com/api/webhooks/1/token"
    assert webhook_target(base + "/github") == (base, "content")
    assert webhook_target(base + "/slack") == (base, "content")
    assert webhook_target(base) == (base, "content")
    assert webhook_target("https://hooks.example.com/abc") == (
        "https://hooks.example.com/abc",
        "text",
    )


# ---- state in the virtual key's metadata ---------------------------------


def test_metadata_state_reads_the_nested_state():
    metadata = {"managed_by": "litellm-pace", "pace_state": {"period": "2026-12", "closed": {}}}
    assert pace.metadata_state(metadata) == {"period": "2026-12", "closed": {}}


def test_metadata_state_is_empty_when_missing_or_malformed():
    assert pace.metadata_state(None) == {}
    assert pace.metadata_state({"managed_by": "litellm-pace"}) == {}
    assert pace.metadata_state({"pace_state": "not-a-dict"}) == {}


class RecordingGateway(pace.Gateway):
    def __init__(self, metadata):
        super().__init__("http://example", "sk-master")
        self.metadata = metadata
        self.calls = []

    def _call(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == "GET" and path.startswith("/key/info?"):
            return {"info": {"metadata": self.metadata, "models": ["build"]}}
        return {}


def test_key_metadata_reads_the_key_info_metadata():
    g = RecordingGateway({"managed_by": "litellm-pace", "pace_state": {"period": "2026-12"}})
    assert g.key_metadata("sk-client") == {
        "managed_by": "litellm-pace",
        "pace_state": {"period": "2026-12"},
    }


def test_set_key_state_keeps_other_metadata_and_writes_nested_state():
    g = RecordingGateway({"managed_by": "litellm-pace", "owner": "opencode"})
    state = {"period": "2026-12", "closed": {"go": False}, "balance": "ok"}
    g.set_key_state("sk-client", state, metadata=g.metadata)
    assert g.calls == [
        (
            "POST",
            "/key/update",
            {
                "key": "sk-client",
                "metadata": {
                    "managed_by": "litellm-pace",
                    "owner": "opencode",
                    "pace_state": state,
                },
            },
        )
    ]


def test_set_key_state_reads_existing_metadata_when_not_supplied():
    g = RecordingGateway({"managed_by": "litellm-pace"})
    state = {"period": "2026-12", "closed": {}, "balance": "ok"}
    g.set_key_state("sk-client", state)
    assert [c[:2] for c in g.calls] == [
        ("GET", "/key/info?key=sk-client"),
        ("POST", "/key/update"),
    ]
    assert g.calls[1][2]["metadata"]["managed_by"] == "litellm-pace"
    assert g.calls[1][2]["metadata"]["pace_state"] == state


# ---- connection-refused retry -------------------------------------------


def test_gateway_retries_connection_refused_until_the_policy_settles(monkeypatch):
    import urllib.error

    calls = []
    sleeps = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise urllib.error.URLError(
                ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
            )
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(pace.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pace.time, "sleep", sleeps.append)
    g = pace.Gateway("http://litellm", "sk-master")
    assert g._call("GET", "/key/info") == {"ok": True}
    assert len(calls) == 2
    assert sleeps == [pace.CONNECT_RETRY_SECONDS]


def test_gateway_gives_up_after_the_retry_budget(monkeypatch):
    import urllib.error

    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        raise urllib.error.URLError(
            ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        )

    monkeypatch.setattr(pace.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pace.time, "sleep", lambda seconds: None)
    g = pace.Gateway("http://litellm", "sk-master")
    with pytest.raises(urllib.error.URLError):
        g._call("GET", "/key/info")
    assert len(calls) == pace.CONNECT_ATTEMPTS


def test_gateway_does_not_retry_other_connection_failures(monkeypatch):
    import urllib.error

    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        raise urllib.error.URLError("Name or service not known")

    monkeypatch.setattr(pace.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pace.time, "sleep", lambda seconds: None)
    g = pace.Gateway("http://litellm", "sk-master")
    with pytest.raises(urllib.error.URLError):
        g._call("GET", "/key/info")
    assert len(calls) == 1
