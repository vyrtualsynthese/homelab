"""Check that the two edge Pi-holes answer the same configuration, and that each
answers what the rendered file says.

rbp0 is the source of truth and rbp1 conforms: when the two disagree, rbp1 is
wrong. But the two agreeing is not enough: a setting changed in both panels, or a
restore that puts the same drift back, passes a panel-to-panel check while git
has never held it. So each panel is also compared with the rendered
`ansible/playbooks/templates/runners/pihole.settings`, and a setting that the
file does not declare is named as well.

Input is two panel snapshots, shaped `{"config": {...}, "lists": [...],
"domains": [...]}`, read from each panel's own API over HTTPS:

    GET /api/config?detailed=true   the settings tree, typed, with defaults
    GET /api/lists                  the blocklists, compared by address
    GET /api/domains                the allow and deny entries

Each run hands its session back with `DELETE /api/auth` before it exits: an app
password cannot use the address-keyed logout, and a seat it leaks is held for the
thirty minutes a session lasts.

Each connection trusts only that panel's own certificate, kept beside this file
in `pihole/`; see `CERTIFICATES` for why and how it is refreshed.

Output is one line per difference, with both values. Empty means clean.

    PIHOLE_RBP0_API_KEY=… PIHOLE_RBP1_API_KEY=… python3 hack/check_pihole_parity.py

Exit: 0 clean, 1 differences, 2 a panel could not be read.
"""

import json
import os
import pathlib
import ssl
import sys
import urllib.error
import urllib.request

HOSTS = {"rbp0": "192.168.1.22", "rbp1": "192.168.1.38"}

# Pi-hole serves a leaf from the ashulab internal CA, one per host, whose name
# (pihole-rbp0.kub.local) is not the address this check dials. Each host is
# pinned to its own leaf instead: the PEM beside this file is the only trust
# anchor its connection accepts, which says more than a name check, because a
# server without that key cannot complete the handshake. HTTP answers on the
# same address, and that is how the app password used to cross the LAN readable
# to any device on it; it is not an option here.
#
# Replacing a leaf changes the pin — a renewal, a reflash, or the change that
# moved Pi-hole off the pair it minted. The read then fails until the pin is
# refreshed, deliberately, since an unknown certificate is the one thing this
# must not accept silently. Re-export the pair and commit them:
#
#     for h in 192.168.1.22 192.168.1.38; do
#         echo | openssl s_client -connect "$h:443" 2>/dev/null | openssl x509
#     done
CERTIFICATES = {
    name: pathlib.Path(__file__).resolve().parent / "pihole" / f"{name}.pem"
    for name in HOSTS
}

# Pi-hole stores password hashes and session secrets inside the config tree. A
# hash that differs is not drift worth reporting, and printing one is worse.
SECRET_MARKERS = ("hash", "password", "totp", "sid", "pin")

# The one file the two hosts are rendered from. The panel-to-panel comparison
# passes a value both panels share, so the check has to read this too: a setting
# no line here declares is drift git cannot reproduce.
RENDERED_SETTINGS = (
    pathlib.Path(__file__).resolve().parents[1]
    / "ansible"
    / "playbooks"
    / "templates"
    / "runners"
    / "pihole.settings"
)


def is_leaf(node) -> bool:
    """A `/api/config?detailed=true` leaf carries its own fields, not children."""
    return isinstance(node, dict) and "value" in node and "type" in node


def leaves(node, prefix=""):
    """Every (path, leaf) pair of a detailed config tree."""
    if is_leaf(node):
        yield prefix, node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from leaves(value, f"{prefix}.{key}" if prefix else key)


def domain_rows(entries) -> list:
    """The `/api/domains` answer as a stable tuple per entry.

    `id`, `date_added` and `date_modified` differ by insert order, so they are
    left out; the entry is identified by what it denies or allows.
    """
    return sorted(
        (
            entry.get("type", ""),
            entry.get("kind", ""),
            entry.get("domain", ""),
            bool(entry.get("enabled", True)),
        )
        for entry in entries
        if entry.get("domain")
    )


def snapshot(config: dict, adlists: list, domains=()) -> dict:
    """The three API answers as one tree, keyed for comparison."""
    return {
        "config": config,
        "lists": sorted(
            entry.get("address", "") for entry in adlists if entry.get("address")
        ),
        "domains": domain_rows(domains),
    }


def flatten(node, prefix=""):
    """Every setting as a (path, value) pair, in either config shape."""
    if is_leaf(node):
        yield prefix, node["value"]
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from flatten(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(node, list):
        yield prefix, node
    else:
        yield prefix, node


def _domain_line(key: tuple, source: bool, value: bool) -> str:
    kind, domain_type, domain = key[1], key[0], key[2]
    holder = "rbp0" if source else "rbp1"
    other = "rbp1" if source else "rbp0"
    return f"domains: {domain_type} {kind} {domain}: {holder}={value} {other}=<missing>"


def diff_panels(source: dict, replica: dict) -> list[str]:
    """One readable line per setting that differs, source first."""
    left = dict(flatten(source.get("config", {})))
    right = dict(flatten(replica.get("config", {})))
    lines = []
    for key in sorted(set(left) | set(right)):
        if left.get(key) == right.get(key):
            continue
        if any(marker in key.lower() for marker in SECRET_MARKERS):
            lines.append(f"{key}: both set, contents not compared")
            continue
        lines.append(
            f"{key}: rbp0={json.dumps(left.get(key, '<missing>'))[:80]}"
            f" rbp1={json.dumps(right.get(key, '<missing>'))[:80]}"
        )

    for address in sorted(
        set(source.get("lists") or []) - set(replica.get("lists") or [])
    ):
        lines.append(f"lists: rbp0 has {address}, rbp1 does not")
    for address in sorted(
        set(replica.get("lists") or []) - set(source.get("lists") or [])
    ):
        lines.append(f"lists: rbp1 has {address}, rbp0 does not")

    left_domains = {
        (kind, domain_type, domain): enabled
        for kind, domain_type, domain, enabled in source.get("domains") or []
    }
    right_domains = {
        (kind, domain_type, domain): enabled
        for kind, domain_type, domain, enabled in replica.get("domains") or []
    }
    for key in sorted(set(left_domains) | set(right_domains)):
        if key not in right_domains:
            lines.append(_domain_line(key, True, left_domains[key]))
        elif key not in left_domains:
            lines.append(_domain_line(key, False, right_domains[key]))
        elif left_domains[key] != right_domains[key]:
            lines.append(
                f"domains: {key[1]} {key[0]} {key[2]}: rbp0 enabled={left_domains[key]}"
                f" rbp1 enabled={right_domains[key]}"
            )
    return lines


def count_settings(snapshot: dict) -> int:
    """How many setting leaves the snapshot holds.

    `flatten` yields (key, value) pairs, and a value can be a list, so the pairs
    go into a dict: a set of them would raise on the first list it met.
    """
    return len(dict(flatten(snapshot.get("config", {}))))


def read_rendered_settings(path=RENDERED_SETTINGS) -> dict:
    """The `FTLCONF_` lines of the rendered file, keyed without the prefix.

    `TZ` and the comments are not settings the panel's config tree holds: the
    timezone is read from the container environment and never from `/api/config`.
    """
    rendered = {}
    for line in pathlib.Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.startswith("FTLCONF_"):
            rendered[key[len("FTLCONF_"):]] = value
    return rendered


def _resolve(node, remaining: str, prefix: str):
    """The (path, leaf) a name addresses, or (None, None).

    Config keys hold underscores themselves (`misc.etc_dnsmasq_d`), so the name
    is matched key by key from the root, longest first, rather than split on `_`.
    """
    if is_leaf(node):
        return (prefix, node) if not remaining else (None, None)
    if not isinstance(node, dict) or not remaining:
        return None, None
    for key in sorted(node, key=len, reverse=True):
        lowered = key.lower()
        child_prefix = f"{prefix}.{key}" if prefix else key
        if remaining == lowered and is_leaf(node[key]):
            return child_prefix, node[key]
        if remaining.startswith(lowered + "_"):
            path, leaf = _resolve(node[key], remaining[len(key) + 1 :], child_prefix)
            if leaf is not None:
                return path, leaf
    return None, None


def cast(raw: str, leaf: dict):
    """The rendered string as the type this leaf holds."""
    kind = leaf.get("type", "")
    if kind == "boolean":
        if raw.lower() not in ("true", "false"):
            raise ValueError(f"not a boolean: {raw!r}")
        return raw.lower() == "true"
    if "integer" in kind:
        return int(raw)
    if kind == "string array":
        return [item for item in raw.split(";") if item]
    return raw


def diff_rendered(snapshot: dict, rendered: dict) -> list[str]:
    """One line per setting the panel and the rendered file disagree on.

    Four findings: a value that differs, a rendered name that addresses no
    setting (a v5 leftover, silently dead), a rendered line the panel is not
    running with yet — the environment is baked into the container when compose
    creates it, and only `hosts-pi.sh setup` both rewrites `pihole.settings` and
    recreates the container, so a restart or a reboot keeps the old one — and a
    setting the panel carries that no rendered line declares, which is how a
    value both panels share passes a panel-to-panel check while git has never
    held it.
    """
    tree = snapshot.get("config", {})
    declared = set()
    lines = []
    for env_key in sorted(rendered):
        if any(marker in env_key.lower() for marker in SECRET_MARKERS):
            continue
        path, leaf = _resolve(tree, env_key.lower(), "")
        if leaf is None:
            lines.append(
                f"FTLCONF_{env_key}: no key in the panel's config tree,"
                " so this rendered line sets nothing"
            )
            continue
        declared.add(path)
        if not leaf.get("flags", {}).get("env_var", True):
            lines.append(
                f"{path}: rendered as FTLCONF_{env_key}, but the panel is not"
                " running with it — the environment is fixed when the"
                " container is created, so it applies at the next `setup` on"
                " this host"
            )
        try:
            expected = cast(rendered[env_key], leaf)
        except (TypeError, ValueError):
            lines.append(
                f"{path}: rendered value {json.dumps(rendered[env_key])[:80]}"
                f" is not a {leaf.get('type')}"
            )
            continue
        if expected != leaf.get("value"):
            lines.append(
                f"{path}: rendered={json.dumps(expected)[:80]}"
                f" panel={json.dumps(leaf.get('value'))[:80]}"
            )
    for path, leaf in leaves(tree):
        if path in declared:
            continue
        if any(marker in path.lower() for marker in SECRET_MARKERS):
            continue
        if leaf.get("modified"):
            lines.append(
                f"{path}: panel={json.dumps(leaf.get('value'))[:80]}"
                f" (default {json.dumps(leaf.get('default'))[:40]}) is set,"
                " and no rendered line declares it"
            )
    return lines


def _context(host: str) -> ssl.SSLContext:
    """A TLS context that trusts the panel's pinned leaf, and nothing else."""
    try:
        context = ssl.create_default_context(cafile=str(CERTIFICATES[host]))
    except OSError as error:
        raise RuntimeError(f"{host}: cannot read its pinned certificate: {error}") from error
    # A leaf signed by a root that is not in the store is a trust anchor only
    # under the partial-chain rule, and it carries a name this check does not
    # dial: the certificate itself is the pin.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.check_hostname = False
    return context


def _call(
    base: str, method: str, path: str, body=None, sid=None, *, context: ssl.SSLContext
):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if sid:
        request.add_header("X-FTL-SID", sid)
    with urllib.request.urlopen(request, timeout=15, context=context) as answer:
        return json.loads(answer.read() or b"{}")


def close_session(name: str, base: str, sid: str, *, context: ssl.SSLContext) -> None:
    """Hand the panel its seat back.

    `DELETE /api/auth` with the session id answers 204. The address-keyed form,
    `/api/auth/session/{sid}`, answers 403 to a session an app password opened —
    the call this check used to make, which leaked a seat per run and left the
    third run in half an hour answering `api_seats_exceeded`.

    A refused logout still costs a seat, so it is printed rather than swallowed:
    the read already succeeded, and a warning is the one sign that the panel is
    not releasing them. The catch is wide on purpose — a reset connection or a
    body that is not JSON would otherwise escape through the `finally` and hide
    the read error it interrupted, with the seat left behind either way.
    """
    try:
        _call(base, "DELETE", "/api/auth", sid=sid, context=context)
    except (OSError, ValueError) as error:
        print(f"{name}: could not close its API session: {error}", file=sys.stderr)


def read_panel(name: str, api_key: str) -> dict:
    base = f"https://{HOSTS[name]}"
    context = _context(name)
    session = _call(base, "POST", "/api/auth", {"password": api_key}, context=context)
    sid = (session.get("session") or {}).get("sid")
    if not sid:
        raise RuntimeError(f"{name}: the API key did not authenticate")
    try:
        # `detailed=true` carries each setting's type, value, default and
        # `modified`, which is what lets the check compare types and name a
        # setting the rendered file never declares.
        config = _call(
            base, "GET", "/api/config?detailed=true", sid=sid, context=context
        ).get("config", {})
        adlists = _call(base, "GET", "/api/lists", sid=sid, context=context).get(
            "lists", []
        )
        domains = _call(base, "GET", "/api/domains", sid=sid, context=context).get(
            "domains", []
        )
    finally:
        # A panel keeps 16 sessions by default and answers 429 when they run out.
        close_session(name, base, sid, context=context)
    return snapshot(config, adlists, domains)


def main() -> int:
    keys = {}
    for name in HOSTS:
        key = os.environ.get(f"PIHOLE_{name.upper()}_API_KEY", "").strip()
        if not key:
            print(f"missing PIHOLE_{name.upper()}_API_KEY in the environment", file=sys.stderr)
            return 2
        keys[name] = key
    try:
        source = read_panel("rbp0", keys["rbp0"])
        replica = read_panel("rbp1", keys["rbp1"])
    except (urllib.error.URLError, RuntimeError, TimeoutError) as error:
        print(f"could not read a panel: {error}", file=sys.stderr)
        return 2

    rendered = read_rendered_settings()
    per_setting = {}
    for name, panel in (("rbp0", source), ("rbp1", replica)):
        for line in diff_rendered(panel, rendered):
            per_setting.setdefault(line, []).append(name)
    differences = [
        f"{' and '.join(names)} vs rendered file: {line}"
        for line, names in per_setting.items()
    ]
    differences += diff_panels(source, replica)
    if not differences:
        print(
            f"result: OK ({count_settings(source)} settings and"
            f" {len(source['domains'])} domains agree with the rendered file,"
            " and both blocklist sets agree)"
        )
        return 0
    print(f"{len(differences)} difference(s):")
    for line in differences:
        print(f"  {line}")
    print("result: FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
