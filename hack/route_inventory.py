"""Render a chart once, for both the exposure check and the routes page.

The checker (`hack/check-exposure.sh`) and the documentation generator
(`hack/gen_docs.py`) used to render the same charts themselves, with different
release names and different Helm repository setup. On 2026-12-10 that gap printed
75 routes against the page's 77. This module is the one renderer:

    render_chart(chart_dir) -> the manifest text

and the command line the shell wrapper calls:

    python3 hack/route_inventory.py render cluster/helm/media-stack/sonarr

Exit 3 means `helm dependency build` failed (the wrapper reports SKIP); exit 1
means `helm template` failed (the wrapper reports FAIL). The error text goes to
stderr so the wrapper can quote it.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

RELEASE = "doc"


class RenderError(Exception):
    """A chart could not be rendered.

    `returncode` is the exit the wrapper expects: 3 for a dependency build, 1 for a
    template failure. `stderr` keeps the Helm output the wrapper tails on failure.
    """

    def __init__(self, message: str, returncode: int = 1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr or message


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return "no output"


def _private_repo_env(helm: str, work: pathlib.Path) -> dict[str, str]:
    """A Helm repository config in the temporary copy, so the operator's is untouched."""
    env = dict(os.environ)
    config = subprocess.run(
        [helm, "env", "HELM_REPOSITORY_CONFIG"], capture_output=True, text=True
    ).stdout.strip()
    cache = subprocess.run(
        [helm, "env", "HELM_REPOSITORY_CACHE"], capture_output=True, text=True
    ).stdout.strip()
    repoconfig = work / ".repositories.yaml"
    if config and pathlib.Path(config).is_file():
        shutil.copyfile(config, repoconfig)
    env["HELM_REPOSITORY_CONFIG"] = str(repoconfig)
    if cache:
        env["HELM_REPOSITORY_CACHE"] = cache
    subprocess.run(
        [helm, "repo", "add", "bitnami", "https://charts.bitnami.com/bitnami"],
        env=env,
        capture_output=True,
        text=True,
    )
    return env


def render_chart(
    chart_dir: pathlib.Path, helm: str | None = None, release: str = RELEASE
) -> str:
    """Render one chart, building its dependencies in a temporary copy when they are not vendored."""
    if helm is None:
        # The wrapper exports HELM when the operator points at another binary.
        helm = os.environ.get("HELM") or "helm"
    chart_dir = pathlib.Path(chart_dir)
    chart_yaml = chart_dir / "Chart.yaml"
    work = chart_dir
    temporary: pathlib.Path | None = None
    env: dict[str, str] | None = None
    try:
        if "dependencies:" in chart_yaml.read_text(encoding="utf-8") and not (
            chart_dir / "charts"
        ).is_dir():
            temporary = pathlib.Path(tempfile.mkdtemp(prefix="route-inventory-"))
            work = temporary / chart_dir.name
            shutil.copytree(chart_dir, work)
            # The temporary copy holds a copy of the operator's repo config, so it is
            # removed on every exit, including a failure inside the setup.
            env = _private_repo_env(helm, work)
            built = subprocess.run(
                [helm, "dependency", "build", str(work)],
                env=env,
                capture_output=True,
                text=True,
            )
            if built.returncode != 0:
                raise RenderError(
                    f"helm dependency build failed: {_first_line(built.stderr)}",
                    returncode=3,
                    stderr=built.stderr,
                )
        rendered = subprocess.run(
            [helm, "template", release, str(work), "-f", str(chart_dir / "values.yaml")],
            env=env,
            capture_output=True,
            text=True,
        )
        if rendered.returncode != 0:
            raise RenderError(
                f"helm template failed: {_first_line(rendered.stderr)}",
                stderr=rendered.stderr,
            )
        return rendered.stdout
    finally:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    subcommands = parser.add_subparsers(dest="command", required=True)
    render = subcommands.add_parser("render", help="print one chart's rendered manifest")
    render.add_argument("chart")
    render.add_argument("--release", default=RELEASE)
    args = parser.parse_args(argv)

    if args.command == "render":
        try:
            sys.stdout.write(render_chart(args.chart, release=args.release))
        except RenderError as error:
            sys.stderr.write(
                error.stderr if error.stderr.endswith("\n") else error.stderr + "\n"
            )
            return error.returncode
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
