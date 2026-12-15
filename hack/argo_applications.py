"""Read the Argo CD `Application` manifests under `cluster/argocd/projects/`.

The documentation generator and the documentation checker share this one reader so the
catalogue and the Applications cannot drift apart in how they are loaded.
"""

from __future__ import annotations

import pathlib
from collections.abc import Iterator

import yaml


def iter_applications(root: pathlib.Path) -> Iterator[tuple[str, dict]]:
    """Yield `(name, document)` for every `kind: Application` manifest under the projects folder.

    A file that does not parse or is not a mapping with `kind: Application` is skipped. A
    manifest without `metadata.name` is named by its file stem.
    """
    for path in sorted((root / "cluster" / "argocd" / "projects").rglob("*.yaml")):
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        if not isinstance(doc, dict) or doc.get("kind") != "Application":
            continue
        name = str((doc.get("metadata") or {}).get("name") or path.stem)
        yield name, doc


def source_paths(doc: dict) -> list[str]:
    """The chart/source paths an Application names, from `spec.source` and `spec.sources`."""
    spec = doc.get("spec") or {}
    paths: list[str] = []
    if (spec.get("source") or {}).get("path"):
        paths.append(spec["source"]["path"])
    for source in spec.get("sources") or []:
        if source.get("path"):
            paths.append(source["path"])
    return paths


def chart_path(doc: dict) -> str | None:
    """The first `cluster/helm/` source path an Application names, or None if it names none."""
    return next(
        (p for p in source_paths(doc) if str(p).startswith("cluster/helm/")),
        None,
    )
