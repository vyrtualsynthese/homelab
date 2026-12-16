#!/usr/bin/env python3
"""Pace the gateway wallets against the calendar.

Each wallet (OpenCode Go, CommandCode GOAT) has a line: how much of its monthly
allowance should have been spent by today. This job reads the real spend from
LiteLLM's spend logs and compares it with that line. Two arms carry the
decision. For the lanes whose first hop is a free or metered deployment it adds
or removes the wallet's model names from one virtual key's `models` list, and
LiteLLM's router re-checks that list before every fallback
(`enforce_fallback_model_access`), so a wallet over its line is skipped. The key
list cannot do that for a lane whose first hop is the paid wallet: it is an
access check, and removing the name fails the request instead of moving it. So
the reader lanes carry one deployment per wallet in the gateway's database, and
this job blocks the wallet's copy at its line (`POST /model/block`); the router
serves whichever copy is open.

The metered DeepSeek balance is the valve: it is never removed. The job fails
open — any error leaves the key untouched and exits non-zero, so a broken timer
cannot lock the operator out of the gateway.

The key itself is provisioned here too. A Postgres volume reset deletes every
virtual key while the environment keeps the value OpenCode was given, so every
request then answers `token_not_found_in_db`. Because this job already runs
every ten minutes in the cluster, it recreates a missing key from the environment
and the configured model names before pacing it, instead of waiting for a hand
repair. The pacing state travels in that key's LiteLLM metadata, so an ephemeral
CronJob pod needs no claim, no local file and no Kubernetes API token.

The spend lives in that same Postgres, so the same reset empties the history:
the line then counts only the days since the volume was created and under-reads
the month until it refills (the floor was 2026-12-10 on 2026-12-11). The console
is the ground truth the line approximates, and there is no API for it.

Plain language: one unit is one percent of a month's allowance. The pool is
100 units per wallet, and the line keeps back the last 2 units so the month
does not end in a hard stop.
"""

from __future__ import annotations

import calendar
import errno
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

GATEWAY = os.environ.get("LITELLM_GATEWAY", "http://litellm.litellm.svc.cluster.local:4000")
DEEPSEEK_BALANCE = "https://api.deepseek.com/user/balance"
PARIS = ZoneInfo("Europe/Paris")
STATE_KEY = "pace_state"
# A newly created CronJob pod can race the NetworkPolicy rule that admits it
# to the gateway. A refused connect happens before any request is sent, so it
# is safe to retry for a few seconds before failing open.
CONNECT_ATTEMPTS = 6
CONNECT_RETRY_SECONDS = 2.0

POOL = 100.0
MARGIN = 2.0
LOW_BALANCE = 1.0
EMPTY_BALANCE = 0.05

# The gateway's working set: five card sessions, the driver and a subagent.
# Recreated keys carry the same cap as the one the README describes.
MAX_PARALLEL_REQUESTS = 8

WALLETS = ("go", "goat", "metered")

# The model strings LiteLLM writes into its spend rows, per wallet.
WALLET_MODELS: dict[str, frozenset[str]] = {
    "go": frozenset(
        {
            "openai/deepseek-v4.1-flash",
            "openai/mimo-v2.6-flash",
            "openai/mimo-v2.6-pro",
        }
    ),
    "goat": frozenset(
        {
            "openai/deepseek/deepseek-v4.1-flash",
            "openai/xiaomi/mimo-v2.6-flash",
            "openai/xiaomi/mimo-v2.6-pro",
        }
    ),
    "metered": frozenset(
        {
            # Before 2026-12-04 the metered hops used the plain OpenAI adapter.
            "openai/deepseek-flash",
            "openai/deepseek-v4-pro",
            # The DeepSeek adapter, chosen so reasoning_content is replayed.
            "deepseek/deepseek-flash",
            "deepseek/deepseek-v4-pro",
        }
    ),
}

# The key model names that are removed when a wallet is closed.
WALLET_HOPS: dict[str, tuple[str, ...]] = {
    "go": ("go-flash", "go-mimo-flash", "go-mimo-pro"),
    "goat": ("cc-flash", "cc-mimo-flash", "cc-mimo-pro"),
    "metered": (),
}

# Models that cost money but are deliberately outside the pools. Their spend is
# not counted and must not stop the run: the critic's Opus lane is the one that
# matters today.
UNPACED_MODELS = frozenset(
    {
        "openai/claude-opus-5-5",
        "claude-opus-5-5",
        "openai/iceman-contributor-free",
        "stealth/glyph-cluster:free",
        "kilo-auto/free",
    }
)

# Rows logged under a lane group's name instead of a deployment's.
#
# Seen on a stream that broke mid-flight: the row of 2026-12-11 carried
# `model: build`, 303,745 prompt tokens, an empty `api_base`, a failure status,
# and was priced at Go Flash's own rates. Why LiteLLM names the group on a
# failed stream is not established; the row is what this handles, not a theory. Which wallet paid is knowable
# only from that price, so the row is left out of the count and reported
# instead. $0.09 a month is noise in the line; raising on it stopped the job for
# every run until the row aged out of the month, which is the failure #1538
# fixes. A deployment name nobody listed here still raises, and that is what
# catches a new hop the pacing does not know about.
LANE_GROUPS = frozenset(
    {
        "build",
        "build-paid",
        "general",
        "general-paid",
        "summary",
        "summary-paid",
        "search",
        "search-private",
        "title",
        "review",
        "deep",
        "audit",
        "opus",
    }
)

# The lanes whose switch is a block, not a key edit.
#
# They are DB-stored deployments, one per wallet: a deployment in `config.yaml`
# cannot be blocked (`POST /model/block` answers 400 "only supported for
# DB-stored models"), and blocking a lane's only deployment answers 403 instead
# of falling back (both measured 2026-12-11, card #1539). With a copy per
# wallet, blocking one leaves the other to answer.
READER_LANES = frozenset({"review", "deep", "audit"})
WALLET_API_BASE = {"go": "/inference/go/", "goat": "api.commandcode.ai"}

# What a closed wallet leaves behind, for the message.
NEXT_PAYER = {"go": "GOAT", "goat": "the metered key"}
WALLET_LABEL = {"go": "Go", "goat": "GOAT", "metered": "DeepSeek"}


class UnknownSpend(Exception):
    """A model spent money and no wallet claims it."""


def pacing_line(day: int, days_in_month: int, pool: float = POOL, margin: float = MARGIN) -> float:
    """How many units may have been spent by `day` of a `days_in_month` month."""
    return (pool - margin) * day / days_in_month


def paris_today(now: datetime | None = None) -> date:
    """Today's date in Europe/Paris, the timezone the allowances reset in."""
    moment = now or datetime.now(timezone.utc)
    return moment.astimezone(PARIS).date()


def month_length(today: date) -> int:
    """How many days `today`'s month has."""
    return calendar.monthrange(today.year, today.month)[1]


def _model_wallet() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for wallet, models in WALLET_MODELS.items():
        for model in models:
            lookup[model] = wallet
    return lookup


_MODEL_WALLET = _model_wallet()


def wallet_of(model: str) -> str | None:
    """Which wallet paid for `model`, or None when it is not a wallet's model."""
    return _MODEL_WALLET.get(model)


def wallet_spend(days: list[dict]) -> dict[str, float]:
    """Sum the `/spend/logs` body by wallet.

    Raises UnknownSpend for a model that spent money and belongs to no wallet:
    a new hop the job does not know would otherwise be invisible, and the wallet
    it bills would never close.
    """
    totals = {wallet: 0.0 for wallet in WALLETS}
    unknown: dict[str, float] = {}
    for day in days or []:
        for model, spend in (day.get("models") or {}).items():
            amount = float(spend or 0.0)
            wallet = wallet_of(model)
            if wallet is not None:
                totals[wallet] += amount
            elif amount > 0.0 and model not in UNPACED_MODELS and model not in LANE_GROUPS:
                unknown[model] = unknown.get(model, 0.0) + amount
    if unknown:
        named = ", ".join(f"{model} ({spent:.4f})" for model, spent in sorted(unknown.items()))
        raise UnknownSpend(f"spend on a model no wallet claims: {named}")
    return totals


def group_spend(days: list[dict]) -> dict[str, float]:
    """The spend booked under a lane group's name, which no wallet can claim.

    A row that failed mid-flight was logged under the name the client asked for,
    so it counts against whichever hop served it and only the priced amount
    hints at which one. The line cannot use it, so the job prints it rather than stopping.
    """
    groups: dict[str, float] = {}
    for day in days or []:
        for model, spend in (day.get("models") or {}).items():
            amount = float(spend or 0.0)
            if amount > 0.0 and model in LANE_GROUPS:
                groups[model] = groups.get(model, 0.0) + amount
    return groups


def reader_deployments(entries: list[dict]) -> dict[str, list[tuple[str, bool]]]:
    """Each wallet's reader deployments, as (model id, blocked) pairs.

    Only a DB-stored entry carries an id the block endpoint accepts, and the
    gateway's two wallets are told apart by the upstream they point at: the
    `api_base` is what survives a rename on either side.
    """
    found: dict[str, list[tuple[str, bool]]] = {wallet: [] for wallet in WALLET_API_BASE}
    for entry in entries or []:
        info = entry.get("model_info") or {}
        if entry.get("model_name") not in READER_LANES or not info.get("db_model"):
            continue
        base = (entry.get("litellm_params") or {}).get("api_base") or ""
        for wallet, marker in WALLET_API_BASE.items():
            if marker in base and info.get("id"):
                found[wallet].append((info["id"], bool(info.get("blocked"))))
    return found


def reader_blocks(
    deployments: dict[str, list[tuple[str, bool]]], closed: dict[str, bool]
) -> list[tuple[str, bool]]:
    """The (model id, blocked) pairs whose state has to change this pass."""
    return [
        (model_id, closed[wallet])
        for wallet, items in deployments.items()
        for model_id, blocked in items
        if blocked != closed[wallet]
    ]


def decide(spend: dict[str, float], line: float) -> dict[str, bool]:
    """Which wallets must be closed: those at or above the line."""
    closed = {wallet: spend.get(wallet, 0.0) >= line for wallet in WALLETS}
    # The valve is never closed: however much is spent there, it stays open.
    closed["metered"] = False
    return closed


def desired_models(all_names: list[str], closed: dict[str, bool]) -> list[str]:
    """The key's model list with every closed wallet's hops removed."""
    names = set(all_names)
    for wallet, is_closed in closed.items():
        if is_closed:
            names.difference_update(WALLET_HOPS.get(wallet, ()))
    return sorted(names)


def transitions(
    previous: dict[str, bool],
    current: dict[str, bool],
    spend: dict[str, float],
    line: float,
) -> list[str]:
    """One sentence per wallet that changed state, and nothing when none did."""
    messages: list[str] = []
    for wallet in ("go", "goat"):
        was = bool(previous.get(wallet, False))
        now = bool(current.get(wallet, False))
        label = WALLET_LABEL[wallet]
        spent = spend.get(wallet, 0.0)
        if now and not was:
            messages.append(
                f"{label} at its line ({spent:.1f} spent, line {line:.1f} of "
                f"{POOL:.0f}) — traffic moved to {NEXT_PAYER[wallet]}"
            )
        elif was and not now:
            messages.append(
                f"{label} under its line again ({spent:.1f} spent, line {line:.1f} of "
                f"{POOL:.0f}) — back on {label}"
            )
    return messages


def balance_bucket(balance: float, previous: str) -> tuple[str, str | None]:
    """The new bucket for the metered balance, and the message when it changed."""
    if balance <= EMPTY_BALANCE:
        bucket = "empty"
    elif balance < LOW_BALANCE:
        bucket = "low"
    else:
        bucket = "ok"
    if bucket == previous:
        return bucket, None
    if bucket == "empty":
        return bucket, (
            f"DeepSeek balance empty: ${balance:.2f} left — the metered valve is dry, "
            "no lane can fall back any further"
        )
    if bucket == "low":
        return bucket, f"DeepSeek balance low: ${balance:.2f} left — the metered valve is nearly dry"
    if previous in ("low", "empty"):
        return bucket, f"DeepSeek balance topped back up: ${balance:.2f} left"
    return bucket, None


DISCORD_SUFFIXES = ("/github", "/slack")
USER_AGENT = "litellm-pace/1.0 (+https://github.com/vyrtualsynthese/config)"


def webhook_target(webhook: str) -> tuple[str, str]:
    """The URL to post to and the body field it expects: `content` or `text`.

    Discord changes only the *rendering* by its path suffix, and `/github`
    refuses any body without a GitHub event's `sender` object — which is why a
    plain message to the suffix Discord gave `infra-main` answers `400 sender:
    This field is required`. Reducing the URL to its plain form makes the body
    predictable: `content` on Discord, `text` everywhere else (the Slack shape
    most webhooks accept).
    """
    url = webhook.rstrip("/")
    for suffix in DISCORD_SUFFIXES:
        if url.endswith(suffix):
            url = url[: -len(suffix)]
            break
    field = "content" if "discord.com" in urllib.parse.urlparse(url).netloc else "text"
    return url, field


def notify(text: str, webhook: str | None) -> None:
    """Post one message, and never let a dead webhook stop the pacing."""
    if not webhook:
        print(f"pace: no webhook configured, message not sent: {text}", file=sys.stderr)
        return
    url, field = webhook_target(webhook)
    payload = {field: text}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            answer.read()
    except Exception as err:  # noqa: BLE001 — an alert must never stop the job
        print(f"pace: webhook failed ({err}); message not sent: {text}", file=sys.stderr)


class Gateway:
    """Just enough of the LiteLLM admin API for this job."""

    def __init__(self, base_url: str, master_key: str, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.master_key = master_key
        self.timeout = timeout

    def _call(self, method: str, path: str, payload: dict | None = None):
        for attempt in range(CONNECT_ATTEMPTS):
            request = urllib.request.Request(
                f"{self.base_url}{path}",
                data=None if payload is None else json.dumps(payload).encode(),
                headers={
                    "Authorization": f"Bearer {self.master_key}",
                    "Content-Type": "application/json",
                },
                method=method,
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as answer:
                    return json.loads(answer.read() or b"null")
            except urllib.error.HTTPError as err:
                body = err.read().decode(errors="replace")[:400]
                raise RuntimeError(f"{method} {path} -> {err.code}: {body}") from err
            except urllib.error.URLError as err:
                reason = getattr(err, "reason", None)
                refused = isinstance(reason, ConnectionRefusedError) or (
                    getattr(reason, "errno", None) == errno.ECONNREFUSED
                )
                if not refused or attempt + 1 >= CONNECT_ATTEMPTS:
                    raise
                time.sleep(CONNECT_RETRY_SECONDS)

    def model_names(self) -> list[str]:
        body = self._call("GET", "/model/info")
        return sorted({entry["model_name"] for entry in body["data"]})

    def spend_days(self, start: date, end: date) -> list[dict]:
        query = urllib.parse.urlencode(
            {"start_date": start.isoformat(), "end_date": end.isoformat()}
        )
        return self._call("GET", f"/spend/logs?{query}") or []

    def key_models(self, key: str) -> list[str]:
        query = urllib.parse.urlencode({"key": key})
        body = self._call("GET", f"/key/info?{query}")
        return list(body["info"].get("models") or [])

    def set_key_models(self, key: str, models: list[str]) -> None:
        self._call("POST", "/key/update", {"key": key, "models": models})

    def key_metadata(self, key: str) -> dict:
        query = urllib.parse.urlencode({"key": key})
        info = self._call("GET", f"/key/info?{query}").get("info") or {}
        return dict(info.get("metadata") or {})

    def set_key_state(self, key: str, state: dict, metadata: dict | None = None) -> None:
        """Store the pacing state in the key's metadata, keeping other fields."""
        merged = dict(self.key_metadata(key) if metadata is None else metadata)
        merged[STATE_KEY] = state
        self._call("POST", "/key/update", {"key": key, "metadata": merged})

    def model_entries(self) -> list[dict]:
        return self._call("GET", "/model/info")["data"]

    def set_blocked(self, model_id: str, blocked: bool) -> None:
        path = "/model/block" if blocked else "/model/unblock"
        self._call("POST", path, {"model_id": model_id})

    def key_exists(self, key: str) -> bool:
        """Whether the gateway still has this key, treating 404 as absent."""
        query = urllib.parse.urlencode({"key": key})
        try:
            self._call("GET", f"/key/info?{query}")
            return True
        except RuntimeError as err:
            if " -> 404:" in str(err):
                return False
            raise

    def create_key(self, key: str, models: list[str]) -> None:
        """Recreate the virtual key with the value OpenCode already holds."""
        self._call(
            "POST",
            "/key/generate",
            {
                "key": key,
                "key_alias": "opencode",
                "models": models,
                "max_parallel_requests": MAX_PARALLEL_REQUESTS,
                "metadata": {"managed_by": "litellm-pace"},
            },
        )


def ensure_key(gateway: Gateway, key: str, apply: bool = True) -> bool:
    """Provision the virtual key when the database has lost it.

    Returns True when the key was missing. A dry run reports the gap without
    writing; a real run recreates the key with every configured model name and
    lets the pass below narrow the list to the pacing decision.
    """
    if gateway.key_exists(key):
        return False
    if apply:
        gateway.create_key(key, gateway.model_names())
    return True


def run_once(
    gateway: Gateway,
    key: str,
    line: float,
    today: date,
    previous: dict,
    apply: bool = True,
    current: list[str] | None = None,
) -> tuple[dict, list[str]]:
    """One pass: read, decide, switch, report. Writes nothing but the key.

    `current` lets a dry run describe a key that does not exist yet, where
    reading it would answer 404.
    """
    period = f"{today.year:04d}-{today.month:02d}"
    carried = previous.get("closed") or {}
    if previous.get("period") != period:
        carried = {}
    was = {wallet: bool(carried.get(wallet, False)) for wallet in WALLETS}

    rows = gateway.spend_days(today.replace(day=1), today)
    spend = wallet_spend(rows)
    closed = decide(spend, line)
    blocks = reader_blocks(reader_deployments(gateway.model_entries()), closed)
    if apply:
        for model_id, blocked in blocks:
            gateway.set_blocked(model_id, blocked)
    names = gateway.model_names()
    want = desired_models(names, closed)
    current = list(current) if current is not None else gateway.key_models(key)
    if apply and sorted(current) != want:
        gateway.set_key_models(key, want)

    return (
        {
            "period": period,
            "closed": closed,
            "spend": spend,
            "groups": group_spend(rows),
            "blocks": len(blocks),
            "current": current,
            "desired": want,
        },
        transitions(was, closed, spend, line),
    )


def metadata_state(metadata: dict | None) -> dict:
    state = (metadata or {}).get(STATE_KEY)
    return state if isinstance(state, dict) else {}


def deepseek_balance(key: str) -> float | None:
    """The metered balance in dollars, or None when it cannot be read."""
    request = urllib.request.Request(
        DEEPSEEK_BALANCE, headers={"Authorization": f"Bearer {key}"}
    )
    with urllib.request.urlopen(request, timeout=15) as answer:
        body = json.loads(answer.read())
    infos = body.get("balance_infos") or []
    if not infos:
        return None
    return float(infos[0]["total_balance"])


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in argv

    master_key = os.environ.get("LITELLM_MASTER_KEY")
    key = os.environ.get("LITELLM_OPENCODE_KEY")
    if not master_key or not key:
        print("pace: LITELLM_MASTER_KEY and LITELLM_OPENCODE_KEY are both required", file=sys.stderr)
        return 1
    webhook = os.environ.get("SLACK_WEBHOOK_URL") or os.environ.get("DISCORD_WEBHOOK_URL")
    deepseek_key = os.environ.get("DEEPSEEK_KEY")

    try:
        today = paris_today()
        line = pacing_line(today.day, month_length(today))
        gateway = Gateway(GATEWAY, master_key)
        created = ensure_key(gateway, key, apply=not dry_run)
        if created:
            print(
                "pace: virtual key was missing; "
                + ("would recreate it" if dry_run else "recreated it"),
                file=sys.stderr,
            )
        metadata = None if created else gateway.key_metadata(key)
        previous = metadata_state(metadata)
        state, messages = run_once(
            gateway,
            key,
            line,
            today,
            previous,
            apply=not dry_run,
            current=[] if created and dry_run else None,
        )

        spend = state["spend"]
        print(
            f"pace: {today} line {line:.1f} of {POOL:.0f} — "
            + ", ".join(f"{wallet} {spend[wallet]:.2f}" for wallet in WALLETS)
            + f" — closed: {', '.join(w for w, c in state['closed'].items() if c) or 'none'}"
            + (f" — reader deployments changed: {state['blocks']}" if state["blocks"] else "")
            + (
                " — unpriced lane rows: "
                + ", ".join(f"{model} {spent:.4f}" for model, spent in sorted(state["groups"].items()))
                if state["groups"]
                else ""
            )
        )
        if dry_run:
            print(f"pace: current key models: {sorted(state['current'])}")
            print(f"pace: desired key models: {state['desired']}")
            return 0

        bucket = previous.get("balance") or "ok"
        if deepseek_key:
            try:
                balance = deepseek_balance(deepseek_key)
            except Exception as err:  # noqa: BLE001 — an unreadable balance is a warning
                print(f"pace: balance unreadable ({err})", file=sys.stderr)
                balance = None
            if balance is not None:
                bucket, message = balance_bucket(balance, bucket)
                if message:
                    messages.append(message)

        for message in messages:
            notify(message, webhook)

        stored = {"period": state["period"], "closed": state["closed"], "balance": bucket}
        if stored != previous:
            gateway.set_key_state(key, stored, metadata=metadata)
        return 0
    except Exception as err:  # noqa: BLE001 — fail open, never touch the key twice
        print(f"pace: stopped without changing the key: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
