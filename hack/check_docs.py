"""Check the documentation rules that a script can hold.

Each check returns a list of `"<path>: <message>"` problems:

    references   every `docs/*.md` path cited anywhere in the repository exists
    nav          every page under `docs/` is in `mkdocs.yml`, and every entry resolves
    catalogue    the applications table names exactly the live Applications
    appversion   the appVersion exemption table names exactly the annotated charts
    secrets      no page holds a secret value
    banner       a page this change touches opens with its five-line banner
    tls-http     no recipe calls a host the routes page serves over TLS as `http://`

    hack/check_docs.py                       every check
    hack/check_docs.py --only references

Exit: 0 clean, 1 problems.
"""

from __future__ import annotations

import argparse
import fnmatch
import pathlib
import re
import subprocess
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
REFERENCE_RE = re.compile(r"(?<![\w/.-])docs/[A-Za-z0-9_./-]+\.md")
SKIP_DIRS = {".git", "node_modules", ".venv", ".superpowers", "site"}
SKIP_PATHS = ("docs/superpowers/", "hack/fixtures/", "hack/tests/")


def _files(root: pathlib.Path):
    """Every text file under root, minus the skipped directories and agent artifacts."""
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if any(part in SKIP_DIRS for part in relative.split("/")):
            continue
        if any(relative.startswith(prefix) for prefix in SKIP_PATHS):
            continue
        try:
            yield path, path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue


def reference_problems(root: pathlib.Path) -> list[str]:
    """Every `docs/` path a file cites must resolve, whatever kind of file cites it."""
    problems: list[str] = []
    for path, text in _files(root):
        relative = path.relative_to(root).as_posix()
        seen: set[str] = set()
        for match in REFERENCE_RE.finditer(text):
            target = match.group(0)
            if target in seen:
                continue
            seen.add(target)
            if not (root / target).exists():
                problems.append(f"{relative}: {target}")
    return problems


def _nav_targets(node) -> list[str]:
    """Flatten a nav tree to the strings that are paths; URLs and sections are dropped."""
    targets: list[str] = []
    if isinstance(node, str):
        if not node.startswith(("http://", "https://")):
            targets.append(node.lstrip("/"))
        return targets
    if isinstance(node, list):
        for item in node:
            targets.extend(_nav_targets(item))
        return targets
    if isinstance(node, dict):
        for value in node.values():
            targets.extend(_nav_targets(value))
    return targets


class _Loader(yaml.SafeLoader):
    """SafeLoader that tolerates MkDocs-only tags such as `!!python/name:pymdownx...`."""


_Loader.add_multi_constructor("tag:yaml.org,2002:python/name:", lambda loader, suffix, node: suffix)


def nav_problems(root: pathlib.Path) -> list[str]:
    """The nav is the reading order: a page it does not list, or an entry with no page, is a defect."""
    config = yaml.load((root / "mkdocs.yml").read_text(encoding="utf-8"), Loader=_Loader) or {}
    docs = root / "docs"
    targets = _nav_targets(config.get("nav") or [])
    omitted = config.get("not_in_nav")
    omitted_patterns = omitted.splitlines() if isinstance(omitted, str) else []

    problems: list[str] = []
    listed: set[pathlib.Path] = set()
    for target in targets:
        path = docs / target
        if path.is_dir():
            problems.append(f"mkdocs.yml: {target} is a directory, not a page")
            continue
        if not path.is_file():
            problems.append(f"mkdocs.yml: {target} does not exist")
            continue
        listed.add(path.resolve())
    for path in sorted(docs.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(SKIP_PATHS[0]):
            continue
        in_docs = path.relative_to(docs).as_posix()
        if any(fnmatch.fnmatch(in_docs, pattern.strip()) for pattern in omitted_patterns if pattern.strip()):
            continue
        if path.resolve() not in listed:
            problems.append(f"{relative}: no nav entry")
    return problems


CATALOGUE = "docs/how-it-works/applications.md"
ROW_RE = re.compile(r"^\|\s*`([^`]+)`\s*\|")
# The documentation secret scan's PEM match. It stays narrow on purpose: the
# whole-tree gate in `check_private_keys.py` owns the wider set of key shapes
# (`TEXT_PATTERNS`), and a tracked page is scanned by both.
PEM_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
ACCESS_KEY_RE = re.compile(r"AKIA[0-9A-Z]{16}")
ASSIGN_RE = re.compile(r"(?i)\b([\w.-]*(?:password|passwd|token|secret|api[_-]?key)[\w.-]*)\s*[:=]\s*(\S+)")
PLACEHOLDER_STARTS = ("<", "`<", "{{", "$", "/", "…", "...", "REDACTED", "redacted", "process.env")


def _application_names(root: pathlib.Path) -> set[str]:
    names: set[str] = set()
    for path in sorted((root / "cluster" / "argocd" / "projects").rglob("*.yaml")):
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        if isinstance(doc, dict) and doc.get("kind") == "Application":
            name = (doc.get("metadata") or {}).get("name")
            if name:
                names.add(str(name))
    return names


def catalogue_problems(root: pathlib.Path) -> list[str]:
    """The catalogue table and the Application files name the same set, in both directions."""
    page = root / CATALOGUE
    if not page.is_file():
        return []
    rows = {
        match.group(1)
        for line in page.read_text(encoding="utf-8").splitlines()
        if (match := ROW_RE.match(line))
    }
    applications = _application_names(root)
    problems = [f"{CATALOGUE}: row `{name}` has no Application" for name in sorted(rows - applications)]
    problems += [f"{CATALOGUE}: Application `{name}` has no row" for name in sorted(applications - rows)]
    return problems


CHARTS_PAGE = "docs/charts/README.md"
EXEMPTION_HEADER = "| Chart | Why the check does not read it |"
EXEMPTION_RE = re.compile(r"(?m)^[ \t]*#[ \t]*appVersion-check:[ \t]*exempt[ \t]*[—-]")
COUNT_RE = re.compile(r"\b([A-Za-z]+) do:\s*$")
NUMBER_WORDS = {
    word: number
    for number, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}


def _annotated_charts(root: pathlib.Path) -> set[str]:
    """The charts that carry the exemption line, as paths relative to `cluster/helm`."""
    charts = root / "cluster" / "helm"
    found: set[str] = set()
    for path in sorted(charts.rglob("Chart.yaml")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if EXEMPTION_RE.search(text):
            found.add(path.parent.relative_to(charts).as_posix())
    return found


def appversion_problems(root: pathlib.Path) -> list[str]:
    """The exemption table and the charts carrying the annotation name the same set, in both directions.

    The table is a reference a reader acts on, and it drifted for two weeks: `platform/network-policy`
    gained the line and the table kept its old row count. `hack/check-app-version.sh` knows the true
    set on every run, but nothing read the page back; this check does. The count word in the sentence
    above the table is read too, because it is derived from the rows and drifted with them.
    """
    page = root / CHARTS_PAGE
    if not page.is_file():
        return []
    lines = page.read_text(encoding="utf-8").splitlines()
    header = next((index for index, line in enumerate(lines) if line.strip() == EXEMPTION_HEADER), None)
    if header is None:
        return [f"{CHARTS_PAGE}: no `{EXEMPTION_HEADER}` table"]

    rows: set[str] = set()
    for line in lines[header + 1 :]:
        if not line.startswith("|"):
            break
        match = ROW_RE.match(line)
        if match:
            rows.add(match.group(1))

    annotated = _annotated_charts(root)
    problems = [
        f"{CHARTS_PAGE}: chart `{chart}` carries the annotation and has no row"
        for chart in sorted(annotated - rows)
    ]
    problems += [
        f"{CHARTS_PAGE}: row `{row}` names a chart with no annotation"
        for row in sorted(rows - annotated)
    ]

    sentence = next((line for line in reversed(lines[:header]) if line.strip()), "")
    match = COUNT_RE.search(sentence)
    if match and match.group(1).lower() in NUMBER_WORDS:
        stated = match.group(1)
        if NUMBER_WORDS[stated.lower()] != len(rows):
            problems.append(f"{CHARTS_PAGE}: `{stated} do` against {len(rows)} rows")
    return problems


def _secret_shaped(value: str) -> bool:
    stripped = value.strip().strip("\"'`,;")
    if len(stripped) < 16:
        return False
    return not stripped.startswith(PLACEHOLDER_STARTS)


def secret_problems(root: pathlib.Path) -> list[str]:
    """No page holds a secret value; naming a Secret and its key is what a page does instead."""
    problems: list[str] = []
    for path, text in _files(root):
        relative = (path.relative_to(root)).as_posix()
        if not relative.startswith("docs/"):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            where = f"{relative}:{number}"
            if PEM_RE.search(line):
                problems.append(f"{where}: private key block")
                continue
            if ACCESS_KEY_RE.search(line):
                problems.append(f"{where}: access key id")
                continue
            match = ASSIGN_RE.search(line)
            if match and _secret_shaped(match.group(2)):
                problems.append(f"{where}: value assigned to `{match.group(1)}`")
    return problems


KINDS = ("explanation", "how-to", "reference", "record")
BANNER_LABELS = (("**In one line", "In one line"), ("**Use it when", "Use it when"), ("**Verified", "Verified"), ("**Kind:", "Kind"), ("**Sources", "Sources"))
KIND_RE = re.compile(r"\*\*Kind:\*\*\s*([^*·\n]+)")
GENERATED_MARKER = "<!-- generated by hack/gen_docs.py; do not edit -->"


def banner_problems(paths: list[pathlib.Path], root: pathlib.Path) -> list[str]:
    """A page this change touches opens with the five-line banner, or says how it is generated."""
    problems: list[str] = []
    for path in paths:
        try:
            relative = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        if not relative.startswith("docs/") or relative.startswith("docs/superpowers/"):
            continue
        text = path.read_text(encoding="utf-8")
        if text.startswith(GENERATED_MARKER):
            if "Regenerate:" not in text:
                problems.append(f"{relative}: generated page names no Regenerate command")
            continue
        head = "\n".join(text.splitlines()[:25])
        blockquote = "\n".join(line for line in head.splitlines() if line.startswith(">"))
        for needle, name in BANNER_LABELS:
            if needle not in blockquote:
                problems.append(f"{relative}: missing {name}")
        match = KIND_RE.search(blockquote)
        if match and match.group(1).strip() not in KINDS:
            problems.append(
                f"{relative}: kind `{match.group(1).strip()}` is not one of {', '.join(KINDS)}"
            )
    return problems


def changed_pages(root: pathlib.Path, base: str = "origin/develop") -> list[pathlib.Path]:
    """The markdown pages this branch adds or changes against `base`, committed or not."""
    base_ref = subprocess.run(
        ["git", "-C", str(root), "merge-base", base, "HEAD"], capture_output=True, text=True
    )
    if base_ref.returncode != 0 or not base_ref.stdout.strip():
        return []
    diff = subprocess.run(
        [
            "git", "-C", str(root), "diff", "--name-only", "--diff-filter=ACMR",
            base_ref.stdout.strip(), "--", "docs",
        ],
        capture_output=True,
        text=True,
    )
    if diff.returncode != 0:
        return []
    return [root / line for line in diff.stdout.splitlines() if line.strip().endswith(".md")]


ROUTES_PAGE = "docs/reference/routes.md"
ROUTE_ROW_RE = re.compile(r"^\|\s*`([^`]+)`\s*\|")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
HEAD_RE = re.compile(r"(?<!\S)-[A-Za-z]*I(?=[\s\"']|$)|--head\b")
DEVNULL_RE = re.compile(r"-o\s*/dev/null\b")
STATUS_FORMAT_RE = re.compile(r"%\{(?:http_code|http_redirect|redirect_url)\}")
GREP_STATUS_RE = re.compile(r"(?i)\bgrep\b[^\n]*\b(?:http|location)\b")
KUB_LOCAL = ".kub.local"


def tls_hosts(root: pathlib.Path) -> set[str]:
    """The hosts the generated routes page serves over TLS: every row whose `TLS` cell is not `none`."""
    page = root / ROUTES_PAGE
    if not page.is_file():
        return set()
    hosts: set[str] = set()
    for line in page.read_text(encoding="utf-8").splitlines():
        match = ROUTE_ROW_RE.match(line)
        if not match:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        tls = cells[4] if len(cells) > 4 else ""
        if tls and tls.lower() != "none":
            hosts.add(match.group(1))
    return hosts


def _historical(text: str) -> bool:
    """A record or a snapshot is history and is not edited, so a stale `http://` in it is not a defect."""
    match = KIND_RE.search(text)
    if not match:
        return False
    kind = match.group(1).lower()
    return "record" in kind or "snapshot" in kind


def _scanned_pages(root: pathlib.Path):
    """Live documentation pages and chart READMEs: where a recipe is meant to be run today."""
    docs = root / "docs"
    if docs.is_dir():
        for path in sorted(docs.rglob("*.md")):
            relative = path.relative_to(root).as_posix()
            if relative.startswith("docs/superpowers/"):
                continue
            yield path
    charts = root / "cluster" / "helm"
    if charts.is_dir():
        for path in sorted(charts.rglob("README.md")):
            if (path.parent / "Chart.yaml").is_file():
                yield path


def _redirect_probe(line: str) -> bool:
    """A curl that asks for the status or the headers alone is checking the redirect, not calling the route.

    The flag is read after `curl` so an `xargs -I` on the same line is not mistaken for a HEAD request.
    """
    start = line.find("curl")
    if start < 0:
        return False
    args = line[start:]
    if HEAD_RE.search(args) or DEVNULL_RE.search(args):
        return bool(STATUS_FORMAT_RE.search(args) or GREP_STATUS_RE.search(args))
    return False


def tls_http_problems(root: pathlib.Path) -> list[str]:
    """A fenced recipe that calls a TLS host as `http://` breaks: the plain entry point only redirects."""
    problems: list[str] = []
    hosts = {host for host in tls_hosts(root) if not host.endswith(KUB_LOCAL)}
    if not hosts:
        return problems
    patterns = {
        host: re.compile(r"(?i)http://" + re.escape(host) + r"(?=[/:?#\s\"'`,.)>]|$)")
        for host in hosts
    }
    for path in _scanned_pages(root):
        relative = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        if relative.startswith("docs/") and _historical(text):
            continue
        in_fence = False
        for number, line in enumerate(text.splitlines(), start=1):
            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if not in_fence or _redirect_probe(line):
                continue
            for host, pattern in patterns.items():
                if pattern.search(line):
                    problems.append(f"{relative}:{number}: http://{host}")
                    break
    return problems


CHECKS = {
    "references": reference_problems,
    "nav": nav_problems,
    "catalogue": catalogue_problems,
    "appversion": appversion_problems,
    "secrets": secret_problems,
    "tls-http": tls_http_problems,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", choices=sorted([*CHECKS, "banner"]), help="one check")
    parser.add_argument("--base", default="origin/develop", help="the ref the banner check compares to")
    parser.add_argument("--root", default=str(ROOT), help="repository root")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    names = [args.only] if args.only else sorted([*CHECKS, "banner"])
    problems: list[str] = []
    for name in names:
        if name == "banner":
            problems.extend(banner_problems(changed_pages(root, args.base), root))
            continue
        problems.extend(CHECKS[name](root))
    for problem in problems:
        print(problem)
    print(f"{len(problems)} documentation problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
