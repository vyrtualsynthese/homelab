"""Render a chart once, for both the exposure check and the routes page.

The checker (`hack/check-exposure.sh`) and the documentation generator
(`hack/gen_docs.py`) used to render the same charts themselves, with different
release names and different Helm repository setup. On 2026-12-10 that gap printed
75 routes against the page's 77. This module is the one renderer:

    render_chart(chart_dir) -> the manifest text

and the command line the shell wrappers call:

    python3 hack/route_inventory.py render cluster/helm/media-stack/sonarr
    python3 hack/route_inventory.py check  cluster/helm/media-stack/sonarr

Exit 3 means `helm dependency build` failed (the wrapper reports SKIP); exit 1
means `helm lint` or `helm template` failed (the wrapper reports FAIL). The error
text goes to stderr so the wrapper can quote it.

A chart that declares dependencies is built once and the build is kept, and a
rendered manifest is kept too, under `$XDG_CACHE_HOME/homelab/chart-render`
(`~/.cache` when that is unset). The key is a digest of the chart's own files and
the Helm version, so a chart that changes renders again and an unchanged one costs
one digest. `HOMELAB_RENDER_CACHE=off` turns the cache off.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import functools
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

RELEASE = "doc"
CACHE_ENV = "HOMELAB_RENDER_CACHE"
CACHE_DISABLED = {"0", "off", "no", "none", "false"}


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


def cache_root() -> pathlib.Path | None:
    """Where rendered charts are kept, or None when the cache is off."""
    setting = os.environ.get(CACHE_ENV, "").strip()
    if setting.lower() in CACHE_DISABLED:
        return None
    if setting:
        return pathlib.Path(setting).expanduser()
    base = os.environ.get("XDG_CACHE_HOME", "").strip()
    if not base:
        try:
            base = str(pathlib.Path.home() / ".cache")
        except RuntimeError:  # no home directory: a temporary one will do
            base = os.path.join(tempfile.gettempdir(), "homelab-cache")
    return pathlib.Path(base) / "homelab" / "chart-render"


@functools.lru_cache(maxsize=None)
def _helm_version(helm: str) -> str:
    try:
        version = subprocess.run(
            [helm, "version", "--short"], capture_output=True, text=True
        )
    except OSError:
        return ""
    return (version.stdout or version.stderr).strip()


def chart_digest(chart_dir: pathlib.Path, helm: str) -> str:
    """A digest of the chart's own files and the Helm that renders them.

    `charts/` is left out on purpose: it is the generated half that
    `helm dependency build` writes, and `Chart.lock` already pins what it holds.
    Including it would make the key change with the build rather than the input.
    """
    chart_dir = pathlib.Path(chart_dir)
    digest = hashlib.sha256()
    digest.update(b"helm\0" + _helm_version(helm).encode("utf-8") + b"\0")
    for path in sorted(chart_dir.rglob("*")):
        relative = path.relative_to(chart_dir)
        if relative.parts and relative.parts[0] == "charts":
            continue
        if not path.is_file():
            continue
        digest.update(str(relative).replace(os.sep, "/").encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _read(path: pathlib.Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None


def _write(path: pathlib.Path, text: str) -> None:
    """Write through a temporary name, so a reader never sees half a manifest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


@contextlib.contextmanager
def _manifest_lock(root: pathlib.Path, key: str):
    """One render per chart at a time: the CI steps share this cache."""
    locks = root / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / f"{key}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _build_in_cache(chart_dir: pathlib.Path, helm: str, root: pathlib.Path) -> pathlib.Path:
    """Build the chart's dependencies once, under the cache, and return that copy."""
    digest = chart_digest(chart_dir, helm)
    prepared = root / "charts" / digest
    if (prepared / "charts").is_dir():
        return prepared

    charts_root = root / "charts"
    charts_root.mkdir(parents=True, exist_ok=True)
    # One lock for every build: `helm dependency build` shares the operator's
    # Helm repository cache, whose index files do not tolerate two writers.
    with (charts_root / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (prepared / "charts").is_dir():
            return prepared
        building = pathlib.Path(tempfile.mkdtemp(prefix=f".{digest}-", dir=charts_root))
        try:
            shutil.copytree(chart_dir, building, dirs_exist_ok=True)
            env = _private_repo_env(helm, building)
            built = subprocess.run(
                [helm, "dependency", "build", str(building)],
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
            # The build copied the operator's repository config in; it does not
            # belong in a cache that outlives the run.
            (building / ".repositories.yaml").unlink(missing_ok=True)
            try:
                os.replace(building, prepared)
            except OSError:
                # Another process finished the same build between the check and
                # here; its copy is the one to use.
                pass
        finally:
            shutil.rmtree(building, ignore_errors=True)
        if (prepared / "charts").is_dir():
            return prepared
        raise RenderError(
            "helm dependency build finished without writing charts/", returncode=3
        )


def _prepare_work(
    chart_dir: pathlib.Path, helm: str, cache: bool
) -> tuple[pathlib.Path, dict[str, str] | None, pathlib.Path | None]:
    """Return the directory to hand Helm, and a temporary to remove when one was made.

    A chart whose dependencies are vendored or absent is its own work directory. A
    chart that needs `helm dependency build` gets a prepared copy: from the cache
    when it is on, from a temporary directory otherwise.
    """
    chart_dir = pathlib.Path(chart_dir)
    needs_build = "dependencies:" in (chart_dir / "Chart.yaml").read_text(
        encoding="utf-8"
    ) and not (chart_dir / "charts").is_dir()
    if not needs_build:
        return chart_dir, None, None

    root = cache_root() if cache else None
    if root is not None:
        return _build_in_cache(chart_dir, helm, root), None, None

    temporary = pathlib.Path(tempfile.mkdtemp(prefix="route-inventory-"))
    work = temporary / chart_dir.name
    try:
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
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return work, env, temporary


def _template(
    chart_dir: pathlib.Path,
    work: pathlib.Path,
    env: dict[str, str] | None,
    helm: str,
    release: str,
) -> str:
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


def render_chart(
    chart_dir: pathlib.Path,
    helm: str | None = None,
    release: str = RELEASE,
    cache: bool = True,
) -> str:
    """Render one chart, reusing a cached build and a cached manifest when they exist."""
    if helm is None:
        # The wrapper exports HELM when the operator points at another binary.
        helm = os.environ.get("HELM") or "helm"
    chart_dir = pathlib.Path(chart_dir)

    manifest_path: pathlib.Path | None = None
    root = cache_root() if cache else None
    key = ""
    if root is not None:
        key = f"{chart_digest(chart_dir, helm)}-{release}"
        manifest_path = root / "manifests" / f"{key}.yaml"
        cached = _read(manifest_path)
        if cached is not None:
            return cached

    lock = _manifest_lock(root, key) if root is not None else contextlib.nullcontext()
    with lock:
        if manifest_path is not None:
            cached = _read(manifest_path)
            if cached is not None:
                return cached
        work, env, temporary = _prepare_work(chart_dir, helm, cache)
        try:
            manifest = _template(chart_dir, work, env, helm, release)
        finally:
            if temporary is not None:
                shutil.rmtree(temporary, ignore_errors=True)
        if manifest_path is not None:
            _write(manifest_path, manifest)
    return manifest


def check_chart(
    chart_dir: pathlib.Path,
    helm: str | None = None,
    release: str = RELEASE,
    cache: bool = True,
) -> None:
    """Lint and template one chart, through the same prepared copy and cache.

    `hack/check-charts.sh` runs both, and it is the reason the dependency build is a
    cache: `helm lint` must see the chart's dependencies, and the template is the
    same render the exposure check and the routes page read.
    """
    if helm is None:
        helm = os.environ.get("HELM") or "helm"
    chart_dir = pathlib.Path(chart_dir)
    root = cache_root() if cache else None
    key = f"{chart_digest(chart_dir, helm)}-{release}" if root is not None else ""
    lock = _manifest_lock(root, key) if root is not None else contextlib.nullcontext()
    with lock:
        work, env, temporary = _prepare_work(chart_dir, helm, cache)
        try:
            linted = subprocess.run(
                [helm, "lint", str(work), "-f", str(chart_dir / "values.yaml")],
                env=env,
                capture_output=True,
                text=True,
            )
            if linted.returncode != 0:
                raise RenderError(
                    "helm lint failed", stderr=linted.stdout + linted.stderr
                )
            # The template runs every time: this is the gate, and the cache is for the
            # checks after it. Its output is what they then read.
            manifest = _template(chart_dir, work, env, helm, release)
        finally:
            if temporary is not None:
                shutil.rmtree(temporary, ignore_errors=True)
        if root is not None:
            _write(root / "manifests" / f"{key}.yaml", manifest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    subcommands = parser.add_subparsers(dest="command", required=True)
    render = subcommands.add_parser("render", help="print one chart's rendered manifest")
    render.add_argument("chart")
    render.add_argument("--release", default=RELEASE)
    check = subcommands.add_parser("check", help="lint and template one chart")
    check.add_argument("chart")
    check.add_argument("--release", default=RELEASE)
    args = parser.parse_args(argv)

    try:
        if args.command == "render":
            sys.stdout.write(render_chart(args.chart, release=args.release))
        elif args.command == "check":
            check_chart(args.chart, release=args.release)
        else:
            return 2
    except RenderError as error:
        sys.stderr.write(
            error.stderr if error.stderr.endswith("\n") else error.stderr + "\n"
        )
        return error.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
