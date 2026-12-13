"""Check that a rendered workload's pod template carries its labels where they belong.

`helm template` renders a misindented `labels:` include happily: the keys land
beside `metadata` and `spec` inside `template:` instead of under
`metadata.labels`, and the API server prunes them on every sync. The object then
never converges, and the pods run with no app labels. That is what kept the
`renovate` Application `OutOfSync` for weeks with `helm lint`, `helm template`
and `kubectl apply --dry-run=client --validate=strict` all green.

The contract (docs/charts/README.md, requirement 9) is that every object carries
the `app.labels` set. This checker reads the manifest the chart gate already
renders and holds two things for every pod template:

- `metadata.labels` is a non-empty map, so the pods carry the app's labels;
- the pod template holds nothing but `metadata` and `spec`, so a labels block
  written at the wrong indent is a local failure rather than a cluster one.

    hack/check-pod-labels.sh                 # every chart
    hack/check-pod-labels.sh --only renovate # charts whose path contains the string

Charts are rendered through `hack/route_inventory.py`, the one renderer, so the
dependency build and the manifest are shared with the other chart checks.

Exit: 0 clean, 1 a pod template is wrong, 2 a chart could not be rendered.
"""

import argparse
import pathlib
import sys

import yaml

import route_inventory

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Where each workload kind keeps its pod template. A Pod is the template.
POD_TEMPLATE_PATHS = {
    "Pod": (),
    "ReplicationController": ("spec", "template"),
    "Deployment": ("spec", "template"),
    "StatefulSet": ("spec", "template"),
    "DaemonSet": ("spec", "template"),
    "ReplicaSet": ("spec", "template"),
    "Job": ("spec", "template"),
    "CronJob": ("spec", "jobTemplate", "spec", "template"),
}

# A PodTemplateSpec has these two fields and no others; a key at this level that
# is not one of them is a labels block written one indent too shallow.
POD_TEMPLATE_FIELDS = {"metadata", "spec"}


def is_test_hook(document):
    """A `helm.sh/hook: test` object is a fixture, not a workload of this cluster.

    `helm template` renders the dependency's test pods, and ArgoCD never runs
    them: they exist only for `helm test`, and are deleted by their own hook
    policy. Their pod template is not selected by anything here, so a missing
    label on one is not a convergence defect. A pre-sync or post-sync hook does
    run, so only the test kind is skipped.
    """
    annotations = (document.get("metadata") or {}).get("annotations") or {}
    hooks = str(annotations.get("helm.sh/hook", ""))
    return "test" in [hook.strip() for hook in hooks.split(",")]


def _dig(document, path):
    node = document
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def pod_templates(documents):
    """Yield `(kind, name, template, template_is_the_document)` per workload.

    A Pod is its own template, so there is no level at which a stray key could
    mean a misindented labels block, and only the labels are checked for it.
    """
    for document in documents:
        if not isinstance(document, dict):
            continue
        kind = document.get("kind")
        if kind not in POD_TEMPLATE_PATHS or is_test_hook(document):
            continue
        name = (document.get("metadata") or {}).get("name") or "<unnamed>"
        if kind == "Pod":
            yield kind, name, document, True
            continue
        template = _dig(document, POD_TEMPLATE_PATHS[kind])
        if template is None:
            continue
        yield kind, name, template, False


def validate(documents, chart="<chart>"):
    """Every finding in a rendered manifest, one line each."""
    findings = []
    for kind, name, template, is_pod in pod_templates(documents):
        where = f"{chart}: {kind}/{name}"
        labels = (template.get("metadata") or {}).get("labels")
        if not isinstance(labels, dict) or not labels:
            findings.append(
                f"{where}: the pod template has no metadata.labels, "
                "so the pods carry no app labels"
            )
        if is_pod:
            continue
        for key in sorted(set(template) - POD_TEMPLATE_FIELDS):
            findings.append(
                f"{where}: `{key}` sits beside metadata and spec in the pod "
                "template, not under metadata.labels (indentation)"
            )
    return findings


def render(chart_dir, helm=None):
    """A chart's rendered documents, through the shared renderer."""
    manifest = route_inventory.render_chart(chart_dir, helm=helm)
    return list(yaml.safe_load_all(manifest))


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
            documents = render(chart_dir, helm=arguments.helm)
        except route_inventory.RenderError as error:
            unbuilt = 1
            print(f"SKIP {rel}: {error}")
            continue
        found = validate(documents, chart=rel)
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
