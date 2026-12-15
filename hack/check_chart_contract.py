"""Check the chart contract's label and readiness rules on the rendered manifests.

Requirements 9 and 13 of `docs/charts/README.md`:

- every object the chart owns carries the standard `app.kubernetes.io/name` and
  `app.kubernetes.io/instance` labels, and so does every pod template;
- on a long-running workload, a container with a liveness probe also has a
  readiness probe, and it does not ask the same endpoint.

Templates owned by the chart are those whose Helm `# Source:` path starts with
`<chart-name>/templates/`; objects rendered by a pinned dependency chart are
upstream's and are left to it. Helm `test` hooks are skipped, as in
`check_pod_labels.py`. Batch workloads (`Job`, `CronJob`) take the documented
batch exception.

Requirement 13 allows sharing liveness's endpoint when the app has no dependency
that can fail while its process stays up. A chart with such an exception records
it in its README on a line with a non-empty reason:

    <!-- chart-contract: readiness exempt — <reason> -->

    hack/check-chart-contract.sh                   # every chart
    hack/check-chart-contract.sh --only dashy      # charts whose path contains the string
    hack/check-chart-contract.sh --self-test       # the checker's unit tests

Exit: 0 clean, 1 violations, 2 a chart could not be rendered.
"""

import argparse
import pathlib
import re
import sys

import yaml

import route_inventory
from check_pod_labels import is_test_hook, pod_templates

ROOT = pathlib.Path(__file__).resolve().parents[1]

STANDARD_LABELS = (
    "app.kubernetes.io/name",
    "app.kubernetes.io/instance",
)

LONG_RUNNING_KINDS = {
    "Pod",
    "ReplicationController",
    "Deployment",
    "StatefulSet",
    "DaemonSet",
    "ReplicaSet",
}

HANDLER_KEYS = ("httpGet", "tcpSocket", "exec", "grpc")

EXEMPTION_RE = re.compile(
    r"<!--\s*chart-contract:\s*readiness exempt\s*[—-]\s*([^\n]*?\S)\s*-->"
)


def parse_documents(manifest):
    """`(source_path, document)` for every rendered YAML document."""
    parsed = []
    for part in re.split(r"^---\s*$", manifest, flags=re.MULTILINE):
        if not part.strip():
            continue
        source = ""
        match = re.search(r"^# Source:\s*(.+?)\s*$", part, flags=re.MULTILINE)
        if match:
            source = match.group(1)
        try:
            document = yaml.safe_load(part)
        except yaml.YAMLError:
            continue
        if isinstance(document, dict):
            parsed.append((source, document))
    return parsed


def owned_documents(documents, name):
    """Only the documents rendered from the repository chart's own templates."""
    prefix = f"{name}/templates/"
    return [(source, document) for source, document in documents if source.startswith(prefix)]


def chart_name(chart_dir):
    """The chart's `name`, as Helm uses it in `# Source:` paths."""
    chart_yaml = pathlib.Path(chart_dir) / "Chart.yaml"
    data = yaml.safe_load(chart_yaml.read_text(encoding="utf-8")) or {}
    return str(data.get("name") or pathlib.Path(chart_dir).name)


def _missing_labels(labels):
    if not isinstance(labels, dict):
        return list(STANDARD_LABELS)
    return [key for key in STANDARD_LABELS if not str(labels.get(key) or "").strip()]


def _name_of(document):
    return (document.get("metadata") or {}).get("name") or "<unnamed>"


def validate_labels(documents, chart="<chart>"):
    """Every owned object and pod template carries the standard labels."""
    findings = []
    for _source, document in documents:
        if is_test_hook(document):
            continue
        kind = document.get("kind") or "<unknown>"
        name = _name_of(document)
        missing = _missing_labels((document.get("metadata") or {}).get("labels"))
        if missing:
            findings.append(
                f"{chart}: {kind}/{name}: metadata.labels lacks standard label(s): "
                + ", ".join(missing)
            )
        for pod_kind, pod_name, template, is_pod in pod_templates([document]):
            if is_pod:
                continue
            labels = (template.get("metadata") or {}).get("labels")
            missing = _missing_labels(labels)
            if missing:
                findings.append(
                    f"{chart}: {pod_kind}/{pod_name} pod template labels lacks standard label(s): "
                    + ", ".join(missing)
                )
    return findings


def probe_handler(probe):
    """The fields that decide which endpoint/handler a probe asks."""
    if not isinstance(probe, dict):
        return None
    for key in HANDLER_KEYS:
        if key not in probe:
            continue
        value = probe.get(key) or {}
        if not isinstance(value, dict):
            return (key,)
        if key == "httpGet":
            return (key, value.get("path"), value.get("port"), value.get("host"))
        if key == "tcpSocket":
            return (key, value.get("port"), value.get("host"))
        if key == "exec":
            return (key, tuple(value.get("command") or ()))
        return (key, value.get("port"), value.get("service"))
    return None


def _describe_handler(handler):
    if not handler:
        return "unknown"
    key = handler[0]
    if key == "httpGet":
        return f"{key} {handler[1]} on {handler[2]}"
    if key in ("tcpSocket", "grpc"):
        return f"{key} on {handler[1]}"
    if key == "exec":
        return f"exec {' '.join(handler[1])}".strip()
    return key


def validate_readiness(documents, chart="<chart>"):
    """Readiness probes exist and do not duplicate liveness on long-running workloads."""
    findings = []
    for _source, document in documents:
        if is_test_hook(document):
            continue
        for kind, workload_name, template, _is_pod in pod_templates([document]):
            if kind not in LONG_RUNNING_KINDS:
                continue
            spec = template.get("spec") or {}
            for container in spec.get("containers") or []:
                liveness = container.get("livenessProbe")
                readiness = container.get("readinessProbe")
                if not liveness:
                    continue
                where = f"{chart}: {kind}/{workload_name} container {container.get('name', '<unnamed>')}"
                if not readiness:
                    findings.append(f"{where}: has a livenessProbe but no readinessProbe")
                    continue
                if probe_handler(liveness) == probe_handler(readiness):
                    findings.append(
                        f"{where}: readinessProbe duplicates livenessProbe "
                        f"({_describe_handler(probe_handler(readiness))})"
                    )
    return findings


def readiness_exemption(readme_text):
    """The recorded readiness-exception reason in a chart README, or None."""
    match = EXEMPTION_RE.search(readme_text or "")
    return match.group(1).strip() if match else None


def validate_chart(documents, chart, readme_text=""):
    """All findings for one chart's owned documents."""
    findings = validate_labels(documents, chart=chart)
    readiness = validate_readiness(documents, chart=chart)
    if readiness and not readiness_exemption(readme_text):
        findings.extend(readiness)
        findings.append(
            f"{chart}: chart README lacks `<!-- chart-contract: readiness exempt — <reason> -->`"
        )
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="directory to find charts under")
    parser.add_argument("--only", default="", help="only charts whose path contains this string")
    parser.add_argument("--helm", default=None, help="helm binary (default: $HELM or helm)")
    arguments = parser.parse_args(argv)

    root = pathlib.Path(arguments.root)
    findings = 0
    checked = 0
    unbuilt = 0

    for chart_yaml in sorted(root.glob("cluster/helm/**/Chart.yaml")):
        chart_dir = chart_yaml.parent
        rel = str(chart_dir.relative_to(root))
        if arguments.only and arguments.only not in rel:
            continue
        checked += 1
        try:
            manifest = route_inventory.render_chart(chart_dir, helm=arguments.helm)
        except route_inventory.RenderError as error:
            unbuilt = 1
            print(f"SKIP {rel}: {error}")
            continue
        documents = owned_documents(parse_documents(manifest), chart_name(chart_dir))
        readme_path = chart_dir / "README.md"
        readme_text = readme_path.read_text(encoding="utf-8") if readme_path.exists() else ""
        found = validate_chart(documents, rel, readme_text)
        if found:
            for finding in found:
                print(f"FAIL {finding}")
            findings += len(found)
        else:
            print(f"{rel}  ok")

    print(f"checked: {checked} chart(s)")
    if unbuilt:
        print("result: INCOMPLETE (a chart's dependencies could not be built)")
        return 2
    if findings:
        print("result: FAIL")
        return 1
    print("result: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
