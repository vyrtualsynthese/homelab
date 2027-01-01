#!/usr/bin/env python3
"""Posture and identity in one /metrics page.

Two rules shaped it. Nothing here may put a visitor's address in a Prometheus
label: Prometheus answers unauthenticated on the LAN, so the per-address views
live in the gated log store instead. One exception, and it is not the address:
`homelab_authentik_signins_15m_by_source` carries a salted pseudonym, because a
rule cannot join "twenty failures" to "the sign-in that worked" any other way,
and a pseudonym is what lets the join happen without printing who was knocking.
The salt is a Secret key, so the label is not one rainbow table away from the
address. And every number is either read from the
cluster under a read-only ServiceAccount or compared against a value this
repository already states — no second policy, and the one copied list has a test
that fails the moment it disagrees with `hack/check_exposure.py`.

The poll loop and the HTTP server are separate threads on purpose: a poll that
hangs on the API server must not stop `/metrics` answering, and a failed poll
leaves both the last snapshot and the success timestamp exactly where they were,
so `SecurityStackBlind` reads a number that only moves on success. The timestamp
covers every configured source: the cluster read always, the authentik sign-in
read when a token is present, and the LAPI guard read when a machine password is,
so an authentik or CrowdSec outage stops it rather than leaving stale counts
looking live. One asymmetry, in `measure()`: the fifteen-minute window
is the one the rule reads, so a wide window too large to walk keeps its last value
and freezes the timestamp instead of taking the narrow count down with it. With no
token the exporter is posture-only and publishes no sign-in family at all — a zero
there would read as a quiet day.

Deployed from the chart's ConfigMap; the account reads two lists and nothing
else, see `templates/rbac.yaml`.
"""

import hashlib
import ipaddress
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple

PUBLIC_HOSTS = {h.strip() for h in os.environ.get("PUBLIC_HOSTS", "").split(",") if h.strip()}
INGRESS_ROUTE_URL = "/apis/traefik.io/v1alpha1/ingressroutes"
PODS_URL = "/api/v1/pods"
LAN_GATE = "lan-only"
API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
PORT = int(os.environ.get("PORT", "9105"))
INTERVAL = int(os.environ.get("INTERVAL_SECONDS", "60"))
REQUEST_TIMEOUT = 10
POD_TEMPLATE_HASH = re.compile(r"-[a-z0-9]{5,10}$")
# From values.yaml, so the endpoint is a chart decision and not a constant in code.
AUTHENTIK_URL = os.environ.get("AUTHENTIK_URL", "https://authentik.kub.home.ashudev.com")
# The CrowdSec Local API, over the cluster network. The machine credential is a
# secret made by hand; without it the CAPI guard publishes nothing, like the
# sign-in families without their authentik token.
CROWDSEC_URL = os.environ.get("CROWDSEC_URL", "http://crowdsec-service:8080").rstrip("/")
CROWDSEC_ALLOWLIST = os.environ.get("CROWDSEC_ALLOWLIST", "homelab-lan")
CROWDSEC_MACHINE_ID = os.environ.get("CROWDSEC_MACHINE_ID", "security-exporter")
# The GeoLite2 city database is copied into the pod by an init container from the
# pinned CrowdSec image, so the exporter can turn an alert's address into a
# country and a city. The LAPI's alert API has the country and coordinates but
# no city name. A missing database leaves both as "unknown" and is logged once;
# it must never stop the posture or CAPI reads.
CROWDSEC_GEOIP_DB = os.environ.get("CROWDSEC_GEOIP_DB", "")
_GEOIP_READER = None
_GEOIP_TRIED = False
# A 24-hour spray must not turn the alert walk into an OOM: 1,000 alerts is
# about five times the measured day. Ask for one more and refuse a partial
# count rather than undercount or freeze the freshness stamp silently.
CROWDSEC_ACTIVITY_CAP = 1000
# The server caps `page_size` at 100 however large a value is asked for. Twenty
# pages is 2,000 events, roughly 130 a minute across the fifteen-minute walk, and
# far past the measured baseline (a handful a day). It is a cap rather than a
# promise: reaching it raises, because a partial list would publish a sign-in count
# that is silently too small.
AUTHENTIK_PAGE_CAP = 20
# The 24-hour window is a report, not a trigger, and a day can hold far more events
# than a quarter of an hour: 200 pages is 20,000 events, which a slow spray against
# the sign-in page can still exceed. Past it the narrow window keeps counting and
# the wide one keeps its last value, see `measure()`.
AUTHENTIK_WIDE_PAGE_CAP = 200
# The per-source view exists for one rule: a success from a source that was
# failing hard shortly before. Two numbers shape it.
#
# The floor keeps a retyped password out of the family: on 2026-11-14 a browser
# failed three times in nine seconds and then signed in, which is a person, not a
# source. A source is published from `SOURCE_FLOOR` failures up.
#
# The cap is what a distributed spray cannot grow past. Twenty repeatedly failing
# sources in one window is already a scenario; the remainder is counted by
# `homelab_authentik_signins_by_source_omitted` rather than dropped silently.
SOURCE_FLOOR = 3
SOURCE_CAP = 20


class Posture(NamedTuple):
    routes: int
    ungated: int
    public: int


class Sources(NamedTuple):
    """Per-source counts, present only when a salt is configured.

    The key is `(source, outcome)` with the source a pseudonym, so one address is
    one series pair across the whole page. `omitted` is how many repeatedly
    failing sources the cap left off, because a capped page that looks complete
    is the same lie as a partial count.
    """

    counts: dict[tuple[str, str], int]
    omitted: int


class SignIns(NamedTuple):
    """Both windows, bucketed. Present only after a successful authentik read.

    `last_24h` is optional on purpose: the narrow window is the one the sign-in
    rule reads, so a wide window too large to walk carries the previous value
    forward (or nothing) instead of taking the narrow count down with it.
    `sources` is narrower still: it is computed from the fifteen-minute window
    only, which is the one the burst rule reads, and it is absent without a salt.
    """

    last_15m: dict[str, int]
    last_24h: dict[str, int] | None = None
    sources: Sources | None = None


class Crowdsec(NamedTuple):
    """The CAPI guard: how many active CAPI decisions touch the allowlist, and its size.

    Present only after a successful LAPI read. `allowlist` is the name the gauge
    carries as a label, so an operator can tell which list was measured. Zero entries
    is a measurement ("the list is gone"), never an absence.
    """

    guarded: int
    allowlist_items: int
    allowlist: str


class CrowdsecActivity(NamedTuple):
    """Bounded counts and per-record log lines from the LAPI's local alerts.

    The Prometheus families carry only bounded labels: scenario, origin and
    country. The address and the city never become labels (Prometheus answers
    unauthenticated on the LAN); they are emitted as JSON lines and read from
    Loki, which is gated. `records` holds `(key, line)` pairs so a poll can log
    each alert and active decision once while the snapshot itself stays a plain
    value.
    """

    active: dict[tuple[str, str, str], int]
    alerts_24h: dict[str, int]
    records: tuple[tuple[str, str], ...] = ()


class Snapshot(NamedTuple):
    routes: int
    ungated: int
    public: int
    privileged: int
    last_success: float
    # None means "not read": no token configured, or no successful authentik read
    # yet. `render()` publishes no sign-in family in that case, never a zero.
    signins: SignIns | None = None
    # None for the same reason: no machine credential, or no successful LAPI read.
    crowdsec: Crowdsec | None = None
    # The local alerts and active decisions, read with the same machine
    # credential as the CAPI guard.
    activity: CrowdsecActivity | None = None


def _middleware_names(route):
    """Every middleware name one router references, normalised.

    The CRD carries `{name, namespace}` objects; a rendered chart can also carry
    the legacy `namespace-name@kubernetescrd` string. Both name the same object,
    so both are reduced to the bare name. A prefix strip, not a replace: a
    middleware whose own name contains `kube-system-` must not be mangled.
    """
    names = []
    for middleware in route.get("middlewares") or []:
        name = middleware if isinstance(middleware, str) else middleware.get("name", "")
        names.append(str(name).split("@")[0].removeprefix("kube-system-"))
    return names


def hosts_of(route) -> list[str]:
    """Every backticked `Host()` one router matches. Only that shape is counted.

    A `HostRegexp(...)` or `HostSNI(...)` match, or a double-quoted `Host("...")`,
    contributes nothing and its route leaves the count silently — no chart in this
    repository uses those forms, and a router shape this cannot read is a change to
    make deliberately rather than to guess at.
    """
    out = []
    match = route.get("match") or ""
    for chunk in match.split("Host(`")[1:]:
        out.append(chunk.split("`")[0])
    return out


def gated(document) -> bool:
    """True when every router of an IngressRoute carries a middleware named `lan-only`.

    The gate is per router, so this is the document-wide reading: a document is
    only fully gated when none of its routes is open. `posture()` works per route
    for that reason; this helper exists for the one-place check and for tests.
    """
    routes = (document.get("spec") or {}).get("routes") or []
    return bool(routes) and all(LAN_GATE in _middleware_names(route) for route in routes)


def posture(documents, public: set[str]) -> Posture:
    """Count the live objects, the exposed hostnames, and the allowlisted ones.

    Three grains, and each number means exactly one thing:

    * `routes` is every live `IngressRoute` object, the same unit
      `kubectl get ingressroute | wc -l` counts and the constant in values.yaml is
      written in. An object that publishes no host still exists and is still
      counted: the `legacy-internal-redirect` pair carries no `Host()` match, and
      leaving them out made the gauge read 76 against a constant of 78 (2026-12-04).
      Counting host matches instead would inflate one object that routes `/` and
      `/api` on one name, and one name that two objects serve (a `websecure` router
      and its `web` redirect twin).
    * `published` is the allowlisted **hostnames** that are live: the intersection,
      so a name served by two objects counts once.
    * `ungated` is the **hostnames** nobody declared that have at least one router
      with no `lan-only` middleware. The gate is per router, not per object: an
      object can hold a gated route and an ungated one, and the ungated one answers
      whoever sends its `Host` header. A host is therefore ungated when *any* of
      its routers is, which is the safe reading.

    The two exposed families never count the same name: an allowlisted host is
    `published` whether or not it is gated, because it is meant to be reachable. A
    name is not classified by what it resolves to either — the router chooses by
    `Host` header, so an ungated `.kub.local` route answers whoever sends that
    header, and calling it "internal" because DNS says so is the assumption
    `hack/check_exposure.py` exists to refuse.
    """
    objects = len(documents)
    live: set[str] = set()
    ungated_hosts: set[str] = set()
    for document in documents:
        seen: list[str] = []
        for route in (document.get("spec") or {}).get("routes") or []:
            route_hosts = hosts_of(route)
            seen.extend(route_hosts)
            if LAN_GATE not in _middleware_names(route):
                ungated_hosts.update(route_hosts)
        live.update(seen)
    return Posture(objects, len(ungated_hosts - public), len(public & live))


def _controller(pod):
    """The workload a pod belongs to, or None when it belongs to nobody.

    The pod's first owner is its controller. A Deployment reaches its pods
    through a ReplicaSet whose name carries the pod-template hash, and that hash
    changes on every rollout, so it is stripped: one Deployment stays one
    workload across a redeploy. A DaemonSet, StatefulSet or Job names itself
    already and is used as it is.

    The identity is the triple `(namespace, kind, name)`: a Deployment `foo` in
    one namespace and a DaemonSet `foo` in another are two workloads, and keying
    on the bare name would quietly count them as one.
    """
    metadata = pod.get("metadata") or {}
    owners = metadata.get("ownerReferences") or []
    if not owners:
        return None
    owner = owners[0]
    name = str(owner.get("name") or "")
    kind = str(owner.get("kind") or "")
    if not name or not kind:
        return None
    if kind == "ReplicaSet":
        name = POD_TEMPLATE_HASH.sub("", name)
    return (metadata.get("namespace") or "", kind, name)


def privileged(pods) -> int:
    """Distinct Running workloads with a privileged container, in either list.

    Not a pod count: a DaemonSet runs one pod per node, a Deployment one per
    replica, and a rollout replaces every pod of it. Counting pods would make
    the drift alert move on its own, with no decision behind it. Pods with no
    owner are left out (k3s's own jobs), and so is any pod that is not
    `Running`, so a finished job never enters the number.
    """
    controllers = set()
    for pod in pods:
        if (pod.get("status") or {}).get("phase") != "Running":
            continue
        controller = _controller(pod)
        if controller is None:
            continue
        spec = pod.get("spec") or {}
        containers = (spec.get("containers") or []) + (spec.get("initContainers") or [])
        for container in containers:
            if (container.get("securityContext") or {}).get("privileged"):
                controllers.add(controller)
                break
    return len(controllers)


def count_outcomes(events):
    """Bucket authentik's event actions into the three outcomes the rules read.

    `login_failed` is a failure and `login` a success; everything else is
    `other`, which keeps `model_updated` noise from being counted as a sign-in.
    `login_success` is not an action the API emits today — it is here for
    forward-compatibility, so a rename upstream does not read as "no sign-ins".

    One deliberate omission: no event carries an address into a label. The counts
    are aggregate; the per-address view is a Loki query against the gate's log.
    `count_sources()` is the one exception, and it publishes a pseudonym.
    """
    counts = {"success": 0, "failure": 0, "other": 0}
    for event in events:
        counts[_outcome(event.get("action") or "")] += 1
    return counts


def _outcome(action):
    """One event's outcome, in the three names the families publish."""
    if action == "login_failed":
        return "failure"
    if action in ("login", "login_success"):
        return "success"
    return "other"


def source_key(address, salt):
    """A stable pseudonym for one address: sha256(salt + address), sixteen hex.

    Not anonymity, and the code says so rather than pretending: IPv4 is small
    enough to walk in seconds, so the salt is what stands between this label and
    the address. It keeps the address off an endpoint that answers unauthenticated
    on the LAN, and the plain address stays in authentik's event log, where the
    person acting on the alert reads it.
    """
    return hashlib.sha256(f"{salt}\x00{address}".encode()).hexdigest()[:16]


def count_sources(events, salt, floor=SOURCE_FLOOR, cap=SOURCE_CAP):
    """Per-source counts for the sources that failed repeatedly, and the omitted count.

    The floor is the difference between a typo and a source worth naming: measured
    on 2026-11-14, three failures thirty seconds before the sign-in that worked,
    from the operator's own browser. A source is published once it has `floor`
    failures, and every such source is published with both outcomes so the rule
    can join them on one key. The cap is what a distributed spray cannot grow past;
    `omitted` says how many sources it left out.

    Sources are ranked by failures, then successes, then the address, so the page
    is deterministic between polls. An event with no address is skipped: it cannot
    be attributed, and inventing a bucket for it would make one source out of
    every unattributed event.
    """
    per_address: dict[str, dict[str, int]] = {}
    for event in events:
        address = str(event.get("client_ip") or "").strip()
        outcome = _outcome(event.get("action") or "")
        if not address or outcome == "other":
            continue
        counts = per_address.setdefault(address, {"failure": 0, "success": 0})
        counts[outcome] += 1
    repeated = sorted(
        (item for item in per_address.items() if item[1]["failure"] >= floor),
        key=lambda item: (-item[1]["failure"], -item[1]["success"], item[0]),
    )
    counts: dict[tuple[str, str], int] = {}
    for address, outcomes in repeated[:cap]:
        key = source_key(address, salt)
        for outcome in ("failure", "success"):
            counts[(key, outcome)] = outcomes[outcome]
    return counts, len(repeated) - len(repeated[:cap])


def events_url(now, minutes, page=None):
    """One page of the events window that ends at `now`.

    `page_size=1000` is in the URL because it is asked for, not because it is
    received: the server caps a page at 100 whatever the request says, so the
    caller must walk pages rather than trust one answer. `page` is added only when
    following `pagination.next`, which is an integer page number, not a URL.
    """
    since = (now - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S")
    url = (f"{AUTHENTIK_URL}/api/v3/events/events/"
           f"?page_size=1000&ordering=-created&created__gte={urllib.parse.quote(since)}")
    if page is not None:
        url += f"&page={page}"
    return url


def _timestamp(stamp):
    """One RFC 3339 string as an aware datetime, or None when it cannot be read.

    authentik's events and CrowdSec's decisions both write `Z`; `fromisoformat`
    reads it on 3.11+. A naive value gets UTC, because the alternative is a
    `TypeError` in a comparison that escapes the per-event loop.
    """
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _created(event):
    """The event's own timestamp, or None when the payload has none."""
    return _timestamp(event.get("created"))


def fetch_authentik(token, now, minutes, cap=AUTHENTIK_PAGE_CAP, opener=urllib.request.urlopen):
    """Every event in the window, walking pages until the window is exhausted.

    The server has no date filter: its OpenAPI schema offers pagination,
    `ordering` and `search` on `/events/events/` and nothing else, and a measured
    `created__gte` in the last 24 hours came back with events eight days old. The
    bound stays in the URL because it is the shape of the request, but the window
    is applied here, on each event's own `created`, and the walk stops at the first
    event that is older than the window. Without that the "15m" family would
    publish every event in the retention period.

    A non-200 raises, and so does a window that still has pages after `cap`: a
    partial list would undercount a burst while looking exactly like a quiet day,
    which is the one thing a sign-in count must not do. The cap is a parameter
    because the two windows are sized apart: a busy day must not blind the
    fifteen-minute view that `AuthentikSignInFailures` reads. The opener is
    injectable so the tests prove the transport without a network.
    """
    cutoff = now - timedelta(minutes=minutes)
    events = []
    page = None
    for _ in range(cap):
        request = urllib.request.Request(
            events_url(now, minutes, page),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with opener(request, timeout=REQUEST_TIMEOUT) as answer:
            if answer.status != 200:
                raise RuntimeError(f"authentik events: HTTP {answer.status}")
            body = json.loads(answer.read())
        for event in body.get("results") or []:
            created = _created(event)
            # Newest first, so the first old event ends the window. An event with
            # no readable timestamp is kept: a missing count is invisible, and
            # this is the only place an event could be lost.
            if created is not None and created < cutoff:
                return events
            events.append(event)
        page = (body.get("pagination") or {}).get("next")
        if not page:
            return events
    raise RuntimeError(
        f"authentik events: still more pages after {cap}; refusing a partial count"
    )


def fetch(path: str):
    """One API read under the pod's own read-only identity.

    A non-200 raises: an empty list on a refusal would publish a zero and read
    as a clean cluster, which is the one mistake this exporter must not make.
    """
    with open(f"{SA}/token", encoding="utf-8") as handle:
        token = handle.read().strip()
    request = urllib.request.Request(
        API + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    context = ssl.create_default_context(cafile=f"{SA}/ca.crt")
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context) as answer:
        if answer.status != 200:
            raise RuntimeError(f"{path}: HTTP {answer.status}")
        return json.loads(answer.read())


def allowlist_entries(allowlists, name):
    """The values of the named allowlist, or [] when the list is gone.

    The LAPI answers one object per allowlist, each with its `items`. A missing
    name is not an error here: it is the failure the rule exists to report, so it
    becomes a measurement of zero rather than an exception.
    """
    for allowlist in allowlists or []:
        if str(allowlist.get("name") or "") == name:
            return [str(item.get("value") or "") for item in allowlist.get("items") or []]
    return []


def _network(value):
    """One value as a network, or None when it is not an address (a country, a user)."""
    try:
        return ipaddress.ip_network(str(value).strip(), strict=False)
    except ValueError:
        return None


def guarded_decisions(alerts, allowlist_values, now):
    """Active CAPI decisions that overlap one of the allowlist's own entries.

    The ranges are the allowlist's entries, not a second copy in this file: the
    exporter counts, it never decides, and a copy here would be the place the
    policy drifts from the database. Overlap rather than containment, so a CAPI
    ban on `10.0.0.0/8` counts: it refuses the pods and the tunnel exactly as a
    ban on `10.8.0.0/24` would.
    """
    allowed = [net for net in (_network(value) for value in allowlist_values) if net is not None]
    if not allowed:
        return 0
    guarded = 0
    for alert in alerts or []:
        for decision in alert.get("decisions") or []:
            if str(decision.get("origin") or "") != "CAPI":
                continue
            until = _timestamp(decision.get("until"))
            # CrowdSec serialises a permanent decision's zero time as year 1, not
            # as an absent field. Reading it as an expiry would skip the ban this
            # guard exists to find.
            if until is not None and until.year > 1 and until <= now:
                continue
            value = _network(decision.get("value") or "")
            if value is not None and any(value.overlaps(net) for net in allowed):
                guarded += 1
    return guarded


def crowdsec_login(url, machine_id, password, opener=urllib.request.urlopen):
    """A machine JWT from `/v1/watchers/login`.

    A watcher, not a bouncer: a bouncer key reads `/v1/decisions` but not
    `/v1/allowlists`, so the allowlist size would need a second credential. One
    machine reads both, with the same call `cscli decisions list` makes.
    """
    body = json.dumps({"machine_id": machine_id, "password": password}).encode()
    request = urllib.request.Request(
        f"{url}/v1/watchers/login",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with opener(request, timeout=REQUEST_TIMEOUT) as answer:
        if answer.status != 200:
            raise RuntimeError(f"crowdsec login: HTTP {answer.status}")
        payload = json.loads(answer.read())
    token = str(payload.get("token") or "")
    if not token:
        raise RuntimeError("crowdsec login: no token in the answer")
    return token


def crowdsec_get(url, path, token, opener=urllib.request.urlopen):
    """One authenticated LAPI read. A non-200 raises, never an empty answer."""
    request = urllib.request.Request(
        f"{url}{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with opener(request, timeout=REQUEST_TIMEOUT) as answer:
        if answer.status != 200:
            raise RuntimeError(f"{path}: HTTP {answer.status}")
        return json.loads(answer.read())


def geo_reader():
    """The MaxMind city reader, opened once, or None when the database is absent."""
    global _GEOIP_READER, _GEOIP_TRIED
    if not _GEOIP_TRIED:
        _GEOIP_TRIED = True
        if CROWDSEC_GEOIP_DB:
            try:
                import maxminddb

                _GEOIP_READER = maxminddb.open_database(CROWDSEC_GEOIP_DB, maxminddb.MODE_MMAP)
            except Exception as error:  # noqa: BLE001 — a missing DB must not blind the guard
                print(f"geoip database not read ({CROWDSEC_GEOIP_DB}): {error}",
                      file=sys.stderr, flush=True)
        else:
            print("CROWDSEC_GEOIP_DB is empty: city names will read unknown",
                  file=sys.stderr, flush=True)
    return _GEOIP_READER


def geo_lookup(reader, address):
    """Return `(country, city)` for one address, `("", "")` when unknown.

    The reader is the MaxMind reader (injected in tests); only a single address
    is looked up, so a CIDR range falls back to the country the alert carries.
    """
    if reader is None or not address:
        return "", ""
    try:
        network = ipaddress.ip_network(str(address).strip(), strict=False)
        if network.num_addresses != 1:
            return "", ""
        record = reader.get(str(network.network_address)) or {}
    except Exception:  # noqa: BLE001 — an unreadable address is unknown, not fatal
        return "", ""
    country = str((record.get("country") or {}).get("iso_code") or "")
    city = str(((record.get("city") or {}).get("names") or {}).get("en") or "")
    return country, city


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")
_DURATION_SECONDS = {
    "ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3,
    "s": 1.0, "m": 60.0, "h": 3600.0,
}


def parse_duration(value):
    """A Go duration string (`3h58m28s`) as a timedelta; zero when unreadable."""
    total = 0.0
    for amount, unit in _DURATION.findall(str(value or "")):
        total += float(amount) * _DURATION_SECONDS[unit]
    return timedelta(seconds=total)


def _escape_label(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _activity_record(event, when, address, scenario, country, city, actions):
    """One JSON line for the gated log store; never a Prometheus label."""
    payload = {
        "event": event,
        "when": str(when or ""),
        "address": str(address or ""),
        "scenario": str(scenario or ""),
        "country": str(country or "unknown"),
        "city": str(city or "unknown"),
        "actions": str(actions or ""),
    }
    return json.dumps(payload, sort_keys=True)


class ActivityCapError(RuntimeError):
    """An alert read went past the cap; the detail snapshot keeps its last value."""


def check_activity_cap(alerts, name):
    """Refuse an alert read past the cap instead of silently undercounting."""
    if len(alerts) > CROWDSEC_ACTIVITY_CAP:
        raise ActivityCapError(
            f"crowdsec {name}: more than {CROWDSEC_ACTIVITY_CAP} alerts; "
            "refusing a partial count"
        )
    return alerts


def crowdsec_activity(local_alerts, active_alerts, reader, now):
    """Bounded aggregates and log records from the LAPI's local alerts.

    `local_alerts` is the last 24 hours of alerts, `active_alerts` those
    carrying a decision still in force. Every aggregate key is bounded except
    the address and city, which go only into `records` for Loki.
    """
    active: dict[tuple[str, str, str], int] = {}
    alerts_24h: dict[str, int] = {}
    records: list[tuple[str, str]] = []
    for alert in local_alerts or []:
        source = alert.get("source") or {}
        address = str(source.get("ip") or source.get("value") or "")
        country, city = geo_lookup(reader, address)
        country = country or str(source.get("cn") or "") or "unknown"
        city = city or "unknown"
        alerts_24h[country] = alerts_24h.get(country, 0) + 1
        actions = ", ".join(
            f"{decision.get('type') or 'ban'} ({decision.get('origin') or 'local'})"
            for decision in alert.get("decisions") or []
            if not decision.get("simulated")
        ) or "alert only"
        key = (f"alert:{alert.get('id') or alert.get('uuid') or address}"
               f"{alert.get('created_at') or ''}")
        line = _activity_record(
            "alert", alert.get("created_at") or alert.get("start_at"),
            address, alert.get("scenario"), country, city, actions,
        )
        records.append((key, line))
    for alert in active_alerts or []:
        source = alert.get("source") or {}
        for decision in alert.get("decisions") or []:
            if decision.get("simulated"):
                continue
            value = str(decision.get("value") or source.get("ip") or "")
            scenario = str(decision.get("scenario") or alert.get("scenario") or "")
            origin = str(decision.get("origin") or "crowdsec")
            country, city = geo_lookup(reader, value)
            if not country:
                country = str(source.get("cn") or "")
            country = country or "unknown"
            city = city or "unknown"
            active[(scenario, origin, country)] = active.get((scenario, origin, country), 0) + 1
            action = decision.get("type") or "ban"
            until = _timestamp(decision.get("until"))
            span = parse_duration(decision.get("duration"))
            raw_duration = str(decision.get("duration") or "").strip()
            if until is not None:
                if until.year <= 1:
                    actions = f"{action} permanent"
                else:
                    actions = f"{action} until {until.isoformat(timespec='seconds')}"
            elif span:
                actions = f"{action} until {(now + span).isoformat(timespec='seconds')}"
            elif raw_duration in ("0", "0s"):
                actions = f"{action} permanent"
            else:
                actions = f"{action} (expiry unknown)"
            key = f"decision:{decision.get('id') or value + scenario + origin}"
            line = _activity_record(
                "decision", alert.get("created_at") or alert.get("start_at"),
                value, scenario, country, city, actions,
            )
            records.append((key, line))
    return CrowdsecActivity(active, alerts_24h, tuple(records))


def activity_lines(records, seen):
    """The lines this poll has not logged yet, and the keys now in force.

    The seen set is the current set, so an alert leaving the 24-hour window or a
    decision expiring is forgotten rather than grown into forever. A key
    repeated inside one poll is still logged once.
    """
    current = {key for key, _ in records}
    lines = []
    emitted: set[str] = set()
    for key, line in records:
        if key in seen or key in emitted:
            continue
        emitted.add(key)
        lines.append(line)
    return lines, current


def log_activity(activity, seen, write=print):
    """Write the poll's new activity lines and return the keys now in force."""
    records = activity.records if activity is not None else ()
    lines, current = activity_lines(records, seen)
    for line in lines:
        write(line, flush=True)
    return current


def measure(public: set[str], now: datetime | None = None, previous: Snapshot | None = None,
            opener=urllib.request.urlopen) -> Snapshot:
    """One full poll. Raising here is how a failure keeps the old timestamp.

    The cluster is always read; authentik only when `AUTHENTIK_TOKEN` is set, and
    the CrowdSec LAPI only when `CROWDSEC_MACHINE_PASSWORD` is set. A token that
    is present but cannot be read raises, so both the previous counts and the
    success timestamp stay where they were — a failed read must never look like a
    quiet day.

    The two authentik windows are not symmetrical. The narrow one is what
    `AuthentikSignInFailures` reads, so it is read first and a failure there is
    fatal. The wide one is a report, and a day too large to walk must not take the
    narrow count down during the very burst that made it large: on failure it keeps
    its last value (or none) and the freshness stamp stops, which says "the
    24-hour view is stale" without pretending the 15-minute one is. On a first poll
    with nothing to carry, the wide failure is fatal like any other, because a
    partly-read stack has no measurement to publish.
    """
    now = now or datetime.now(timezone.utc)
    documents = fetch(INGRESS_ROUTE_URL).get("items") or []
    counted = posture(documents, public)
    pods = fetch(PODS_URL).get("items") or []
    token = os.environ.get("AUTHENTIK_TOKEN", "").strip()
    signins = None
    stamp = now.timestamp()
    if token:
        narrow_events = fetch_authentik(token, now, 15, opener=opener)
        narrow = count_outcomes(narrow_events)
        salt = os.environ.get("AUTHENTIK_ADDRESS_SALT", "").strip()
        sources = None
        if salt:
            counts, omitted = count_sources(narrow_events, salt)
            sources = Sources(counts, omitted)
        try:
            wide = count_outcomes(
                fetch_authentik(token, now, 24 * 60, cap=AUTHENTIK_WIDE_PAGE_CAP, opener=opener)
            )
        except Exception as error:  # noqa: BLE001 — reported, and the narrow count stands
            if previous is None or previous.signins is None:
                raise
            print(f"authentik 24h window not read, keeping its last value: {error}",
                  file=sys.stderr, flush=True)
            wide = previous.signins.last_24h
            stamp = previous.last_success
        signins = SignIns(narrow, wide, sources)
    crowdsec = None
    activity = None
    password = os.environ.get("CROWDSEC_MACHINE_PASSWORD", "").strip()
    if password:
        token = crowdsec_login(CROWDSEC_URL, CROWDSEC_MACHINE_ID, password, opener=opener)
        # `limit=0` is the LAPI's count-all: QueryAlertWithFilter counts the rows
        # and paginates internally (pkg/database/alerts.go), and `origin=CAPI`
        # sets `include_capi` itself. This is the same query `cscli decisions
        # list --origin CAPI` makes; only active decisions are wanted, so a
        # finished ban leaves this read on its next poll.
        alerts = crowdsec_get(
            CROWDSEC_URL,
            "/v1/alerts?origin=CAPI&has_active_decision=true&limit=0",
            token,
            opener=opener,
        )
        entries = allowlist_entries(
            # The list endpoint omits `items` unless it is asked for them
            # (`with_content=true`); measured on 2026-12-12, the answer was
            # `items: []` and the size read 0 against a list holding 8.
            crowdsec_get(
                CROWDSEC_URL,
                "/v1/allowlists?with_content=true",
                token,
                opener=opener,
            ),
            CROWDSEC_ALLOWLIST,
        )
        crowdsec = Crowdsec(
            guarded_decisions(alerts, entries, now), len(entries), CROWDSEC_ALLOWLIST
        )
        try:
            local_alerts = check_activity_cap(
                crowdsec_get(
                    CROWDSEC_URL,
                    "/v1/alerts?since=24h&include_capi=false"
                    f"&limit={CROWDSEC_ACTIVITY_CAP + 1}",
                    token,
                    opener=opener,
                ),
                "24h alerts",
            )
            active_alerts = check_activity_cap(
                crowdsec_get(
                    CROWDSEC_URL,
                    "/v1/alerts?include_capi=false&has_active_decision=true"
                    f"&limit={CROWDSEC_ACTIVITY_CAP + 1}",
                    token,
                    opener=opener,
                ),
                "active alerts",
            )
            activity = crowdsec_activity(local_alerts, active_alerts, geo_reader(), now)
        except ActivityCapError as error:
            # The wide authentik window's trade: a spray past the cap leaves the
            # detail view at its last value instead of blinding the posture and
            # CAPI guard on the day the dashboard matters most.
            if previous is not None and previous.activity is not None:
                activity = previous.activity
            print(f"crowdsec alert detail not read, keeping its last value: {error}",
                  file=sys.stderr, flush=True)
    return Snapshot(
        counted.routes, counted.ungated, counted.public, privileged(pods), stamp, signins,
        crowdsec, activity,
    )


FRESHNESS = [
    "# HELP homelab_security_exporter_last_success_timestamp_seconds Unix time of the last successful poll.",
    "# TYPE homelab_security_exporter_last_success_timestamp_seconds gauge",
]


def render(state: Snapshot) -> str:
    """The page, fifteen families at most, and one label that names nobody.

    Prometheus is open on the LAN, so nothing here names a visitor except
    `homelab_authentik_signins_15m_by_source`, whose `source` is a salted
    pseudonym. Before the first successful poll only the freshness family is
    published. A zero for `ungated_routes` or `privileged_workloads` is not
    "nothing found", it is "nothing read", and a security count must never carry
    that ambiguity: an operator who sees the numbers absent reaches for the
    freshness family, while one who sees a zero believes the cluster. Publishing
    only the timestamp also keeps `up == 1` from meaning anything it does not.

    The sign-in families follow the same rule one step further: they appear only
    when `signins` is set, which is only after a successful authentik read. With
    no token there is no read, so there is no family — never three zeros that
    would read as a quiet day. Once a window is read, a zero there is a measurement
    and all three of its outcomes are published. A window that was never read is
    absent, which is why `SignIns.last_24h` can be `None`.
    """
    if state.last_success <= 0:
        return "\n".join([*FRESHNESS, "homelab_security_exporter_last_success_timestamp_seconds 0", ""])
    lines = [
        "# HELP homelab_security_ingress_routes Live IngressRoute objects, whether or not they publish a host.",
        "# TYPE homelab_security_ingress_routes gauge",
        f"homelab_security_ingress_routes {state.routes}",
        "# HELP homelab_security_ungated_routes Live hosts with no LAN gate that are not on the allowlist.",
        "# TYPE homelab_security_ungated_routes gauge",
        f"homelab_security_ungated_routes {state.ungated}",
        "# HELP homelab_security_public_hosts Declared public hosts that are live.",
        "# TYPE homelab_security_public_hosts gauge",
        f"homelab_security_public_hosts {state.public}",
        "# HELP homelab_security_privileged_workloads Distinct Running controllers with a privileged container.",
        "# TYPE homelab_security_privileged_workloads gauge",
        f"homelab_security_privileged_workloads {state.privileged}",
    ]
    if state.signins is not None:
        for name, window, counts in (
            ("homelab_authentik_signins_15m", "the last 15 minutes", state.signins.last_15m),
            ("homelab_authentik_signins_24h", "the last 24 hours", state.signins.last_24h),
        ):
            # A window whose fetch was never completed is absent, never zero.
            if counts is None:
                continue
            lines += [
                f"# HELP {name} Sign-in attempts in {window}, by outcome.",
                f"# TYPE {name} gauge",
            ]
            for outcome in ("failure", "success", "other"):
                lines.append(f'{name}{{outcome="{outcome}"}} {counts[outcome]}')
        if state.signins.sources is not None:
            # One pair per source: the failure count and the success count that
            # the rule joins on the pseudonym. A source that has not succeeded
            # publishes `success 0`, which is a measurement and keeps the series
            # shape stable between polls.
            lines += [
                "# HELP homelab_authentik_signins_15m_by_source Sign-in outcomes in the last 15 minutes,"
                " per source (a salted pseudonym, never an address).",
                "# TYPE homelab_authentik_signins_15m_by_source gauge",
            ]
            for (source, outcome), count in sorted(state.signins.sources.counts.items()):
                lines.append(
                    f'homelab_authentik_signins_15m_by_source{{source="{source}",'
                    f'outcome="{outcome}"}} {count}'
                )
            lines += [
                "# HELP homelab_authentik_signins_by_source_omitted Repeatedly failing sources left off"
                " the page by the cap.",
                "# TYPE homelab_authentik_signins_by_source_omitted gauge",
                f"homelab_authentik_signins_by_source_omitted {state.signins.sources.omitted}",
            ]
    if state.crowdsec is not None:
        # Two numbers, and zero is a measurement in both: a successful read that
        # found no guarded ban, or no allowlist by that name. The list's absence
        # is the failure the rule exists for, so it must publish rather than
        # disappear.
        allowlist = (
            state.crowdsec.allowlist.replace("\\", "\\\\").replace('"', '\\"')
        )
        lines += [
            "# HELP homelab_crowdsec_capi_guarded_decisions Active CAPI decisions whose"
            " value overlaps an entry of the centralized allowlist.",
            "# TYPE homelab_crowdsec_capi_guarded_decisions gauge",
            f"homelab_crowdsec_capi_guarded_decisions {state.crowdsec.guarded}",
            "# HELP homelab_crowdsec_allowlist_items Entries in the centralized allowlist"
            " the CAPI guard reads; zero means the list is gone.",
            "# TYPE homelab_crowdsec_allowlist_items gauge",
            f'homelab_crowdsec_allowlist_items{{allowlist="{allowlist}"}}'
            f" {state.crowdsec.allowlist_items}",
        ]
    if state.activity is not None:
        # Bounded labels only: a scenario, an origin and an ISO country code. The
        # address and city travel in the JSON lines Loki holds, which is gated.
        # The two totals are the always-present zero on a quiet day; the keyed
        # families below cannot carry a bare zero.
        lines += [
            "# HELP homelab_crowdsec_local_decisions_active_total Active local decisions in the"
            " last read.",
            "# TYPE homelab_crowdsec_local_decisions_active_total gauge",
            f"homelab_crowdsec_local_decisions_active_total {sum(state.activity.active.values())}",
            "# HELP homelab_crowdsec_local_alerts_24h_total Local alerts in the last 24 hours in"
            " the last read.",
            "# TYPE homelab_crowdsec_local_alerts_24h_total gauge",
            f"homelab_crowdsec_local_alerts_24h_total {sum(state.activity.alerts_24h.values())}",
        ]
        if state.activity.active:
            lines += [
                "# HELP homelab_crowdsec_local_decisions_active Active local decisions by"
                " scenario, origin and source country.",
                "# TYPE homelab_crowdsec_local_decisions_active gauge",
            ]
            for (scenario, origin, country), count in sorted(state.activity.active.items()):
                lines.append(
                    "homelab_crowdsec_local_decisions_active"
                    f'{{scenario="{_escape_label(scenario)}",origin="{_escape_label(origin)}",'
                    f'country="{_escape_label(country)}"}} {count}'
                )
        if state.activity.alerts_24h:
            lines += [
                "# HELP homelab_crowdsec_local_alerts_24h Local alerts in the last 24 hours,"
                " by source country.",
                "# TYPE homelab_crowdsec_local_alerts_24h gauge",
            ]
            for country, count in sorted(state.activity.alerts_24h.items()):
                lines.append(
                    f'homelab_crowdsec_local_alerts_24h{{country="{_escape_label(country)}"}} '
                    f"{count}"
                )
    lines += [
        *FRESHNESS,
        f"homelab_security_exporter_last_success_timestamp_seconds {int(state.last_success)}",
        "",
    ]
    return "\n".join(lines)


# Zero is the honest first answer: nothing has been read yet, and a timestamp of
# 0 is what the silence rule is written to catch.
STATE = Snapshot(0, 0, 0, 0, 0.0)
LOCK = threading.Lock()
SEEN_ACTIVITY: set[str] = set()


def poll_forever(public: set[str], interval: int) -> None:
    """Refresh the snapshot on a timer, and never touch it on a failure."""
    global STATE, SEEN_ACTIVITY
    while True:
        with LOCK:
            previous = STATE
        try:
            fresh = measure(public, previous=previous)
        except Exception as error:  # noqa: BLE001 — a failed poll is logged, not fatal
            print(f"poll failed, keeping the last snapshot: {error}", file=sys.stderr, flush=True)
        else:
            with LOCK:
                STATE = fresh
            SEEN_ACTIVITY = log_activity(fresh.activity, SEEN_ACTIVITY)
        time.sleep(interval)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 — the name is the HTTP method
        path = self.path.split("?")[0]
        if path == "/healthz":
            # Ready only once something has actually been read: a pod that cannot
            # reach the API must not be a Ready endpoint serving stale zeros, and
            # an unready pod is absent from the service rather than plausible in it.
            with LOCK:
                ready = STATE.last_success > 0
            self.send_response(200 if ready else 503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path != "/metrics":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        with LOCK:
            body = render(STATE).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            # A scraper that gave up early is not worth a traceback in the log.
            pass

    def log_message(self, fmt, *args):  # noqa: A003
        return  # one line per scrape is noise nobody reads


def main() -> int:
    # One line, once, and not once a poll: the Application syncs before the
    # operator creates the token Secret, and that pod is healthy and posture-only
    # rather than crashing on a token that is not there yet.
    if not os.environ.get("AUTHENTIK_TOKEN", "").strip():
        print("AUTHENTIK_TOKEN is empty: sign-in counting is off until its Secret exists; "
              "posture only", file=sys.stderr, flush=True)
    elif not os.environ.get("AUTHENTIK_ADDRESS_SALT", "").strip():
        # One line, once. The aggregate windows still publish, so this is not an
        # outage: it is the per-source view — and the burst rule with it — that
        # stays absent until the key exists.
        print("AUTHENTIK_ADDRESS_SALT is empty: the per-source sign-in family is off until "
              "its Secret key exists", file=sys.stderr, flush=True)
    if not os.environ.get("CROWDSEC_MACHINE_PASSWORD", "").strip():
        # The CAPI guard's switch, and one line like the token's: no machine
        # credential means no CAPI family, never two zeros that would read as
        # "CAPI is not banning my LAN".
        print("CROWDSEC_MACHINE_PASSWORD is empty: the CAPI guard is off until its "
              "machine Secret exists", file=sys.stderr, flush=True)
    threading.Thread(target=poll_forever, args=(PUBLIC_HOSTS, INTERVAL), daemon=True).start()
    # Threaded so a slow scrape cannot hold the next one; the state is a single
    # immutable tuple behind a lock, so there is nothing else to coordinate.
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
