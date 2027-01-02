"""Check that every non-public route is gated to the LAN.

The internet reaches every Traefik route by hostname: the router forwards 80 and
443 to the cluster, and `*.kub.home.ashudev.com` resolves to the public address.
The only thing that keeps an internal app internal is the `lan-only` middleware,
so a route that forgets it is a door left open.

Layer 4 is the other half: a TCP or UDP route carries no HTTP, and `lan-only` is
an HTTP middleware, so such a route cannot be gated at all. The ports the house
router forwards are the gate there, and the four routes on them are named by
entry point in `PUBLIC_L4_ENTRY_POINTS`; anything else on a layer-4 router is a
violation rather than a pass.

Input is a list of parsed YAML documents (from `helm template`, or read from a
file). Output is a list of human-readable violations; empty means clean.
"""

import re

PUBLIC_HOSTS = frozenset(
    {
        "plex.kub.home.ashudev.com",
        "seerr.kub.home.ashudev.com",
        "ashuvidz.com",
        # Its `www` is the same redirect pair as `ashudev.com`'s: a router of its
        # own so Traefik requests a certificate for the name, and then a 301.
        "www.ashuvidz.com",
        # The operator's own site and its redirect: both are meant to answer the
        # internet, so the gate cannot be the LAN. The `www` name has its own
        # router only so Traefik requests a certificate for it.
        "ashudev.com",
        "www.ashudev.com",
        # The start page, gated by `authentik-forwardauth` rather than lan-only:
        # it is meant to answer the internet, so the gate must not be the LAN.
        "dashy.ashudev.com",
        # The sign-in page of the gate above. It has to answer the same internet
        # the dashboard does, or a public page behind the gate cannot be opened.
        "authentik.kub.home.ashudev.com",
        # FileBrowser: the app signs in through authentik, and the normal share
        # links it mints are opened by people with no account.
        "filebrowser.kub.home.ashudev.com",
    }
)

GATE = "kube-system-lan-only@kubernetescrd"
GATE_NAME = "lan-only"
GATE_NAMESPACE = "kube-system"
MIDDLEWARE_ANNOTATION = "traefik.ingress.kubernetes.io/router.middlewares"

# TCP and UDP routers. `lan-only` is an HTTP `Middleware`, so there is no way to
# put it on one of these; what keeps them closed is the house router not
# forwarding their ports.
#
# The values are the two sets the checker and the routes page both count, and
# `route_kind` is the one place a document is assigned to one of them.
ROUTE_KINDS = {"IngressRoute": "http", "IngressRouteTCP": "l4", "IngressRouteUDP": "l4"}

# The entry points the house router does forward, and which therefore answer the
# internet on purpose: `mc` is Minecraft on 25565/TCP, `sttcp`/`studp` are
# Syncthing's transfer port 22000 (TCP and UDP) and `stdiscovery` its local
# discovery on 21027/UDP (docs/how-it-works/network.md). The entry point is the
# identity used here because it is the one that is stable: an object's name
# follows its Helm release, and a rendered manifest carries no namespace.
PUBLIC_L4_ENTRY_POINTS = frozenset({"mc", "sttcp", "studp", "stdiscovery"})

HOST_RE = re.compile(r"Host\(`([^`]+)`\)")


def route_kind(doc):
    """Dispatch one parsed document: `"http"`, `"l4"`, or `None`.

    A route is counted exactly when this function routes it to a checker, so the
    count cannot include an object the check never reads. A Traefik route kind under
    another apiVersion is a violation of its own, not silence.
    """
    kind = doc.get("kind")
    if kind not in ROUTE_KINDS:
        return None
    if not str(doc.get("apiVersion") or "").startswith("traefik."):
        return None
    return ROUTE_KINDS[kind]


def route_counts(documents):
    """(HTTP routes, layer-4 routes) over parsed documents, by `route_kind`."""
    kinds = [route_kind(doc) for doc in documents if isinstance(doc, dict)]
    return kinds.count("http"), kinds.count("l4")


def _where(doc):
    metadata = doc.get("metadata") or {}
    kind = doc.get("kind", "object")
    namespace = metadata.get("namespace", "-")
    name = metadata.get("name", "-")
    return f"{kind} {namespace}/{name}"


def _route_has_gate(route):
    for middleware in route.get("middlewares") or []:
        if isinstance(middleware, str):
            name, namespace = middleware, None
        elif isinstance(middleware, dict):
            name, namespace = middleware.get("name"), middleware.get("namespace")
        else:
            continue
        if name == GATE:
            return True
        if name == GATE_NAME and namespace == GATE_NAMESPACE:
            return True
    return False


def _check_route(where, match, gated, violations):
    hosts = HOST_RE.findall(match or "")
    if not hosts:
        if not gated:
            violations.append(f"{where}: (no Host matcher): missing {GATE}")
        return
    # Evaluate every host on its own: a route can name a public host and an internal
    # one in the same matcher, and the internal one must still be gated.
    for host in hosts:
        if host in PUBLIC_HOSTS:
            if gated:
                violations.append(f"{where}: {host}: public host gated, it would become unreachable")
        elif not gated:
            violations.append(f"{where}: {host}: missing {GATE}")


def _check_ingress_route(doc, violations):
    where = _where(doc)
    for route in (doc.get("spec") or {}).get("routes") or []:
        _check_route(where, route.get("match"), _route_has_gate(route), violations)


def _check_l4_route(doc, violations):
    """A TCP or UDP router passes only by decision, never by silence.

    There is no middleware to look for: `lan-only` is HTTP, and Traefik binds a
    layer-4 router straight to the port. So the entry point is what decides, and
    only the forwarded ones are allowed.
    """
    where = _where(doc)
    declared = (doc.get("spec") or {}).get("entryPoints") or []
    if isinstance(declared, str):
        # A string where the CRD wants a list would report one entry point per
        # character, which reads like a bug in this check rather than in the chart.
        declared = [declared]
    entry_points = [name for name in declared if name]
    if not entry_points:
        # Traefik binds a router with no entry points to every one of them, which is
        # how a layer-4 route reaches the forwarded ports without naming one.
        violations.append(
            f"{where}: no entryPoints: a TCP/UDP route with none answers on every entry "
            f"point, including the forwarded ones; name one"
        )
        return
    undeclared = [name for name in entry_points if name not in PUBLIC_L4_ENTRY_POINTS]
    if undeclared:
        violations.append(
            f"{where}: entryPoints {', '.join(undeclared)}: a TCP/UDP route cannot carry "
            f"{GATE}, because it is an HTTP middleware; move it off that entry point, or add "
            f"the entry point to PUBLIC_L4_ENTRY_POINTS if the router forwards its port"
        )


def _check_core_ingress(doc, violations):
    where = _where(doc)
    annotations = (doc.get("metadata") or {}).get("annotations") or {}
    middlewares = [item.strip() for item in (annotations.get(MIDDLEWARE_ANNOTATION) or "").split(",")]
    gated = GATE in middlewares
    for rule in (doc.get("spec") or {}).get("rules") or []:
        _check_route(where, f"Host(`{rule.get('host')}`)" if rule.get("host") else "", gated, violations)


def _dashboard_is_gated(values):
    dashboard = ((values.get("ingressRoute") or {}).get("dashboard") or {})
    return any(
        middleware.get("name") == GATE_NAME and middleware.get("namespace") == GATE_NAMESPACE
        for middleware in dashboard.get("middlewares") or []
        if isinstance(middleware, dict)
    )


def _check_dashboard_values(values, where, violations):
    if not _dashboard_is_gated(values):
        violations.append(f"{where}: traefik dashboard route: missing {GATE}")


def _values_with_a_dashboard(node):
    """Every mapping in a values tree that declares a dashboard route the chart will render.

    The upstream Traefik chart renders its dashboard route from values, so a values file is a route
    declaration with no `kind` to dispatch on. A wrapper chart hands those values to the upstream
    chart under the chart's own name, which puts the block one level down rather than at the top:
    that is why this walks the tree instead of reading one key. A block with `enabled` off (the
    chart's own default) renders nothing, so it declares no route and needs no gate.
    """
    if isinstance(node, dict):
        dashboard = (node.get("ingressRoute") or {}).get("dashboard")
        if isinstance(dashboard, dict) and dashboard.get("enabled") is True:
            yield node
        for value in node.values():
            yield from _values_with_a_dashboard(value)
    elif isinstance(node, list):
        for item in node:
            yield from _values_with_a_dashboard(item)


def _check_helm_chart_config(doc, violations):
    where = _where(doc)
    values = (doc.get("spec") or {}).get("valuesContent") or ""
    try:
        parsed = __import__("yaml").safe_load(values)
    except Exception:
        parsed = None
    if isinstance(parsed, dict):
        _check_dashboard_values(parsed, where, violations)
        return
    # Older HelmChartConfig files carried a mis-indented key the Helm controller
    # tolerated and PyYAML does not; the gate is still checkable as text.
    if f"name: {GATE_NAME}" not in values:
        violations.append(f"{where}: traefik dashboard route: missing {GATE}")


def _check_gate_middleware(doc, violations):
    if (doc.get("metadata") or {}).get("name") != GATE_NAME:
        return
    spec = doc.get("spec") or {}
    if "ipWhiteList" in spec:
        violations.append(
            f"{_where(doc)}: ipWhiteList is the pre-2.11 name; use ipAllowList "
            "(2.11 and the chart 27 CRDs accept it, v3 drops the old one)"
        )
    allow = spec["ipAllowList"] if "ipAllowList" in spec else spec.get("ipWhiteList")
    ranges = (allow or {}).get("sourceRange") or []
    ranges = [item for item in ranges if item]
    if len(ranges) < 2:
        violations.append(
            f"{_where(doc)}: sourceRange must hold the LAN and WireGuard ranges "
            f"(found {len(ranges)}); an empty range allows everyone"
        )


def check_documents(docs):
    violations = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        api_version = doc.get("apiVersion", "")
        kind = doc.get("kind")
        dispatched = route_kind(doc)
        if dispatched == "http":
            _check_ingress_route(doc, violations)
        elif dispatched == "l4":
            _check_l4_route(doc, violations)
        elif kind in ROUTE_KINDS:
            # A kind-only reader counts this and this reader never sees it, which hid
            # the object behind a coverage number. The wrong group is the defect.
            violations.append(
                f"{_where(doc)}: {kind} carries apiVersion {api_version!r}, which is not a "
                "traefik.* group; no checker reads it, so it does not count as coverage"
            )
        elif kind == "Ingress" and api_version.startswith("networking.k8s.io/"):
            _check_core_ingress(doc, violations)
        elif kind == "Middleware" and api_version.startswith("traefik."):
            _check_gate_middleware(doc, violations)
        elif kind == "HelmChartConfig":
            _check_helm_chart_config(doc, violations)
        else:
            # The Traefik chart's own values: it declares the dashboard IngressRoute under
            # `ingressRoute.dashboard`, which other charts do not have (their `ingressRoute` key is
            # their own route's settings). A wrapper puts that block under the chart's name.
            for values in _values_with_a_dashboard(doc):
                _check_dashboard_values(values, _where(doc), violations)
    return violations


def _load_documents(paths):
    import sys

    import yaml

    documents = []
    for path in paths:
        stream = sys.stdin if path == "-" else open(path, encoding="utf-8")
        try:
            documents.extend(
                doc for doc in yaml.safe_load_all(stream) if isinstance(doc, dict)
            )
        finally:
            if path != "-":
                stream.close()
    return documents


def main(argv):
    import sys

    mode = "check"
    if argv and argv[0] in ("--counts", "--report"):
        mode = argv[0][2:]
        argv = argv[1:]
    values_path = None
    if mode == "report" and len(argv) >= 2 and argv[0] == "--values":
        values_path = argv[1]
        argv = argv[2:]
    if not argv:
        print(
            "usage: check_exposure.py [--counts|--report [--values <file>]] "
            "<file> [<file>...]  ('-' reads stdin)",
            file=sys.stderr,
        )
        return 2
    documents = _load_documents(argv)
    if mode == "counts":
        http, l4 = route_counts(documents)
        print(f"{http} {l4}")
        return 0
    violations = check_documents(documents)
    if mode == "report":
        http, l4 = route_counts(documents)
        print(f"{http} {l4}")
        for violation in violations:
            print(violation)
        if values_path is not None:
            values_violations = check_documents(_load_documents([values_path]))
            for violation in values_violations:
                print(f"values.yaml: {violation}")
            violations.extend(values_violations)
        return 1 if violations else 0
    for violation in violations:
        print(violation)
    return 1 if violations else 0


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))
