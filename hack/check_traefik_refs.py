"""Check that every Traefik Middleware and TLSOption named by a route exists in the repo.

Charts and hand-applied routes refer to objects in `kube-system` with the
`kube-system-<name>@kubernetescrd` form, or with a plain `name` and
`namespace: kube-system`. Some of those objects are rendered by the
`traefik-gate` chart; the rest are applied by hand from
`cluster/infrastructure/traefik/`. A renamed or deleted object leaves a route
pointing at nothing, and no other local check notices.

The checker renders every chart through `hack/route_inventory.py`, reads the
hand-applied manifests under `cluster/infrastructure/` (excluding the
historical snapshot), and compares every reference to a `Middleware` or
`TLSOption` definition in namespace `kube-system`. A raw manifest with no
namespace counts as `kube-system` when it lives under
`cluster/infrastructure/traefik/`, which is where those objects are applied;
the existing test for `middleware/` still requires the field in the files.

    hack/check-traefik-refs.sh                  # every chart and raw manifest
    hack/check-traefik-refs.sh --only sonarr    # charts whose path contains the string
    hack/check-traefik-refs.sh --self-test      # the checker's unit tests

Exit: 0 clean, 1 a reference has no definition, 2 a chart could not be rendered.
"""

import argparse
import pathlib
import sys

import yaml

import route_inventory

ROOT = pathlib.Path(__file__).resolve().parents[1]

TARGET_NAMESPACE = "kube-system"
DEFINITION_KINDS = ("Middleware", "TLSOption")
ROUTE_KINDS = ("IngressRoute", "IngressRouteTCP", "IngressRouteUDP")
CROSS_NAMESPACE_SUFFIX = "@kubernetescrd"
MIDDLEWARES_ANNOTATION = "traefik.ingress.kubernetes.io/router.middlewares"
RAW_TRAEFIK_PREFIX = "cluster/infrastructure/traefik/"


def collect_definitions(documents, default_namespace="default"):
    """The `(kind, namespace, name)` triples defined by these documents."""
    definitions = set()
    for document in documents:
        if not isinstance(document, dict):
            continue
        kind = document.get("kind")
        if kind not in DEFINITION_KINDS:
            continue
        metadata = document.get("metadata") or {}
        name = metadata.get("name")
        if not name:
            continue
        namespace = metadata.get("namespace") or default_namespace or "default"
        definitions.add((kind, namespace, name))
    return definitions


def _split_cross_namespace(name):
    """`(kube-system, target)` for a kube-system `@kubernetescrd` name, else None."""
    if not isinstance(name, str) or not name.endswith(CROSS_NAMESPACE_SUFFIX):
        return None
    prefix = TARGET_NAMESPACE + "-"
    if not name.startswith(prefix):
        return None
    target = name[len(prefix) : -len(CROSS_NAMESPACE_SUFFIX)]
    if not target:
        return None
    return TARGET_NAMESPACE, target


def references(document, default_namespace="default"):
    """Yield `(namespace, target, kind, shown, owner)` for each kube-system reference."""
    if not isinstance(document, dict):
        return
    metadata = document.get("metadata") or {}
    owner = f"{document.get('kind')}/{metadata.get('name') or '<unnamed>'}"
    document_namespace = metadata.get("namespace") or default_namespace or "default"

    annotations = metadata.get("annotations") or {}
    annotation = annotations.get(MIDDLEWARES_ANNOTATION)
    if isinstance(annotation, str):
        for raw in annotation.split(","):
            shown = raw.strip()
            split = _split_cross_namespace(shown)
            if split:
                yield split[0], split[1], "Middleware", shown, owner

    if document.get("kind") not in ROUTE_KINDS:
        return
    spec = document.get("spec") or {}
    for rule in spec.get("routes") or []:
        if not isinstance(rule, dict):
            continue
        for entry in rule.get("middlewares") or []:
            if isinstance(entry, str):
                entry = {"name": entry}
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not isinstance(name, str) or not name:
                continue
            if "@" in name:
                split = _split_cross_namespace(name)
                if split:
                    yield split[0], split[1], "Middleware", name, owner
                continue
            namespace = entry.get("namespace") or document_namespace
            if namespace == TARGET_NAMESPACE:
                yield namespace, name, "Middleware", f"{namespace}/{name}", owner

    options = ((spec.get("tls") or {}).get("options")) or {}
    if not isinstance(options, dict):
        return
    name = options.get("name")
    if not isinstance(name, str) or not name:
        return
    if "@" in name:
        split = _split_cross_namespace(name)
        if split:
            yield split[0], split[1], "TLSOption", name, owner
        return
    namespace = options.get("namespace") or document_namespace
    if namespace == TARGET_NAMESPACE:
        yield namespace, name, "TLSOption", f"{namespace}/{name}", owner


def validate(documents, definitions, source="<chart>", default_namespace="default"):
    """Every kube-system reference that has no matching definition, one line each."""
    findings = []
    seen = set()
    for document in documents:
        if not isinstance(document, dict):
            continue
        for namespace, target, kind, shown, owner in references(
            document, default_namespace=default_namespace
        ):
            if (kind, namespace, target) in definitions:
                continue
            finding = (
                f"{source}: {owner}: {kind} `{target}` in namespace `{namespace}` "
                f"is referenced as `{shown}` but no {kind} is defined in the repository"
            )
            if finding not in seen:
                seen.add(finding)
                findings.append(finding)
    return sorted(findings)


def _raw_files(root):
    infrastructure = root / "cluster" / "infrastructure"
    if not infrastructure.is_dir():
        return
    for suffix in ("*.yaml", "*.yml"):
        for path in sorted(infrastructure.rglob(suffix)):
            if "snapshot" in path.relative_to(infrastructure).parts:
                continue
            yield path


def _load_documents(path):
    return [
        document
        for document in yaml.safe_load_all(path.read_text(encoding="utf-8"))
        if document is not None
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="directory to find charts under")
    parser.add_argument("--only", default="", help="only check sources whose path contains this string")
    parser.add_argument("--helm", default=None, help="helm binary (default: $HELM or helm)")
    arguments = parser.parse_args(argv)

    root = pathlib.Path(arguments.root)
    findings = []
    checked = 0
    unbuilt = 0
    definitions = set()
    charts = []
    raw = []

    for chart_yaml in sorted(root.glob("cluster/helm/**/Chart.yaml")):
        chart_dir = chart_yaml.parent
        rel = str(chart_dir.relative_to(root))
        try:
            documents = [
                document
                for document in yaml.safe_load_all(
                    route_inventory.render_chart(chart_dir, helm=arguments.helm)
                )
                if document is not None
            ]
        except route_inventory.RenderError as error:
            print(f"SKIP {rel}: {error}")
            unbuilt = 1
            continue
        definitions |= collect_definitions(documents, default_namespace="default")
        charts.append((rel, documents))

    for path in _raw_files(root):
        rel = str(path.relative_to(root))
        default_namespace = (
            "kube-system" if rel.startswith(RAW_TRAEFIK_PREFIX) else "default"
        )
        try:
            documents = _load_documents(path)
        except yaml.YAMLError as error:
            print(f"FAIL {rel}: the YAML could not be read: {error}")
            findings.append(f"{rel}: the YAML could not be read")
            continue
        definitions |= collect_definitions(documents, default_namespace=default_namespace)
        raw.append((rel, documents, default_namespace))

    for rel, documents in charts:
        if arguments.only and arguments.only not in rel:
            continue
        checked += 1
        found = validate(documents, definitions, source=rel, default_namespace="default")
        if found:
            for finding in found:
                print(f"FAIL {finding}")
            findings.extend(found)
        else:
            print(f"{rel}  ok")

    if not arguments.only or arguments.only in "cluster/infrastructure":
        raw_findings = []
        for rel, documents, default_namespace in raw:
            raw_findings.extend(
                validate(
                    documents,
                    definitions,
                    source=rel,
                    default_namespace=default_namespace,
                )
            )
        checked += 1
        if raw_findings:
            for finding in raw_findings:
                print(f"FAIL {finding}")
            findings.extend(raw_findings)
        else:
            print("cluster/infrastructure  ok")

    print(f"checked: {checked} source(s), {len(definitions)} definition(s)")
    if unbuilt:
        print("result: INCOMPLETE (a chart could not be rendered)")
        return 2
    if findings:
        print("result: FAIL")
        return 1
    print("result: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
