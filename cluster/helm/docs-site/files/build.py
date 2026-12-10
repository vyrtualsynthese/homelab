#!/usr/bin/env python3
"""Discover repositories, notice which branch heads moved, and publish their docs.

The builder runs in a CronJob every minute inside the `zensical/zensical` image:
the Zensical binary, Python, and the PyYAML it ships with, but no `git`, no
`jq`, no `curl`. Everything below is therefore the standard library plus that
one dependency.

The cost of a poll is the request, so every (repository, ref) pair keeps the ETag
of the last answer and sends it back as `If-None-Match`. A `304 Not Modified`
means "nothing moved" and is not counted against the GitHub rate limit; that is
the whole reason this can run once a minute.

This is the whole builder: discovery, the conditional head check, the tarball
fetch, and the Zensical build that turns one checkout into one site. A pair is
downloaded, built into a staging directory outside the served tree, and only a
finished site is moved into `SITE_ROOT`.

Environment:

    GITHUB_TOKEN       required; fine-grained token with Contents: read
    REPO_OWNER         default vyrtualsynthese
    REFS               default main,develop
    SITE_ROOT          default /data/site; served by nginx, holds finished sites only
    WORK_ROOT          default <SITE_ROOT>/../work; checkouts and staging, never served
    STATE              default /data/state.json
    FULL_REBUILD_AGE   default 86400, in seconds
    BUILDER_REVISION   optional; part of the stamp that decides whether a
                       deploy retries the pairs the previous one failed

Usage:

    build.py --dry-run          print the plan, write nothing
    build.py                    run for real: fetch what moved, build it, persist the state
    build.py --full             ignore the age check
    build.py --repo homelab     restrict the run to one repository

Nothing transient is written under `SITE_ROOT`: nginx serves that directory as
its document root with no authentication and no index filtering, so a checkout
left there — a private repository's `keys.json` and all — is downloadable by
anyone who can reach the route. `SITE_ROOT` and `WORK_ROOT` must therefore be
disjoint in *either* direction, and the state file must live outside the served
tree as well: a state file under it is downloadable, and it names repositories,
shas and the text of their build errors. All three are refused at startup.

A repository owns its own documentation, so a checkout that carries
`mkdocs.yml` at its root is built with that file. It is not code any more:
Zensical does not execute `hooks:`, so the file is data. It still decides where
pages come from, and a `docs_dir` that resolves outside the checkout fails the
pair before the build starts. The build runs as an unprivileged uid anyway, and
its environment is an allowlist (`BUILD_ENV_KEYS`), so a future parser or an
image that runs code gains nothing from the checkout.

The identity — mark, favicon, palette, no Google Fonts — is declared once in
`mkdocs.yml.tpl`. A repository whose own `mkdocs.yml` declares no `theme:` gets
that one, so a repository states its look in one place or not at all.

The token is never printed and never written to a file. Any message that could
carry it is scrubbed before it reaches a log line or the state file.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

API_ROOT = "https://api.github.com"
CODELOAD_ROOT = "https://codeload.github.com"
USER_AGENT = "docs-site-builder"
API_VERSION = "2022-11-28"

# Repository names come from the API and become directory names, so they are
# checked before any path is built out of one. `.` and `..` match the pattern
# but are not names anybody can fetch, and they are the ones that escape.
NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")

# The ref the startup guard tries to delete. It cannot exist — the runbook's
# manual check uses a fixed name, and this one is followed by a fresh suffix so
# that no branch a person made can ever be the target.
READ_ONLY_PROBE_PREFIX = "docs-site-read-only-probe-"

JSON_TIMEOUT = 30  # seconds, one small API answer
DOWNLOAD_TIMEOUT = 300  # seconds, a whole tarball
MAX_LIST_PAGES = 50  # 50 pages of 100 repositories; more than this owner has
DETAIL_LIMIT = 400  # characters kept in the state and the index, so they stay readable
LOG_DETAIL_LIMIT = 4000  # characters kept in the pod log, where a reader can act on them

# Zensical prints its warnings and errors in colour, which costs characters in
# the state file and reads as noise in a table cell; the escapes are removed
# before the message is shortened.
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

WORK_DIR_DEFAULT_NAME = "work"  # sibling of the served tree, never inside it
# The pre-fix layout put checkouts under `SITE_ROOT/.work`, where nginx served
# them. A run never writes there again; a tree left by an older run is removed
# on sight rather than after the age check, because it is a live disclosure.
LEGACY_WORK_DIR_NAME = ".work"
STAGING_DIR_NAME = ".staging"  # under WORK_ROOT: a site while it is being built
FAILED_DIR_NAME = ".failed"  # under WORK_ROOT: what a failed build produced
REPLACED_DIR_NAME = ".replaced"  # under WORK_ROOT: the site being swapped out

# Leftovers younger than this belong to a run that may still be working. The
# CronJob's own deadline is 900s, so anything older than that is a corpse.
WORK_SWEEP_SECONDS = 900

# A pair that has failed this many times in a row is retried only when its head
# moves. A broken `mkdocs.yml` fails identically every minute, and retrying it
# forever costs a fetch and a build each time; the head moving is the only thing
# that can change the answer without a human. No schedule, just a counter.
FAILURE_LIMIT = 5

ENV_DEFAULTS = {
    "REPO_OWNER": "vyrtualsynthese",
    "REFS": "main,develop",
    "SITE_ROOT": "/data/site",
    "WORK_ROOT": "",
    "STATE": "/data/state.json",
    "FULL_REBUILD_AGE": "86400",
    "SCHEDULE": "* * * * *",
}

# Filled in from response headers so a run can report what it spent.
RATE_LIMIT: dict[str, int] = {}


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #


class ConfigError(Exception):
    """The environment cannot produce a usable run."""


@dataclass(frozen=True)
class Settings:
    token: str
    owner: str
    refs: tuple[str, ...]
    site_root: Path
    work_root: Path
    state_path: Path
    full_rebuild_age: int
    schedule: str


_SETTINGS: Settings | None = None
_RUN_ID: str | None = None


def check_name(kind: str, value: str) -> str:
    """Return `value` when it is safe to use in a path or a URL, else raise."""
    if not isinstance(value, str) or not NAME_PATTERN.fullmatch(value) or value in {".", ".."}:
        raise ConfigError(f"refusing unsafe {kind} name {value!r}")
    return value


def load_settings() -> Settings:
    """Read the environment once and cache the result."""
    global _SETTINGS
    if _SETTINGS is not None:
        return _SETTINGS

    env = {key: os.environ.get(key, default) for key, default in ENV_DEFAULTS.items()}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise ConfigError("GITHUB_TOKEN is empty or unset")

    owner = check_name("owner", env["REPO_OWNER"].strip())

    refs = tuple(part.strip() for part in env["REFS"].split(",") if part.strip())
    if not refs:
        raise ConfigError("REFS names no branch")
    for ref in refs:
        check_name("ref", ref)

    try:
        age = int(env["FULL_REBUILD_AGE"])
    except ValueError:
        raise ConfigError(f"FULL_REBUILD_AGE is not a number: {env['FULL_REBUILD_AGE']!r}") from None
    if age < 0:
        raise ConfigError("FULL_REBUILD_AGE is negative")

    site_root = Path(env["SITE_ROOT"])
    work_setting = env["WORK_ROOT"].strip()
    work_root = Path(work_setting) if work_setting else site_root.parent / WORK_DIR_DEFAULT_NAME
    state_path = Path(env["STATE"])

    # A work root inside the served tree is the exposure this layout exists to
    # prevent, and it is one environment edit away from coming back. Refuse it
    # at startup: a run that cannot keep its scratch private is not a usable run.
    served = site_root.resolve()
    scratch = work_root.resolve()
    if scratch == served or scratch.is_relative_to(served):
        raise ConfigError(
            f"WORK_ROOT {work_root} is inside SITE_ROOT {site_root}; "
            "nginx would serve every checkout and staging tree"
        )
    # The other direction is just as destructive: a work root that *contains*
    # the served tree (`WORK_ROOT=/data`, `SITE_ROOT=/data/site`) passes the
    # check above, and then the sweep sees `site/` as one old entry under the
    # work root and deletes the whole published tree, state file and all.
    if served == scratch or served.is_relative_to(scratch):
        raise ConfigError(
            f"SITE_ROOT {site_root} is inside WORK_ROOT {work_root}; "
            "the stale sweep would delete the published tree"
        )
    # The state file names every repository, its sha and its build errors, and
    # the served tree is answered without authentication, so a state file under
    # it is a publication, not housekeeping.
    state_resolved = state_path.resolve()
    if state_resolved == served or state_resolved.is_relative_to(served):
        raise ConfigError(
            f"STATE {state_path} is inside SITE_ROOT {site_root}; "
            "it names repositories, shas and build errors, and nginx would serve it"
        )

    _SETTINGS = Settings(
        token=token,
        owner=owner,
        refs=refs,
        site_root=site_root,
        work_root=work_root,
        state_path=state_path,
        full_rebuild_age=age,
        schedule=env["SCHEDULE"].strip() or "* * * * *",
    )
    return _SETTINGS


def scrub(text: str) -> str:
    """Remove the token from anything about to be printed or stored."""
    # The token is stripped where it is read (`load_settings`), so the guard
    # must strip too: otherwise a token with surrounding whitespace in the
    # environment passes through every message untouched.
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return text.replace(token, "***")
    return text


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #


class GithubError(Exception):
    """A GitHub call that did not answer with a status its caller expects."""

    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def api_headers(token: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }
    if extra:
        headers.update(extra)
    return headers


def _remember_rate_limit(headers: Any) -> None:
    if headers is None:
        return
    for header, key in (("X-RateLimit-Remaining", "remaining"), ("X-RateLimit-Limit", "limit")):
        value = headers.get(header)
        if value is None:
            continue
        try:
            RATE_LIMIT[key] = int(value)
        except ValueError:
            pass


def http_request(
    method: str,
    url: str,
    headers: dict[str, str],
    timeout: int = JSON_TIMEOUT,
) -> tuple[int, Any, bytes]:
    """Send one request and return (status, headers, body) instead of raising on 4xx.

    A transport failure (DNS, timeout, connection reset — all `OSError`) is
    raised as `GithubError(None, …)` rather than escaping: one unreachable
    moment must cost one (repo, ref) pair, not the whole run.
    """
    request = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            _remember_rate_limit(response.headers)
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        # HTTPError is an OSError, so it is caught before the broad clause.
        _remember_rate_limit(exc.headers)
        return exc.code, exc.headers, exc.read()
    except OSError as exc:
        raise GithubError(None, f"{url}: {type(exc).__name__}: {exc}") from None


def http_get(
    url: str, headers: dict[str, str], timeout: int = JSON_TIMEOUT
) -> tuple[int, Any, bytes]:
    """GET a URL; the read path every caller used before the token probe existed."""
    return http_request("GET", url, headers, timeout)


def is_github_outage(exc: GithubError) -> bool:
    """True when GitHub itself could not answer, so the run proved nothing.

    A transport failure (DNS, timeout, connection closed) carries no status, and
    a 5xx is GitHub saying it is unwell. Neither is this tree's condition, and
    neither leaves the served site any different, so a run that dies there must
    not exit non-zero: the CronJob fires every minute and `JobFailed` opens a
    card for any failed run, which is a card nobody can act on.

    Everything else is an answer — a 401 or 403 on the token, a 404 on the
    owner — and an answer names a defect a person has to fix.
    """
    return exc.status is None or 500 <= exc.status <= 599


def api_message(body: bytes, status: int) -> str:
    """Prefer GitHub's own `message` field; fall back to the status code."""
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, AttributeError):
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("message"), str):
        return payload["message"]
    return f"HTTP {status}"


def answer_is_rate_limited(headers: Any, body: bytes) -> bool:
    """True when a 403 is GitHub's rate limit rather than a permission refusal.

    GitHub answers 403 both for a token that may not do the thing and for its
    primary and secondary rate limits, and only the first says anything about
    the token's permissions. An exhausted budget shows in the response header;
    the message is the signal that survives a proxy in front of the API.
    """
    if headers is not None:
        remaining = headers.get("X-RateLimit-Remaining")
        if remaining is not None and str(remaining).strip() == "0":
            return True
    return "rate limit" in api_message(body, 403).lower()


# --------------------------------------------------------------------------- #
# Discovery and change detection
# --------------------------------------------------------------------------- #


def authenticated_login(token: str) -> str | None:
    """The login the token acts as, or None when GitHub will not say."""
    status, _, body = http_get(f"{API_ROOT}/user", api_headers(token))
    if status != 200:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except ValueError:
        return None
    login = payload.get("login") if isinstance(payload, dict) else None
    return login if isinstance(login, str) else None


def list_repos(owner: str) -> list[str]:
    """Every non-archived repository owned by `owner` that the token can see.

    `/users/{owner}/repos` answers with public repositories only, even when the
    caller is that user, so a private repository would silently vanish from the
    site. When the token acts as the owner, the authenticated catalogue is used
    instead: it carries the private repositories and is still restricted to
    repositories this owner owns (`affiliation=owner`).
    """
    settings = load_settings()
    names: list[str] = []
    seen: set[str] = set()

    login = authenticated_login(settings.token)
    # GitHub logins are case-insensitive, so `REPO_OWNER=VyrtualSynthèse`-style
    # spelling must not fall back to the public-only catalogue.
    if login is not None and login.casefold() == owner.casefold():
        catalogue = f"{API_ROOT}/user/repos?per_page=100&affiliation=owner&visibility=all"
    else:
        catalogue = f"{API_ROOT}/users/{owner}/repos?per_page=100&type=owner"

    for page in range(1, MAX_LIST_PAGES + 1):
        url = f"{catalogue}&page={page}"
        status, _, body = http_get(url, api_headers(settings.token))
        if status == 404:
            raise GithubError(status, f"owner {owner!r} not found")
        if status != 200:
            raise GithubError(status, f"repository listing page {page}: {api_message(body, status)}")

        try:
            payload = json.loads(body.decode("utf-8"))
        except ValueError:
            raise GithubError(status, f"repository listing page {page}: not JSON") from None
        if not isinstance(payload, list):
            raise GithubError(status, f"repository listing page {page}: unexpected JSON shape")
        if not payload:
            break

        for item in payload:
            if not isinstance(item, dict) or item.get("archived"):
                continue
            name = item.get("name")
            if not isinstance(name, str):
                continue
            try:
                check_name("repository", name)
            except ConfigError:
                print(f"warning: skipping repository with unusable name {name!r}", file=sys.stderr)
                continue
            if name not in seen:
                seen.add(name)
                names.append(name)
    else:
        raise GithubError(None, f"repository listing did not end within {MAX_LIST_PAGES} pages")

    return sorted(names)


def assert_read_only_token(settings: Settings, repo: str) -> None:
    """Refuse to build when the token can write to the repository it reads.

    GitHub publishes no permission list for a fine-grained token — there is no
    `X-OAuth-Scopes` header, and `GET /repos/{owner}/{repo}` reports the
    caller's role, not the token's grant — so the only proof is a request that
    succeeds only with `Contents: write`. Deleting a git ref that does not exist
    is such a request and changes nothing: a read-only token is refused by the
    authorisation check (403), and a write-capable one reaches the ref and finds
    it absent (422). The suffix is fresh on every call, so the name cannot be a
    branch somebody made.

    A 403 is not a verdict on its own: GitHub also answers it for its own rate
    limits. That answer proved nothing, so it is raised as an outage and the next
    run, a minute later, asks again.
    """
    ref = f"refs/heads/{READ_ONLY_PROBE_PREFIX}{uuid.uuid4().hex[:12]}"
    url = f"{API_ROOT}/repos/{settings.owner}/{repo}/git/{ref}"
    status, headers, body = http_request("DELETE", url, api_headers(settings.token))

    if status == 403:
        if answer_is_rate_limited(headers, body):
            raise GithubError(
                None,
                f"token check on {settings.owner}/{repo} hit a GitHub rate limit; "
                "the next run retries",
            )
        return
    if status == 422:
        raise ConfigError(
            f"the GitHub token can write to {settings.owner}/{repo} "
            f"(DELETE {ref} answered 422, not 403); install a fine-grained token "
            "with Contents: read and Metadata: read only"
        )
    if status in (401, 404):
        raise ConfigError(
            f"the GitHub token cannot read {settings.owner}/{repo}: "
            f"HTTP {status} {api_message(body, status)}"
        )
    raise GithubError(status, f"token check on {settings.owner}/{repo}: HTTP {status}")


def probe_repo(repo: str) -> str:
    """What GitHub answers about the token's access to `repo`.

    Three answers, because two of them call for different housekeeping:

    - `readable` (200): the repository is there and the token can read it.
    - `gone` (404): deleted, renamed, or never there. Its name has nothing left
      to point at, so it is dropped from the state and the index.
    - `refused` (403): the repository exists and this token may not look at it —
      a fine-grained token without `Metadata: read` answers 403 where a deleted
      repository answers 404. The name is kept and said to be unreadable, since
      the site cannot tell it apart from a repository that is still ours.
    """
    settings = load_settings()
    check_name("repository", repo)
    url = f"{API_ROOT}/repos/{settings.owner}/{repo}"
    status, _, body = http_get(url, api_headers(settings.token))
    if status == 200:
        return "readable"
    if status == 404:
        return "gone"
    if status == 403:
        return "refused"
    raise GithubError(status, f"{repo}: repository probe: {api_message(body, status)}")


def head_sha(repo: str, ref: str, etag: str | None) -> tuple[str | None, str | None, str | None]:
    """Ask GitHub for the head of `ref`, conditionally.

    Returns `(sha, new_etag, status)` with status one of:

        "changed"    HTTP 200; `sha` is the head now
        "unchanged"  HTTP 304; nothing moved and no rate-limit budget was spent
        "absent"     no such branch; the ref does not exist yet

    GitHub answers a ref it cannot resolve with **422 "No commit found for SHA:
    <ref>"**, not 404 — measured against the live API on 2026-11-16. A genuinely
    missing repository is the 404, and an empty one is 409. All three mean the
    same thing to the caller: there is no head to build.

    Anything else raises `GithubError`, because a 403 from a token problem or a
    5xx is not something the caller can interpret as a branch state.
    """
    settings = load_settings()
    check_name("repository", repo)
    check_name("ref", ref)

    url = f"{API_ROOT}/repos/{settings.owner}/{repo}/commits/{ref}"
    extra = {"If-None-Match": etag} if etag else None
    status, headers, body = http_get(url, api_headers(settings.token, extra))

    if status == 304:
        return None, etag, "unchanged"
    if status in (404, 409):
        return None, None, "absent"
    if status == 422:
        message = api_message(body, status).lower()
        if "no commit found" in message or "repository is empty" in message:
            return None, None, "absent"
        raise GithubError(status, f"{repo}/{ref}: {api_message(body, status)}")
    if status != 200:
        raise GithubError(status, f"{repo}/{ref}: {api_message(body, status)}")

    try:
        payload = json.loads(body.decode("utf-8"))
    except ValueError:
        raise GithubError(status, f"{repo}/{ref}: commit response is not JSON") from None
    sha = payload.get("sha") if isinstance(payload, dict) else None
    if not isinstance(sha, str) or not sha:
        raise GithubError(status, f"{repo}/{ref}: commit response carries no sha")

    new_etag = headers.get("ETag") if headers is not None else None
    return sha, new_etag, "changed"


# --------------------------------------------------------------------------- #
# Tarball fetch
# --------------------------------------------------------------------------- #


def _checked_members(tar: tarfile.TarFile, destination: Path) -> list[tarfile.TarInfo]:
    """Every member, after refusing links and paths that leave `destination`."""
    root = destination.resolve()
    members: list[tarfile.TarInfo] = []
    for member in tar.getmembers():
        if member.islnk() or member.issym():
            raise GithubError(None, f"refusing link member {member.name!r} in tarball")
        target = (destination / member.name).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            raise GithubError(None, f"refusing out-of-tree member {member.name!r} in tarball") from None
        members.append(member)
    return members


def fetch_tarball(repo: str, ref: str, workdir: Path) -> Path:
    """Download and unpack one (repo, ref); return the directory holding the root.

    Works on private repositories: codeload accepts the same bearer token as the
    API, and it is used directly so there is no redirect to reason about.
    """
    settings = load_settings()
    check_name("repository", repo)
    check_name("ref", ref)

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    unpack = Path(tempfile.mkdtemp(prefix=f".{repo}__{ref}.", dir=workdir))
    # `mkdtemp` makes the directory 0700 — private to the uid that created it,
    # which is this process. When a person runs the script as root the render
    # drops to `nobody`, and a directory it cannot enter makes the build report
    # the docs folder as non-existent. The archive's own modes are left alone;
    # only this outer directory is opened up, to the same 0755 every other work
    # path has.
    os.chmod(unpack, 0o755)
    handle, archive_name = tempfile.mkstemp(prefix=f".{repo}__{ref}.", suffix=".tar.gz", dir=workdir)
    os.close(handle)
    archive = Path(archive_name)

    try:
        url = f"{CODELOAD_ROOT}/{settings.owner}/{repo}/tar.gz/refs/heads/{ref}"
        headers = api_headers(settings.token, {"Accept": "application/x-gzip"})
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                _remember_rate_limit(response.headers)
                with archive.open("wb") as sink:
                    shutil.copyfileobj(response, sink)
        except urllib.error.HTTPError as exc:
            raise GithubError(
                exc.code, f"{repo}/{ref}: tarball download: {api_message(exc.read(), exc.code)}"
            ) from None

        with tarfile.open(archive, "r:gz") as tar:
            members = _checked_members(tar, unpack)
            try:
                tar.extractall(unpack, members=members, filter="data")
            except TypeError:  # Python < 3.12 has no extraction filter
                tar.extractall(unpack, members=members)

        entries = list(unpack.iterdir())
        if len(entries) != 1 or not entries[0].is_dir():
            raise GithubError(None, f"{repo}/{ref}: tarball did not hold a single top directory")
        return entries[0]
    except BaseException:
        shutil.rmtree(unpack, ignore_errors=True)
        raise
    finally:
        archive.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Building one site
# --------------------------------------------------------------------------- #


class BuildError(Exception):
    """One (repository, ref) could not be turned into a site.

    `detail` is already short enough for the state file. `swap` tells the caller
    which half failed: producing the site (the previous one keeps serving, the
    run is still a success) or publishing it (the served tree may now be missing
    a pair, so the run exits non-zero and Kubernetes shows the failure).
    """

    def __init__(self, detail: str, swap: bool = False) -> None:
        super().__init__(detail)
        self.detail = detail
        self.swap = swap


TEMPLATE_PATH = Path(__file__).resolve().with_name("mkdocs.yml.tpl")

# Zensical requires `docs_dir` and `site_dir` to be relative to the config file
# and inside that project root, and it writes its cache there too. The checkout
# is disposable and nginx never serves it, so the config and the built site live
# beside the repository files and the finished site is moved out to staging.
BUILD_CONFIG_NAME = ".docs-site-build.yml"
BUILD_SITE_DIR_NAME = ".site"


def _yaml_escaped(value: str) -> str:
    """`value` as the inside of a double-quoted YAML scalar.

    The template wraps every substitution in quotes. A backslash or a quote in
    one of them would end the scalar early and turn a site build into a parse
    error nobody can read.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render_config(destination: Path, site_name: str, docs_dir: Path, site_dir: Path) -> Path:
    """Render `mkdocs.yml.tpl` to `destination` and return it.

    Used only for a repository that carries no `mkdocs.yml` of its own: the
    common case, where a `docs/` folder is all a repository has to provide. Both
    directories are relative to the config, as Zensical requires.
    """
    try:
        body = TEMPLATE_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        raise BuildError(f"cannot read {TEMPLATE_PATH.name}: {exc}") from None

    for placeholder, value in (
        ("{{site_name}}", site_name),
        ("{{docs_dir}}", str(docs_dir)),
        ("{{site_dir}}", str(site_dir)),
    ):
        body = body.replace(placeholder, _yaml_escaped(value))
    if "{{" in body:
        raise BuildError(f"{TEMPLATE_PATH.name} has a placeholder this code does not fill")

    try:
        destination.write_text(body, encoding="utf-8")
    except OSError as exc:
        # The path is the whole message: the caller sees one line in the state
        # file and needs to know which file could not be written.
        raise BuildError(f"cannot write {destination}: {exc}") from None
    return destination


# Variables the render may see. This is an allowlist, not a filter of names that
# look like secrets: a credential called `GITHUB_PAT` or `GH_APP` matches no
# such pattern, and the render is the one thing a repository's `mkdocs.yml` is
# parsed by. Since card 845 the whole pod runs as one uid, so a sibling process
# can read the token out of `/proc/1/environ` whatever environment the child is
# given; this list is the barrier that remains, and it has to be a list of what
# the render needs rather than a guess at what it must not have.
BUILD_ENV_KEYS = (
    "REPO_OWNER",
    "REFS",
    "FULL_REBUILD_AGE",
    "SCHEDULE",
    "BUILDER_REVISION",
    "SITE_ROOT",
    "STATE",
    # `zensical` is `/usr/local/bin/zensical` in the image, and `exec` without a
    # PATH searches only `/bin:/usr/bin`, so dropping this breaks every build.
    "PATH",
    # The image sets `C.UTF-8`; the locale decides how filenames and page text
    # are encoded, so it is part of how the site renders.
    "LANG",
)


def build_env() -> dict[str, str]:
    """The environment the render gets: the variables above, and nothing else.

    Zensical does not execute anything from the checkout, so there is no
    repository code to hand an environment to. The allowlist stays anyway: the
    render is fed untrusted files, and a name nobody thought to deny — a PAT, an
    app key, a cloud key — would otherwise pass through untouched. Everything
    absent from `BUILD_ENV_KEYS` is dropped, known credential or not.

    `HOME` and `XDG_CACHE_HOME` are set by `_run_zensical` into the disposable
    checkout, because the image's `HOME` is `/root` and no unprivileged uid can
    write there.
    """
    return {name: os.environ[name] for name in BUILD_ENV_KEYS if name in os.environ}


# The uid and gid the render drops to, when the builder is running as root
# (`nobody`, 65534 in every image that matters). The deployed builder is not
# root — the chart gives the whole pod this uid — so this only applies to a
# person running the script by hand as root. A sibling process of the same uid
# can read `/proc/1/environ` — the builder's own environment, token included —
# no matter what environment the child was given; a different uid cannot open
# that file.
BUILD_UID = 65534
BUILD_GID = 65534


def build_identity() -> tuple[int, int] | None:
    """The uid/gid to drop to for the render child, or None when the parent is not root.

    Only root can change uid. The chart runs this script as one unprivileged uid
    and renders as that same uid, which is the whole point of the pod's
    security context; a root run keeps the drop so a checkout cannot read the
    token out of the parent's `/proc/1/environ`.
    """
    if os.geteuid() != 0:
        return None
    return BUILD_UID, BUILD_GID


class _ConfigLoader(yaml.SafeLoader):
    """`SafeLoader` that keeps the payload of a tag it does not know.

    A MkDocs-format config may carry a Python object tag (`!!python/name:...`),
    which `SafeLoader` refuses because plain data does not have such a value.
    Zensical reads the file, so the tag is not a reason to stop reading it: the
    payload is taken as it stands, and only a few keys are ever looked at.
    """


def _keep_unknown_tag(loader: yaml.SafeLoader, tag: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


_ConfigLoader.add_multi_constructor("", _keep_unknown_tag)


def _parse_text(text: str) -> dict[str, Any] | None:
    """`text` as a YAML mapping, or None when it does not parse to one."""
    try:
        parsed = yaml.load(text, Loader=_ConfigLoader)
    except yaml.YAMLError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_config(config: Path) -> dict[str, Any] | None:
    """`config` as a mapping, or None when it cannot be read or is not one."""
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return _parse_text(text)


def declared_docs_dir(config: Path) -> str | None:
    """The `docs_dir` in `config`, as the builder reads it, or None.

    None covers every case this function has no better answer for than the
    builder does: a file it cannot read, YAML it cannot parse, a document that
    is not a mapping, and a `docs_dir` that is missing or not a scalar.
    """
    parsed = _parse_config(config)
    if parsed is None:
        return None
    declared = parsed.get("docs_dir")
    if declared is None or isinstance(declared, (dict, list)):
        return None
    return declared if isinstance(declared, str) else str(declared)


def declared_theme(config: Path) -> Any:
    """The `theme` mapping in `config`, or None when the file declares none."""
    parsed = _parse_config(config)
    return parsed.get("theme") if parsed is not None else None


def declared_hooks(config: Path) -> bool:
    """True when `config` declares a non-empty `hooks:` list.

    Zensical has no hook support and ignores the key. A repository that relies
    on a hook would lose it silently, so the pair fails with a reason instead.
    """
    parsed = _parse_config(config)
    return bool(parsed.get("hooks")) if parsed is not None else False


def shared_theme() -> dict[str, Any] | None:
    """The one theme, read from `mkdocs.yml.tpl`.

    The template is the single home of the identity. A repository that brings
    its own `mkdocs.yml` keeps it, but a file that declares no `theme:` gets
    this one, so the look is stated once and a repository does not fall back to
    the generator's default.
    """
    parsed = _parse_config(TEMPLATE_PATH)
    theme = parsed.get("theme") if parsed is not None else None
    return theme if isinstance(theme, dict) else None


# A top-level `site_dir:` line, so a repository that sets one is overridden
# rather than given a duplicate key.
SITE_DIR_LINE = re.compile(r"site_dir[ \t]*:")


def _set_site_dir(text: str) -> str:
    """Point the config's `site_dir` at the builder's own directory.

    A line rewrite, not a parse and re-dump: the file may carry a tag
    (`!!python/name:...`) that a dump cannot reproduce, and reformatting a
    repository's config is not this builder's business.
    """
    line = f'site_dir: "{BUILD_SITE_DIR_NAME}"'
    written: list[str] = []
    replaced = False
    for old in text.splitlines():
        if SITE_DIR_LINE.match(old):
            if not replaced:
                written.append(line)
                replaced = True
            continue  # a second key would not parse as one mapping
        written.append(old)
    if not replaced:
        written.append(line)
    return "\n".join(written) + "\n"


def config_for_build(config: Path, src: Path) -> Path:
    """Write the config Zensical builds from, beside the repository's own.

    The file has to stay in the checkout: Zensical resolves `docs_dir` and
    `site_dir` against the config file, requires both to be inside that project
    root, and writes its cache there. The checkout is disposable and never
    served, so a generated config and the site directory inside it cost nothing;
    the finished site is moved out afterwards.

    Three things change from the repository's file, and nothing else: the site
    directory points at `BUILD_SITE_DIR_NAME`, a non-empty `hooks:` is refused
    because Zensical ignores it, and the shared theme is appended when the file
    declares none.
    """
    try:
        text = config.read_text(encoding="utf-8")
    except OSError as exc:
        raise BuildError(f"cannot read {config.name}: {exc}") from None
    if declared_hooks(config):
        raise BuildError(
            "this repository's mkdocs.yml declares hooks:, which Zensical does not run; "
            "remove the hooks before the site can be published"
        )
    text = _set_site_dir(text)
    if declared_theme(config) is None:
        theme = shared_theme()
        if theme is not None:
            text = (
                text.rstrip("\n")
                + "\n\n"
                + yaml.safe_dump({"theme": theme}, sort_keys=False, allow_unicode=True)
            )
    # The rewrite above is textual, and Zensical only ever sees the result, so a
    # config it cannot take has to fail here, with a reason, rather than as a
    # parse error in the pod log. A root written as a flow mapping (`{...}`) is
    # the case this catches: keys cannot be added to it line by line.
    parsed = _parse_text(text)
    if parsed is None or parsed.get("site_dir") != BUILD_SITE_DIR_NAME:
        raise BuildError(
            f"cannot set site_dir: in {config.name}: its top level has to be a "
            "block mapping, one key per line"
        )
    destination = Path(src) / BUILD_CONFIG_NAME
    try:
        destination.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise BuildError(f"cannot write {destination}: {exc}") from None
    return destination


def check_docs_dir(config: Path, src: Path) -> None:
    """Refuse a repository config whose `docs_dir` leaves the checkout.

    The builder reads the key itself, so this only has to answer one question:
    does the directory it names resolve inside the checkout it came from? An
    absolute `docs_dir: /etc`, or a relative one that walks out with `..`, would
    publish whatever this container can read.

    The key is read by parsing the file as YAML, because the value the builder
    sees is the parsed one: a quoted key, a flow mapping or a block scalar is
    written differently and means the same thing, and a line scan sees three
    forms it does not recognise. A config this function cannot parse is left for
    the build to report. It is a guardrail, not the boundary: what runs is which
    repositories are in scope.
    """
    declared = declared_docs_dir(config)
    if not declared:
        return  # no key, or an empty one: the builder's own default, `docs`

    root = Path(src).resolve()
    try:
        resolved = (Path(declared) if Path(declared).is_absolute() else root / declared).resolve()
    except OSError as exc:
        raise BuildError(f"docs_dir {declared!r}: {exc}") from None
    if resolved != root and not resolved.is_relative_to(root):
        raise BuildError(
            f"docs_dir {declared!r} in the repository's mkdocs.yml resolves outside the "
            f"checkout ({resolved}); refusing to publish anything from it"
        )


def missing_docs(src: Path) -> str | None:
    """Why `src` has nothing to publish, or None when it has documentation.

    A repository with its own `mkdocs.yml` decides for itself where its pages
    live — `docs_dir: documentation` is legal and common — so the gate steps
    aside and lets the build answer. Only a repository without a config is held
    to the `docs/` convention the shared template uses.
    """
    if (Path(src) / "mkdocs.yml").is_file():
        return None
    docs = Path(src) / "docs"
    if not docs.is_dir():
        return "no docs/ directory"
    if next(docs.rglob("*.md"), None) is None:
        return "no Markdown file under docs/"
    return None


def summarize_failure(output: str) -> str:
    """What the builder said, in one readable line for the state file and the index.

    The output is captured whole but stored short. Zensical puts the diagnosis
    first (`Error: ...`), so the start is the part worth keeping; colour escapes
    are removed because they cost characters and read as noise in a table cell.
    """
    clean = ANSI_ESCAPE.sub("", output)
    message = " ".join(clean.split())
    if not message:
        return "the build failed and printed nothing"
    if len(message) > DETAIL_LIMIT:
        message = message[: DETAIL_LIMIT - 2] + " \u2026"
    return message


def _run_zensical(config: Path, src: Path) -> None:
    """Build the site named by `config` inside `src`, or raise `BuildError`.

    The output lands in `src / BUILD_SITE_DIR_NAME`, because Zensical requires
    the site directory to sit inside the project root; `build_site` moves it out
    to staging.

    `--strict` is deliberately absent: a repository that wants warnings to fail
    its build sets `strict: true` in its own `mkdocs.yml`. Putting `-s` here
    would let one broken link in one repository stop that repository from
    publishing for good, with no way to opt out.

    The child still gets a stripped environment and, when the builder is root,
    runs as `nobody` (see `build_identity`): Zensical runs no code from the
    checkout, but a sibling of the same uid could read the token out of
    `/proc/1/environ`. The checkout is made writable for the build user because
    Zensical writes its cache and the site directory there.
    """
    command = ["zensical", "build", "-f", str(config)]
    identity = build_identity()
    if identity is not None:
        # Only a person running this script as root gets here: the deployed
        # builder is not root (the chart sets one unprivileged uid for the whole
        # pod), so its render is already a child of that uid. Handing the
        # checkout to a different one needs a mode change, not `chown` — the
        # script's directory may be read-only — and the child owns everything it
        # creates inside it.
        try:
            os.chmod(src, 0o777)
        except OSError as exc:
            raise BuildError(f"cannot open {src} to the build user: {exc}") from None
    env = build_env()
    # Zensical writes a cache under `$XDG_CACHE_HOME`, and `HOME` in this image
    # is `/root`, which no unprivileged uid can write. Both point into the
    # disposable checkout, whatever uid the build runs as.
    env["HOME"] = str(src)
    env["XDG_CACHE_HOME"] = str(src / ".cache")
    switch: dict[str, object] = {}
    if identity is not None:
        switch = {"user": identity[0], "group": identity[1], "extra_groups": []}
    try:
        subprocess.run(
            command,
            cwd=str(src),  # relative paths resolve as the repository expects
            env=env,
            capture_output=True,
            text=True,
            check=True,
            **switch,
        )
    except FileNotFoundError:
        raise BuildError("zensical is not on PATH") from None
    except subprocess.CalledProcessError as exc:
        text = f"{exc.stderr or ''}\n{exc.stdout or ''}"
        # The state and the index keep one line; the pod log keeps the rest, up
        # to a bound, so diagnosing a build does not mean guessing.
        print(
            f"# zensical exit {exc.returncode}: {scrub(text)[:LOG_DETAIL_LIMIT]}",
            file=sys.stderr,
        )
        detail = summarize_failure(text) or f"zensical build exited {exc.returncode}"
        raise BuildError(detail) from None
    except OSError as exc:
        raise BuildError(f"could not run zensical: {exc}") from None


LANDING_MARKER = "docs-site-landing"


def _page_links(staging: Path) -> list[str]:
    """Every page the build produced, as a link relative to the site root.

    Zensical writes `use_directory_urls: true` by default (`notes.md` becomes
    `notes/index.html`, linked as `notes/`) and a repository's own config may
    turn that off (`notes.html`). Both are read here so the generated landing
    page works either way. The 404 page is the generator's own furniture and is
    not a document.
    """
    links: list[str] = []
    for page in staging.rglob("*.html"):
        relative = page.relative_to(staging)
        if relative.name == "404.html":
            continue
        if relative.name == "index.html":
            if relative.parent == Path("."):
                continue  # the landing page itself, if one exists
            links.append(f"{relative.parent.as_posix()}/")
        else:
            links.append(relative.as_posix())
    return sorted(links)


def _ensure_index(staging: Path, repo: str, ref: str) -> None:
    """Give a finished site a root `index.html`, generating one if the build did not.

    The generator writes `index.html` when the documentation root holds
    `index.md` or `README.md`. Most repositories here have neither: their
    `docs/` opens on `README.md` at best and often on nothing, so the site root
    has no page. Two things then break at once. The served route for the pair
    answers 403 instead of a page, and `published_missing` — which asks whether
    that same file exists — reads a perfectly good site as lost and rebuilds it
    on every run.

    So the builder guarantees the file rather than assuming it. A repository
    that ships its own index keeps it untouched; the generated page only stands
    in, and says so.
    """
    index = staging / "index.html"
    if index.is_file():
        return

    title = html.escape(f"{repo} {ref}")
    links = _page_links(staging)
    if links:
        body = "\n".join(
            f'<li><a href="{html.escape(link)}">{html.escape(link)}</a></li>'
            for link in links
        )
        content = f"<ul>\n{body}\n</ul>"
    else:
        content = "<p>This site has no pages.</p>"
    page = (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f'<meta name="{LANDING_MARKER}" content="no index page in this documentation">\n'
        f"<title>{title} — documentation</title>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{title}</h1>\n"
        "<p>This set of pages has no <code>index.md</code> of its own, so this is the list of "
        "what it contains.</p>\n"
        f"{content}\n"
        "</body>\n"
        "</html>\n"
    )
    try:
        index.write_text(page, encoding="utf-8")
    except OSError as exc:
        raise BuildError(f"cannot write the landing page {index}: {exc}") from None


def _prune_empty_dir(path: Path) -> None:
    """Remove `path` when nothing is left in it.

    The staging and replaced directories exist only to hold one run's
    subdirectories. Once the last of those has been moved out or deleted the
    parent is empty, and `rmdir` is the only call that removes it without ever
    touching a sibling run's contents: it fails on a directory that is not
    empty, and that failure is the expected case, not an error.
    """
    try:
        path.rmdir()
    except OSError:
        pass  # already gone, or another run still has work in it


def _park_failure(
    work_root: Path, pair: str, staging: Path, config: Path | None, rendered: Path | None
) -> None:
    """Keep what a failed build produced under `.failed/`, until the sweep.

    The staging tree is the only place the warning lines and the half-written
    site can be looked at, and the configuration is what most often caused the
    failure, so both are kept. A repository's own `mkdocs.yml` is copied rather
    than moved: the checkout is the caller's and never anything to dispose of on
    the way out. Keeping the wreckage is a convenience; it must never turn into
    a second failure.

    A failure before the build ran — an unrenderable template, a refused
    `docs_dir` — has nothing to keep. Saying so is better than creating an empty
    directory and printing that the wreckage was kept.
    """
    has_site = staging.exists()
    own_config = config is not None and config.is_file()
    has_config = (rendered is not None and rendered.exists()) or own_config
    if not has_site and not has_config:
        print(f"# nothing to keep for {pair}: the build stopped before the site was written")
        return

    failed = work_root / FAILED_DIR_NAME / pair
    try:
        shutil.rmtree(failed, ignore_errors=True)
        failed.mkdir(parents=True, exist_ok=True)
        if has_site:
            os.replace(staging, failed / "site")
        if rendered is not None and rendered.exists():
            os.replace(rendered, failed / "mkdocs.yml")
        elif own_config:
            shutil.copy2(config, failed / "mkdocs.yml")
    except OSError as exc:
        print(f"warning: could not keep the failed build: {exc}", file=sys.stderr)
        return
    print(f"# kept the failed build in {failed}", file=sys.stderr)


def _publish(
    repo: str,
    ref: str,
    staging: Path,
    site_root: Path,
    work_root: Path,
    published: list[str],
) -> Path:
    """Move a finished site into the served tree; return where it landed.

    The target follows the repository's layout, not the pair: a repository that
    publishes one branch is served at `/repo/`, so the path names no branch. A
    repository that gains or loses one therefore moves its whole tree, and
    `prune_sites` removes the shape it left behind.
    """
    target = site_dir(site_root, repo, ref, published)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BuildError(
            f"could not create {target.parent}: {exc}", swap=True
        ) from None

    aside: Path | None = None
    if target.exists() or target.is_symlink():
        aside = (
            work_root
            / REPLACED_DIR_NAME
            / f"{site_path(repo, ref, published)}.{run_id()}"
        )
        # A site path may be two levels, so the aside's parent is made the whole
        # way; a failed run must not lose the previous site to a missing parent.
        try:
            aside.parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(aside, ignore_errors=True)
            os.replace(target, aside)
        except OSError as exc:
            raise BuildError(
                f"could not move the previous site aside: {exc}", swap=True
            ) from None

    try:
        os.replace(staging, target)
    except OSError as exc:
        if aside is not None:
            try:
                os.replace(aside, target)
            except OSError:
                pass  # both failed; the state records the pair as failed
        raise BuildError(
            f"could not publish {target}: {exc} (WORK_ROOT and SITE_ROOT must be on one filesystem)",
            swap=True,
        ) from None

    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)
        _prune_empty_dir(work_root / REPLACED_DIR_NAME)
    return target


def _make_dir(path: Path) -> None:
    """`mkdir -p`, or a `BuildError` naming the directory that could not be made."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BuildError(f"cannot create {path}: {exc}") from None


def build_site(
    repo: str,
    ref: str,
    src: Path,
    site_root: Path,
    work_root: Path,
    published: list[str],
) -> None:
    """Render `src` into the pair's site path, atomically.

    The destination follows `site_path`, so a repository that publishes one
    branch lands at `<site_root>/<repo>/` rather than `<site_root>/<repo>/<ref>/`.

    A repository that carries `mkdocs.yml` at its root is built from that file:
    it owns its documentation, its navigation and its extensions. The builder
    adds what the build needs and the file cannot state portably — the site
    directory — and the shared theme when the file declares none. Everything
    else gets the shared template. The config is data, not code (Zensical runs
    no `hooks:`), but its `docs_dir` must still resolve inside the checkout, and
    a `hooks:` list is refused rather than silently ignored.

    The build happens entirely under `work_root`, which nginx never serves. Only
    a complete site is moved into place, so a failure leaves the previous site
    answering and raises `BuildError` with the builder's own words.
    """
    check_name("repository", repo)
    check_name("ref", ref)
    src, site_root, work_root = Path(src), Path(site_root), Path(work_root)

    pair = f"{repo}__{ref}"
    staging_parent = work_root / STAGING_DIR_NAME / run_id()
    staging = staging_parent / pair
    rendered: Path | None = None
    config: Path | None = None

    try:
        _make_dir(staging_parent)
        own_config = src / "mkdocs.yml"
        if own_config.is_file():
            config = own_config  # the repository's own configuration
            # A `docs_dir` is a filesystem read, and the build would happily
            # publish /etc. Checked before the build, so the pair is `failed`
            # and nothing is written.
            check_docs_dir(config, src)
            build_config = config_for_build(config, src)
        else:
            rendered = render_config(
                src / BUILD_CONFIG_NAME,
                site_name=f"{repo} {ref}",
                docs_dir=Path("docs"),
                site_dir=Path(BUILD_SITE_DIR_NAME),
            )
            config = rendered
            build_config = rendered

        _run_zensical(build_config, src)
        built = src / BUILD_SITE_DIR_NAME
        if not built.is_dir():
            raise BuildError(
                f"zensical reported success but wrote no site to {built}"
            )
        try:
            shutil.move(str(built), str(staging))
        except OSError as exc:
            raise BuildError(f"cannot move the built site into {staging}: {exc}") from None
        _ensure_index(staging, repo, ref)
        _publish(repo, ref, staging, site_root, work_root, published)
    except BuildError as exc:
        _park_failure(work_root, pair, staging, config, rendered)
        raise
    finally:
        # The per-run staging directory holds this pair and nothing else once
        # the site has been moved out of it. `.staging` itself stays behind
        # empty after the last run directory goes, so it is pruned here rather
        # than leaving one empty level per build in the work root.
        shutil.rmtree(staging_parent, ignore_errors=True)
        _prune_empty_dir(work_root / STAGING_DIR_NAME)


# --------------------------------------------------------------------------- #
# The identity and the branch bar
# --------------------------------------------------------------------------- #

# The stylesheet and the mark are published once at /brand/, not once per site: a
# site is served under /<repo>/ or /<repo>/<ref>/, and the same files answer for all of them.
# The chart renders them out of `files/` into the builder ConfigMap, and a
# ConfigMap mounts every key as a file in one directory — so at run time they sit
# next to this script, exactly as they do in the chart.
BRAND_DIR_NAME = "brand"
BRAND_SOURCE_DIR = Path(__file__).resolve().parent
BRAND_FILES = ("ashulab.css", "ashulab-badge.svg", "ashulab-badge-transparent.svg")
BRAND_URL = f"/{BRAND_DIR_NAME}/ashulab.css"

# The bar the builder writes into every page: a way home, the repository, and the
# branch being read. `main` and `develop` are the only branches built, so the bar
# never offers a third. The comments are the marker a restamp removes by, and
# the scan length is where both the stylesheet link and the bar fall.
REFBAR_ATTR = "data-ashulab-refbar"
REFBAR_REFS_ATTR = "data-ashulab-refs"
REFBAR_START = "<!-- ashulab-refbar:start -->"
REFBAR_END = "<!-- ashulab-refbar:end -->"
REFBAR_SCAN = 16384


# --------------------------------------------------------------------------- #
# The served layout
# --------------------------------------------------------------------------- #
#
# A site's path carries the branch only when the repository has more than one.
# `handbook` publishes `main` alone, so its pages answer at `/handbook/` and a URL
# says nothing about branches; `homelab` publishes both, so it keeps
# `/homelab/main/` and `/homelab/develop/`. The two shapes have to be applied in
# five places — the publish, the stamp, the chips, the landing page and the
# presence check — so they are computed once, by `layout_of`, and passed down.
#
# The rule must be *stable*: the URL of a repository may not change shape because
# a single build is having a bad day. A branch counts when a site is there, or was
# there and is being rebuilt over (`failed` with a `built_at`), or when the served
# tree holds one. `absent` never counts: a branch that holds no documentation, and
# a branch that no longer exists, have no site to name.
#
# Three functions answer "which branches does this repository publish", and they
# answer two different questions. The map matters because reading the wrong one is
# a real defect, not a style choice:
#
# - `layout_of` answers *now*: the branches that have a site on the served tree at
#   this moment. `write_index` wants it, because a page links what answers.
# - `planned_layout` answers *when this run is done*: the same list, plus every
#   branch the plan is about to publish for the first time. `execute` wants it,
#   because that is where the run has to put the tree.
# - `plan_run` is the plan itself, and it is answered against `planned_layout` —
#   never `layout_of`. Asking a pair whether it lost its site means asking under
#   the shape the run ends in; under today's shape, the run that gives a
#   repository its second branch finds its first branch's site at the old
#   one-branch path, skips it, and lets `prune_sites` move it aside. That was
#   card `/tasks/1047` (2026-12-01), and the two layouts had been disagreeing in
#   `main` since the collapse landed.


def site_path(repo: str, ref: str, published: list[str]) -> str:
    """Where a pair is served, relative to the site root.

    One published branch takes no segment: `/repo/`. Two or more keep the branch:
    `/repo/ref/`. `published` is the repository's whole list, so a pair missing
    from it has no site of its own and yields the repository's path.
    """
    return repo if len(published) <= 1 else f"{repo}/{ref}"


def site_dir(site_root: Path, repo: str, ref: str, published: list[str]) -> Path:
    """Where a pair's site lives on disk; the served tree mirrors the URL."""
    return Path(site_root) / site_path(repo, ref, published)


def open_ref(published: list[str]) -> str | None:
    """The branch a reader wants first.

    `develop` is the integration branch and the one the documentation is written
    against, so it opens when it has a site, then `main`. A repository that
    publishes neither opens on whatever it has.
    """
    for preferred in ("develop", "main"):
        if preferred in published:
            return preferred
    return sorted(published)[0] if published else None


def layout_of(
    state: dict[str, Any], refs: tuple[str, ...], site_root: Path | None = None
) -> dict[str, list[str]]:
    """Every repository's published branches, in `REFS` order.

    A branch is published when the state says a site is there (`ok`), when one is
    being rebuilt over a previous one (`failed` with a `built_at`), or when the
    served tree holds a site the state has not caught up with — a run killed
    between its two renames leaves exactly that, and the shape must not move
    until the rebuild restores it. `absent` never counts, with or without a
    `built_at`: that branch holds no documentation at all, and a branch that has
    gone is recorded as gone before the tree it left is removed (`execute`). The
    `built_at` half of the old rule kept a vanished branch's URL — and every row
    and link that followed it — in the layout for ever.

    The tree is read in both shapes, because either can be the current one: a
    branch directory, or the repository root for a repository that publishes one
    branch.
    """
    if site_root is None:
        site_root = load_settings().site_root
    site_root = Path(site_root)
    order = {ref: index for index, ref in enumerate(refs)}
    published: dict[str, set[str]] = {}
    recorded: dict[str, set[str]] = {}
    for key, entry in (state.get("refs") or {}).items():
        repo, _, ref = key.partition("/")
        if ref not in order or not isinstance(entry, dict):
            continue
        recorded.setdefault(repo, set()).add(ref)
        if entry.get("status") == "ok" or (
            entry.get("status") == "failed" and entry.get("built_at")
        ):
            published.setdefault(repo, set()).add(ref)

    for repo, candidates in recorded.items():
        repo_dir = site_root / repo
        for ref in candidates:
            if (repo_dir / ref / "index.html").is_file():
                published.setdefault(repo, set()).add(ref)
        # The one-branch shape keeps the site at the repository root. It can only
        # be attributed to a branch when the state names exactly one, otherwise
        # the root index is a leftover of a layout that has already moved.
        only = [ref for ref in candidates if ref in order]
        if len(only) == 1 and (repo_dir / "index.html").is_file():
            published.setdefault(repo, set()).add(only[0])

    return {
        repo: sorted(branches, key=order.__getitem__)
        for repo, branches in sorted(published.items())
        if branches
    }


def brand_stamp() -> str:
    """A short fingerprint of the identity as this build serves it.

    Changes when the stylesheet, the mark or the builder changes, so pages
    stamped by an older identity are rewritten on the next run instead of
    waiting for the daily full rebuild.
    """
    digest = hashlib.sha256(builder_stamp().encode("utf-8"))
    for name in BRAND_FILES:
        try:
            digest.update(BRAND_SOURCE_DIR.joinpath(name).read_bytes())
        except OSError:
            digest.update(name.encode("utf-8"))
    return digest.hexdigest()[:12]


def publish_brand(site_root: Path) -> None:
    """Copy the stylesheet and the mark to `<site_root>/brand/`, skipping what is there.

    Runs before the builds: the landing page and every injected bar link them at
    an absolute path, so they have to answer even on a run that builds nothing.
    A file is rewritten only when its bytes differ, which keeps the served tree
    quiet. A failure is reported and not raised: a missing mark is cosmetic, and
    it must not cost a repository its build.
    """
    target_dir = Path(site_root) / BRAND_DIR_NAME
    try:
        _make_dir(target_dir)
    except BuildError as exc:
        print(f"warning: {exc.detail}", file=sys.stderr)
        return

    for name in BRAND_FILES:
        source = BRAND_SOURCE_DIR / name
        target = target_dir / name
        temporary = target.with_name(f"{name}.{run_id()}.tmp")
        try:
            body = source.read_bytes()
            if target.is_file() and target.read_bytes() == body:
                continue
            temporary.write_bytes(body)
            os.chmod(temporary, 0o644)  # nginx serves as uid 101, not as this process
            os.replace(temporary, target)
        except OSError as exc:
            print(f"warning: cannot publish brand file {name} ({exc})", file=sys.stderr)
        finally:
            temporary.unlink(missing_ok=True)


def _refbar(
    repo: str,
    ref: str,
    published: list[str],
    page_path: str,
    site_root: Path,
    stamp: str,
    layout: dict[str, list[str]],
) -> str:
    """The bar's markup for one page, linking to the same page on the other branch.

    `page_path` is the page's directory inside its site ("" at the root). When
    that page exists on the other branch the chip opens it; when it does not
    — the two branches document different things — the chip opens that branch's
    start page instead of a 404.

    A repository that publishes one branch has nothing to switch between, so the
    nav is left out whole: one chip naming the only branch is furniture, and the
    bar's other job — the way home and the repository's name — stays.
    """
    chips: list[str] = []
    for name in published:
        if name == ref:
            chips.append(
                f'<span class="ashulab-refbar__ref" aria-current="true">{html.escape(name)}</span>'
            )
            continue
        same_page = (
            not page_path
            or (
                site_dir(site_root, repo, name, layout.get(repo, published))
                / page_path
                / "index.html"
            ).is_file()
        )
        target = page_path if same_page else ""
        href = f"/{site_path(repo, name, layout.get(repo, published))}/" + (
            f"{target}/" if target else ""
        )
        hint = "this page" if same_page else "its start page"
        chips.append(
            f'<a class="ashulab-refbar__ref" href="{html.escape(href)}"'
            f' title="{html.escape(hint)} on {html.escape(name)}">{html.escape(name)}</a>'
        )

    nav = ""
    if len(published) > 1:
        nav = (
            '<nav class="ashulab-refbar__refs" aria-label="Documentation branch">'
            '<span class="ashulab-refbar__label">branch</span>'
            + "".join(chips)
            + "</nav>\n"
        )

    return (
        f"{REFBAR_START}\n"
        f'<div class="ashulab-refbar" {REFBAR_ATTR}="{stamp}"'
        f' {REFBAR_REFS_ATTR}="{html.escape(",".join(published))}">\n'
        '<div class="ashulab-refbar__inner">\n'
        '<a class="ashulab-refbar__home" href="/">'
        '<span class="ashulab-refbar__word">AshuLab </span>docs</a>\n'
        f'<span class="ashulab-refbar__repo">{html.escape(repo)}</span>\n'
        f"{nav}"
        "</div>\n"
        "</div>\n"
        f"{REFBAR_END}\n"
    )


def _stamp_page(
    page: Path,
    repo: str,
    ref: str,
    published: list[str],
    page_path: str,
    site_root: Path,
    stamp: str,
    force: bool,
    layout: dict[str, list[str]],
) -> bool:
    """Put the identity link and the branch bar on one page; True when it was rewritten.

    The first `REFBAR_SCAN` bytes answer "already stamped": the stylesheet link
    is in `<head>` and the bar follows `</header>`. Reading only that prefix
    keeps an idle run cheap on a tree of a few thousand pages; the whole file is
    read only when something has to change.
    """
    try:
        with page.open("rb") as handle:
            prefix_bytes = handle.read(REFBAR_SCAN)
            if not force:
                prefix = prefix_bytes.decode("utf-8", "ignore")
                if (
                    f'{REFBAR_ATTR}="{stamp}"' in prefix
                    and f'{REFBAR_REFS_ATTR}="{",".join(published)}"' in prefix
                    and BRAND_URL in prefix
                ):
                    return False
            raw = prefix_bytes + handle.read()
    except OSError as exc:
        print(f"warning: cannot read {page} ({exc})", file=sys.stderr)
        return False

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        # A page that is not UTF-8 is not something the build produced; rewriting it
        # would replace its bytes with replacement characters.
        print(f"warning: {page} is not UTF-8; left as it is", file=sys.stderr)
        return False

    original = text
    if REFBAR_START in text:
        # An older stamp: remove its bar whole, so the page never stacks two.
        text = re.sub(
            re.escape(REFBAR_START) + r".*?" + re.escape(REFBAR_END) + r"\s*",
            "",
            text,
            count=1,
            flags=re.S,
        )

    if BRAND_URL not in text.split("</head>", 1)[0]:
        head_end = text.find("</head>")
        if head_end != -1:
            text = (
                text[:head_end]
                + f'<link rel="stylesheet" href="{BRAND_URL}">\n'
                + text[head_end:]
            )

    bar = _refbar(repo, ref, published, page_path, site_root, stamp, layout)
    header_end = text.find("</header>")
    if header_end != -1:
        cut = header_end + len("</header>")
        text = text[:cut] + "\n" + bar + text[cut:]
    else:
        body = re.search(r"<body[^>]*>", text)
        if body is None:
            print(
                f"warning: no header or body to carry the branch bar in {page}",
                file=sys.stderr,
            )
            return False
        text = text[: body.end()] + "\n" + bar + text[body.end() :]

    if text == original:
        return False

    temporary = page.with_name(f"{page.name}.{run_id()}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.chmod(temporary, 0o644)
        os.replace(temporary, page)
    except OSError as exc:
        print(f"warning: cannot stamp {page} ({exc})", file=sys.stderr)
        return False
    finally:
        temporary.unlink(missing_ok=True)
    return True


def planned_layout(
    state: dict[str, Any],
    refs: tuple[str, ...],
    decisions: list["Decision"],
    site_root: Path | None = None,
) -> dict[str, list[str]]:
    """Every repository's published branches once this run is done.

    The shape has to be the run's *end* state, not the one it starts in: a
    repository whose `develop` is about to publish for the first time moves its
    whole tree in this very run, and deciding the path branch by branch would
    leave `main` at the old place. So a branch counts when it already has a site,
    or when this run is about to build one — `absent` never counts, since that
    branch holds no documentation at all.
    """
    layout = layout_of(state, refs, site_root)
    for decision in decisions:
        if decision.action != "build":
            continue
        grouped = layout.setdefault(decision.repo, [])
        if decision.ref not in grouped:
            grouped.append(decision.ref)
    order = {ref: index for index, ref in enumerate(refs)}
    return {
        repo: sorted(branches, key=order.__getitem__)
        for repo, branches in sorted(layout.items())
    }


def prune_sites(
    site_root: Path,
    state: dict[str, Any],
    layout: dict[str, list[str]],
    rebuilt: set[str],
    aside_root: Path,
) -> list[tuple[str, Path]]:
    """Move a repository's whole tree aside when its published shape has changed.

    A layout is one question with one answer, so a repository that publishes one
    branch answers at `<repo>/` and one that publishes several at `<repo>/<ref>/`.
    The other shape is what a previous run left behind, and it is the trap this
    card exists to remove: `/handbook/main/` must stop answering once `/handbook/`
    is the site, and `/handbook/` must stop answering once `main` and `develop`
    both publish.

    The old path cannot be told from a page's own directory by looking at the
    tree — a page in a directory called `main` renders to `<repo>/main/index.html`,
    exactly like a leftover branch directory. So the shape each pair was
    published at is recorded in the state (`path`), and the comparison is against
    that record. When it moves, the repository's tree goes aside whole, because
    a partial removal is what leaves the stale page behind.

    That record is new, and every state on the cluster predates it, so a pair
    with no `path` has to be answered another way — or the first layout move
    after deploy is never pruned. The one thing the tree *can* be asked is
    whether the repository answers at its own root: only the one-branch shape
    writes `<repo>/index.html`, so a planned layout with two branches and an
    index at the root is a leftover of the one-branch shape, and the tree has
    moved. The other direction is deliberately not guessed at, because there
    `_publish` already renames the whole old tree and guessing would be the
    removal of a live site rather than of a stale one.

    It is *moved*, not deleted, and before the builds: the tree must be gone
    before anything is published into it, but a build that then fails would
    leave the repository answering nothing at all. The caller puts the aside
    back when the run published nothing for that repository, which is the same
    bargain `_publish` strikes with its own aside.

    `layout` is the shape the run is *going* to have, and `rebuilt` the
    repositories it is publishing: a repository nothing is rebuilding keeps
    serving what it has, so its tree is left alone. Returns `(repo, aside)`
    pairs for the caller to finish with.
    """
    site_root = Path(site_root)
    aside_root = Path(aside_root)
    pruned: list[tuple[str, Path]] = []
    for repo, published in sorted(layout.items()):
        try:
            check_name("repository", repo)
        except ConfigError:
            continue
        if repo not in rebuilt:
            continue
        # Compare per pair: where it was published, against where it belongs now.
        # A state written before `path` was recorded has no record to compare, so
        # that case falls through to the one question the tree does answer.
        stale = False
        known = False
        for ref in published:
            entry = (state.get("refs") or {}).get(f"{repo}/{ref}") or {}
            recorded = _safe_site_path(entry.get("path"))
            if recorded:
                known = True
                if recorded != site_path(repo, ref, published):
                    stale = True
                    break
        if not known and len(published) > 1:
            # No record to compare, so ask the tree the one question it answers:
            # an index at the repository root belongs to the one-branch shape,
            # and a two-branch layout has no use for it. `_publish` renames only
            # the branch tree, so without this the root index outlives the move
            # and nginx serves a page the landing page does not link.
            stale = (site_root / repo / "index.html").is_file()
        if not stale:
            continue
        repo_dir = site_root / repo
        if not repo_dir.is_dir():
            continue
        aside = aside_root / f"{repo}.{run_id()}"
        try:
            aside.parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(aside, ignore_errors=True)
            os.replace(repo_dir, aside)
        except OSError as exc:
            print(f"warning: could not move {repo_dir} aside ({exc})", file=sys.stderr)
            continue
        pruned.append((repo, aside))
        print(
            f"# moved {repo} aside: its shape changed to "
            f"{sorted(site_path(repo, ref, published) for ref in published)}"
        )
    return pruned


def remove_pair_site(
    site_root: Path,
    repo: str,
    ref: str,
    entry: dict[str, Any],
    layout: dict[str, list[str]],
) -> bool:
    """Remove the tree one absent pair published; True when none of it remains.

    A branch that goes away, and a branch that drops its `docs/`, must stop
    answering: a site left in the served tree is a page nobody maintains, and
    `layout_of` counts a tree it finds whatever the state says, so it would also
    keep the branch in every URL shape. The tree is where the pair was last
    published, which is the recorded `path`; a state written before that field
    existed is answered from the run's layout when the pair is in it — the
    repository root for a one-branch shape, `<repo>/<ref>` when it has more.

    A pair with neither a record nor a place in the layout owns no tree this run
    can identify, so nothing is touched: a directory named after a branch may be
    a page's own directory, and deleting a page because a branch shares its name
    is worse than leaving a stale tree for `prune_sites` to move.

    A recorded path at the repository root is only removed when no other branch
    of that repository is published: otherwise the root is also the directory
    the surviving branch's tree lives under, and removing it would take every
    page of that branch at once, before its own build has published. Leaving it
    means the collapsed URL serves the vanished pair's old tree until the
    survivor is rebuilt — on its head moving, or on the daily full rebuild —
    because a stale root sitting at the shape path reads as present to
    `published_missing`. That is the better trade of the two. Returns False when
    a removal failed, so the caller keeps the entry; True otherwise, including
    when the pair has no tree at the served shape.
    """
    site_root = Path(site_root)
    try:
        check_name("repository", repo)
        check_name("ref", ref)
    except ConfigError:
        # A name this builder would never publish cannot name a tree of its own.
        return True
    published = layout.get(repo) or []
    recorded = _safe_site_path(entry.get("path"))
    if recorded:
        parts = recorded.split("/")
        if parts[0] != repo or (len(parts) == 2 and parts[1] != ref):
            # The state names another pair's tree, which no run publishes for
            # this one: a hand-edited or corrupt entry may not steer a removal
            # into a neighbour's site. Fall back to the run's layout instead.
            recorded = ""
    if recorded:
        if "/" not in recorded and any(other != ref for other in published):
            return True
        target = site_root / recorded
    elif ref in published:
        target = site_dir(site_root, repo, ref, published)
    else:
        return True
    return _remove_tree(target, f"{repo}/{ref}")


def _remove_tree(target: Path, label: str) -> bool:
    """Remove a tree, or a symlink standing where one belongs; True when gone.

    `rmtree` refuses a symlink, so a link is unlinked instead of retried for
    ever. A target that is neither is already gone. False is a removal that
    failed, which the caller answers by keeping the state entry so the next run
    tries again.
    """
    if target.is_symlink():
        try:
            target.unlink()
        except OSError as exc:
            print(
                f"warning: could not remove {target} ({scrub(str(exc))})",
                file=sys.stderr,
            )
            return False
        print(f"# removed {label} -> {target} (symlink)")
        return True
    if not target.is_dir():
        return True
    try:
        shutil.rmtree(target)
    except OSError as exc:
        print(f"warning: could not remove {target} ({scrub(str(exc))})", file=sys.stderr)
        return False
    print(f"# removed {label} -> {target}")
    return True


def stamp_sites(
    site_root: Path,
    refs: tuple[str, ...],
    stamp: str,
    touched: set[str] | None = None,
    layout: dict[str, list[str]] | None = None,
) -> int:
    """Put the identity and the branch bar on every published page; returns how many.

    Runs over the served tree, not the checkout: the link a chip offers has to
    exist, and only the served tree knows which pages a branch actually has.
    A page already carrying this stamp and this repository's published branches
    is left alone, so a run with nothing to build costs one small read per page.

    A repository is `touched` when this run rebuilt one of its branches: the
    other branch's chips then point into a tree whose page list may have
    changed, so its pages are rewritten even though their stamp still matches.

    `layout` is the state's answer for which branches have a site, and it is what
    makes a single-branch repository sit one level up. Without it the tree is
    read for the directories that hold an index, which is the same answer for a
    site that is actually there.
    """
    touched = touched or set()
    site_root = Path(site_root)
    known = layout or {}
    written = 0
    try:
        candidates = sorted(site_root.iterdir())
    except OSError as exc:
        print(f"warning: cannot list {site_root} ({exc})", file=sys.stderr)
        return 0

    for repo_dir in candidates:
        if not repo_dir.is_dir() or repo_dir.name == BRAND_DIR_NAME:
            continue
        try:
            repo = check_name("repository", repo_dir.name)
        except ConfigError:
            continue
        published = (
            [ref for ref in known[repo]]
            if repo in known
            else [ref for ref in refs if (repo_dir / ref / "index.html").is_file()]
        )
        if not published:
            continue
        for ref in published:
            base = site_dir(site_root, repo, ref, published)
            if not (base / "index.html").is_file():
                continue
            for page in sorted(base.rglob("index.html")):
                page_path = page.parent.relative_to(base).as_posix()
                if page_path == ".":
                    page_path = ""
                if _stamp_page(
                    page,
                    repo,
                    ref,
                    published,
                    page_path,
                    site_root,
                    stamp,
                    repo in touched,
                    known,
                ):
                    written += 1
    return written


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #


def entry_digest(sha: str | None, etag: str | None) -> str:
    """A short fingerprint binding a stored sha to the ETag it came with.

    A `304` proves the head still matches the ETag, but it does not carry the
    sha, so the run has to trust the sha it recorded earlier. The digest makes
    that trust checkable: when the two no longer agree the entry is not the one
    this ETag was issued for, and it is re-read unconditionally instead of being
    skipped on it. This guards a torn or hand-edited state file, not somebody
    deliberately rewriting both fields.
    """
    material = f"{sha or ''}\n{etag or ''}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:16]


def _builder_source() -> Path:
    return Path(__file__).resolve()


def builder_stamp() -> str:
    """A short fingerprint of the builder that produced a state file.

    The failure counter bounds retries *per builder*: five failing runs say the
    repository is broken, but they say nothing about the next version of this
    deployment, and a deployment defect is exactly the kind of failure that looks
    like a repository's. When the stamp in the state differs, every `failed`
    pair is retried once — the deploy is the change that could fix it, and no
    head has moved.

    The fingerprint covers the script and `BUILDER_REVISION`, which the chart
    bumps when the build *environment* changes (capabilities, mounts, image).
    Both matter: on 2026-11-17 the script was right and the pod's capabilities
    were not, and only a manifest change could fix it.
    """
    try:
        material = _builder_source().read_bytes()
    except OSError:
        material = b""
    revision = os.environ.get("BUILDER_REVISION", "").strip()
    return hashlib.sha256(material + b"\0" + revision.encode("utf-8")).hexdigest()[:12]


def empty_state() -> dict[str, Any]:
    return {"refs": {}, "last_full": None, "invisible": [], "builder": None}


def failure_count(entry: dict[str, Any]) -> int:
    """How many runs in a row have failed on this pair, as the entry records it."""
    value = entry.get("failures")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _safe_site_path(value: Any) -> str:
    """A recorded publish path, or `""` when it is not one this builder wrote.

    The path is `<repo>` or `<repo>/<ref>`, both names already checked when they
    are used. Anything else — a third segment, a `..`, a non-string — is dropped:
    the value is compared against the live layout and a match is what permits a
    repository's tree to be removed.
    """
    if not isinstance(value, str) or not value:
        return ""
    parts = value.split("/")
    if len(parts) > 2:
        return ""
    for part in parts:
        try:
            check_name("segment", part)
        except ConfigError:
            return ""
    return value


def clean_state(raw: Any) -> dict[str, Any]:
    """Accept an old or partly written state file without trusting its shape.

    Names are checked here, not only where they are used. A hand-edited key such
    as `/main`, or a bogus string in `invisible`, would otherwise raise
    `ConfigError` while the plan is built — before `save_state` runs — so the
    offending entry would never be rewritten and every future run would die the
    same way. One bad entry costs that entry.
    """
    state = empty_state()
    if not isinstance(raw, dict):
        return state

    refs = raw.get("refs")
    if isinstance(refs, dict):
        for key, entry in refs.items():
            if not isinstance(key, str) or not isinstance(entry, dict):
                continue
            repo, _, ref = key.partition("/")
            try:
                check_name("repository", repo)
                check_name("ref", ref)
            except ConfigError as exc:
                print(f"warning: dropping state entry {key!r} ({exc})", file=sys.stderr)
                continue
            state["refs"][key] = {
                "sha": entry.get("sha") if isinstance(entry.get("sha"), str) else None,
                "etag": entry.get("etag")
                if isinstance(entry.get("etag"), str)
                else None,
                "digest": entry.get("digest")
                if isinstance(entry.get("digest"), str)
                else None,
                "built_at": entry.get("built_at")
                if isinstance(entry.get("built_at"), str)
                else None,
                "status": entry.get("status")
                if entry.get("status") in {"ok", "absent", "failed"}
                else "failed",
                "detail": entry.get("detail")
                if isinstance(entry.get("detail"), str)
                else "",
                # Where the pair was last published. A value that is not one or
                # two safe segments is dropped rather than trusted: it feeds the
                # comparison that decides what gets removed, so `../` must never
                # arrive here from a hand-edited state file.
                "path": _safe_site_path(entry.get("path")),
                "failures": failure_count(entry),
            }

    if isinstance(raw.get("last_full"), str):
        state["last_full"] = raw["last_full"]

    if isinstance(raw.get("builder"), str):
        state["builder"] = raw["builder"]

    invisible = raw.get("invisible")
    if isinstance(invisible, list):
        kept: set[str] = set()
        for name in invisible:
            if not isinstance(name, str):
                continue
            try:
                check_name("repository", name)
            except ConfigError as exc:
                print(
                    f"warning: dropping invisible entry {name!r} ({exc})",
                    file=sys.stderr,
                )
                continue
            kept.add(name)
        state["invisible"] = sorted(kept)

    return state


def load_state(path: Path) -> dict[str, Any]:
    try:
        return clean_state(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return empty_state()
    except (OSError, ValueError) as exc:
        print(f"warning: state file unusable, starting fresh ({scrub(str(exc))})", file=sys.stderr)
        return empty_state()


def run_id() -> str:
    """A per-process namespace: two runs never share a work or temp path."""
    global _RUN_ID
    if _RUN_ID is None:
        _RUN_ID = f"{os.getpid()}-{os.urandom(4).hex()}"
    return _RUN_ID


def save_state(path: Path, state: dict[str, Any]) -> None:
    """Write through a temporary file so a half-written state never exists.

    The temporary is named after the run, so two runs writing at the same moment
    each finish a complete JSON document and the last `os.replace` wins; neither
    can observe or truncate the other's half-written file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{run_id()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def sweep_stale(settings: Settings, max_age: int = WORK_SWEEP_SECONDS) -> None:
    """Delete work trees and state temporaries left by runs that are gone.

    A run killed mid-download would otherwise leave a full checkout of a private
    repository on the volume for good. Only entries older than `max_age` are
    removed, so a concurrent run — which is younger than any run's deadline — is
    never touched, with the caveat that a run which outlives `max_age` is exactly
    the case the CronJob's deadline is there to prevent.
    """
    cutoff = time.time() - max_age

    # The earlier layout put the work tree under the served directory, where a
    # kill mid-run published a private checkout. Nothing writes there now, so
    # whatever is found is a corpse and goes on sight rather than on age.
    legacy = settings.site_root / LEGACY_WORK_DIR_NAME
    if legacy.exists() or legacy.is_symlink():
        if legacy.is_dir() and not legacy.is_symlink():
            shutil.rmtree(legacy, ignore_errors=True)
        else:
            legacy.unlink(missing_ok=True)
        print(f"# removed legacy work tree left under the site root: {legacy}")

    try:
        entries = list(settings.work_root.iterdir())
    except OSError:
        entries = []
    # Second line of defence. `load_settings` refuses a work root that holds the
    # served tree, but the sweep is the operation that turns a bad path into a
    # deleted site, so it also refuses to touch anything named like the served
    # tree or the state file, whatever the roots say.
    served = settings.site_root.resolve()
    state_file = settings.state_path.resolve()
    guarded_names = {served.name, state_file.name}
    for entry in entries:
        try:
            if entry.name in guarded_names:
                continue
            resolved = entry.resolve()
            if resolved == served or resolved == state_file or resolved.is_relative_to(served):
                continue
            if entry.lstat().st_mtime >= cutoff:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        except OSError:
            continue

    try:
        temporaries = list(settings.state_path.parent.glob(f"{settings.state_path.name}.*.tmp"))
    except OSError:
        temporaries = []
    for entry in temporaries:
        try:
            if entry.lstat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


def repo_of(key: str) -> str:
    return key.split("/", 1)[0]


def full_rebuild_due(state: dict[str, Any], age: int, forced: bool) -> bool:
    if forced:
        return True
    last = state.get("last_full")
    if not isinstance(last, str):
        return True
    try:
        moment = datetime.fromisoformat(last.replace("Z", "+00:00"))
    except ValueError:
        return True
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).total_seconds() > age


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Decision:
    repo: str
    ref: str
    action: str  # "build" | "skip" | "absent" | "failed"
    sha: str | None = None
    etag: str | None = None
    detail: str = ""

    @property
    def key(self) -> str:
        return f"{self.repo}/{self.ref}"

    def line(self) -> str:
        if self.action == "build":
            return f"build {self.key} {self.sha}"
        if self.action == "failed":
            return f"failed {self.key} {self.detail}"
        return f"{self.action} {self.key}"


def published_missing(
    repo: str, ref: str, layout: dict[str, list[str]] | None = None
) -> bool:
    """True when the pair's published index page is not in the served tree.

    A swap renames the old site aside and then moves the new one in. A process
    killed between the two leaves the pair with no site at all, and the aside
    under `WORK_ROOT/.replaced` is erased by the next sweep — so the loss is
    permanent until somebody notices. Nothing else would notice it: the state
    still says `ok` with the same sha, so a daily `--full` rebuild skips the
    pair on the second pass. The served index is therefore the fact the state is
    checked against at the start of every run, which also heals a site somebody
    deleted by hand and costs one `stat` per pair.

    `index.html` is the marker because `build_site` guarantees one: a site whose
    documentation has no index page of its own gets a generated one before it is
    published. Looking for any other file would make the answer depend on the
    repository's documentation layout.

    The site path depends on how many branches the repository publishes, so a
    repository that gains or loses one has its site in the other shape. `layout`
    is the answer the run already has, which is what makes a collapsed layout
    read as a lost site and rebuild it. Without a layout, the answer is "missing
    only when neither shape holds an index": the two shapes are the only places a
    site is ever published, so looking in both can report a present site but can
    never invent a lost one — and rebuilding is the safe direction to be wrong in,
    while skipping a lost site leaves it missing for good.
    """
    try:
        settings = load_settings()
        check_name("repository", repo)
        check_name("ref", ref)
    except ConfigError:
        return False
    published = (layout or {}).get(repo)
    shapes = [published] if published is not None else [[], [ref]]
    for shape in shapes:
        if (site_dir(settings.site_root, repo, ref, shape) / "index.html").is_file():
            return False
    return True


@dataclass(frozen=True)
class Head:
    """What one conditional head check answered, before any layout is applied.

    The probe is the expensive half (a request, subject to a rate limit), and its
    answer does not depend on the served layout. Splitting it out is what lets the
    plan be answered more than once without asking GitHub again — see `plan_run`.
    """

    repo: str
    ref: str
    action: str  # "fetch" | "absent" | "failed"
    sha: str | None = None
    etag: str | None = None
    detail: str = ""
    trusted: bool = False  # the stored sha and etag were recorded together


def probe_head(repo: str, ref: str, stored: dict[str, Any]) -> Head:
    """Ask GitHub once for the head of `ref`; never applies a layout."""
    # `If-None-Match` is only worth sending for an entry whose sha and etag were
    # recorded together: a 304 answers with nothing but "still the same", so a
    # sha that lost its etag would be handed straight back without ever being
    # compared to a head. An entry without a digest, or with a mismatched one,
    # is read unconditionally instead.
    trusted = bool(stored) and stored.get("digest") == entry_digest(
        stored.get("sha"), stored.get("etag")
    )
    try:
        sha, etag, status = head_sha(repo, ref, stored.get("etag") if trusted else None)
    except GithubError as exc:
        return Head(repo, ref, "failed", detail=scrub(exc.message)[:DETAIL_LIMIT])

    if status == "absent":
        return Head(repo, ref, "absent")

    if status == "unchanged":
        # 304: the head is the one already recorded, so the recorded sha stands.
        sha = stored.get("sha")
    return Head(repo, ref, "fetch", sha=sha, etag=etag, trusted=trusted)


def classify(
    head: Head,
    stored: dict[str, Any],
    full: bool,
    retry_failed: bool = False,
    layout: dict[str, list[str]] | None = None,
) -> Decision:
    """Turn one probed head into one action, against the served layout given."""
    repo, ref = head.repo, head.ref
    if head.action == "failed":
        return Decision(repo, ref, "failed", detail=head.detail)
    if head.action == "absent":
        return Decision(repo, ref, "absent")

    sha, etag = head.sha, head.etag
    # `absent` no longer means only "no such branch": a branch that carries no
    # `docs/` is absent too, with its head recorded. Forcing a rebuild on every
    # `absent` entry would therefore re-download every repository without docs
    # once a minute, forever. A branch that appears is caught by the sha
    # comparison instead (the stored sha is None), and a repository that adds
    # `docs/` does so in a commit, which moves the sha.
    #
    # `failed` is retried at once — a network blip heals on the next run — but
    # only for the first `FAILURE_LIMIT` attempts. Past that the failure is the
    # repository's (a config the build cannot parse, a docs_dir that was refused),
    # and nothing but the head moving can change the answer. `retry_failed` is
    # the exception: a new build of this script retries them once, because the
    # failure may have been the script's (see `builder_stamp`).
    stuck = (
        stored.get("status") == "failed"
        and failure_count(stored) >= FAILURE_LIMIT
        and not retry_failed
    )
    # A pair that has published before and whose published index is now missing
    # lost its site to something other than its own build: a swap killed between
    # its two renames, a failed swap whose restore failed, a site deleted by
    # hand. The guard names the two entries that keep a site — `ok`, and `failed`
    # over a previous build — which is `layout_of`'s own membership rule, so the
    # answer cannot vary with a layout the pair is not already in. A branch that
    # holds no documentation is not rebuilt: `absent` never keeps a site, and
    # its own head check drives it. Without the `failed` half, a swap failure
    # that recorded `failed` would walk the counter to the limit and then wait
    # forever for a head that nothing in the repository will move.
    lost = (
        stored.get("status") == "ok"
        or (stored.get("status") == "failed" and stored.get("built_at"))
    ) and published_missing(repo, ref, layout)
    rebuild = (
        full
        or not head.trusted
        or not isinstance(sha, str)
        or stored.get("sha") != sha
        or (stored.get("status") == "failed" and not stuck)
        or lost
    )
    return Decision(repo, ref, "build" if rebuild else "skip", sha=sha, etag=etag)


def decide(
    repo: str,
    ref: str,
    stored: dict[str, Any],
    full: bool,
    retry_failed: bool = False,
    layout: dict[str, list[str]] | None = None,
) -> Decision:
    """One conditional head check, turned into one action."""
    head = probe_head(repo, ref, stored)
    return classify(head, stored, full, retry_failed, layout)


def plan_run(
    repos: list[str],
    refs: tuple[str, ...],
    state: dict[str, Any],
    full: bool,
    retry_failed: bool = False,
    site_root: Path | None = None,
) -> list[Decision]:
    """The plan, answered against the layout the run ends in.

    The layout decides where a pair's site lives, and `classify` reads it for one
    question — whether a pair that published before has lost its site. So the
    plan has to be answered against the layout the run is *going* to have:
    `layout_of` is the shape the tree is in now, and on the run that gives a
    repository its second branch, `main` is still at `<repo>/index.html`. Asked
    against today's shape it reads as present, is skipped, and `prune_sites` —
    which correctly uses the end shape — moves its tree aside for `develop` to
    be published into. The site is then missing until the next run (card
    `/tasks/1047`).

    The layout is derived from the plan, and the plan from the layout, so this is
    a fixed point rather than a lookup. Two facts make it cheap to compute:

    - the head check does not depend on the layout, so every head is asked for
      exactly once (`probe_head`) and only the classification is repeated;
    - the layout-varying decisions are exactly the pairs already in `layout_of`,
      so the layout cannot move once they are classified. `classify` asks the
      layout only for the `lost` check, and that check is guarded by "`ok`, or
      `failed` over a previous build" — which is `layout_of`'s own membership
      rule. A pair outside the layout therefore reaches `lost` as false whatever
      the layout is, so its decision cannot vary. Membership moves only by the
      `build` decisions of those non-members, and those are fixed, so the second
      pass computes the same *planned layout* and returns under it.

    Its decisions may differ from the first pass's, which is why the loop must not
    return the first pass: a pair the plan pulls into two branches reads `lost`
    under `[main]` and present under `[main, develop]`, and the second answer is
    the one `execute` publishes against.

    Note the weaker claim is *false*: a branch the plan adds can turn a pair that
    looked present into one that does not, not only the other way. A repository
    serving `<repo>/main/index.html` with no root index — a collapsed one-branch
    tree left by an interrupted run — reads `lost` while the layout is `[main]`
    and present once it becomes `[main, develop]`. That is the right answer both
    times (the site is there, under the new shape), and it changes no decision's
    membership, which is why the argument above holds and that one does not.

    `execute` computes `planned_layout` itself from the decisions it is handed,
    and that is the same function and the same state this used — so the publish
    follows the shape the plan was answered against.
    """
    heads = {
        (repo, ref): probe_head(repo, ref, state["refs"].get(f"{repo}/{ref}") or {})
        for repo in repos
        for ref in refs
    }
    layout = layout_of(state, refs, site_root)
    decisions: list[Decision] = []
    # Two passes suffice (see above); the cap is the branch count so a future
    # change to `lost` or `planned_layout` cannot spin if the invariant breaks.
    for _ in range(len(refs) + 1):
        decisions = [
            classify(
                head,
                state["refs"].get(f"{head.repo}/{head.ref}") or {},
                full,
                retry_failed,
                layout,
            )
            for head in heads.values()
        ]
        planned = planned_layout(state, refs, decisions, site_root)
        if planned == layout:
            return decisions
        layout = planned
    # Only reachable if the invariant above stops holding: answer against the
    # layout the last pass computed, so the plan still matches what `execute`
    # publishes rather than the shape before it.
    return [
        classify(
            head,
            state["refs"].get(f"{head.repo}/{head.ref}") or {},
            full,
            retry_failed,
            layout,
        )
        for head in heads.values()
    ]


def forget_repo(
    state: dict[str, Any], name: str, site_root: Path | None = None
) -> bool:
    """Drop every trace of a repository GitHub says is gone.

    A 404 means nothing is left to serve under that name, so its branches and
    its entry on the index would both be a claim about a repository that no
    longer exists, and its tree would keep answering at `/<repo>/`: no decision
    ever names it, because it is forgotten before the plan, so `execute` never
    reaches the removal it performs for a branch. The whole tree goes, whatever
    shape it was published in and whatever branches it held.

    The rows are dropped only once the tree is gone. A removal that failed keeps
    them, so the next run probes the name again, gets its 404 again and retries;
    dropping them first would leave the state with no memory of a tree that is
    still being served.

    `site_root` is `None` for a caller that may not write — a dry run — which
    still forgets the rows in memory so the plan it prints is the real one.
    """
    keys = [key for key in state["refs"] if repo_of(key) == name]
    if site_root is not None and not remove_repo_site(Path(site_root), name):
        return False
    for key in keys:
        del state["refs"][key]
    print(f"# forgot {name}: GitHub answers 404, so the repository is gone")
    return True


def remove_repo_site(site_root: Path, repo: str) -> bool:
    """Remove everything served under `<repo>/`; True when none of it remains.

    A repository that has gone has no branch left to publish, so the whole
    directory goes rather than one pair's tree. The name is checked first: it
    comes from the state file, and a name this builder would never publish
    cannot name a tree of its own. A symlink where a tree belongs is unlinked,
    as for a pair's tree, because `rmtree` refuses it and the entry would retry
    for ever. Returns False when a removal failed, so the caller keeps the rows
    and the next run retries.
    """
    try:
        check_name("repository", repo)
    except ConfigError:
        return True
    if repo in (BRAND_DIR_NAME, SITES_DIR_NAME):
        # Two fixed names at the top of the served tree belong to the builder,
        # not to a repository. A repository really named either shares the
        # directory (`publish_brand`, `write_index`); taking it away because a
        # state row names it would delete the stylesheet or the catalogue.
        return True
    target = Path(site_root) / repo
    return _remove_tree(target, repo)


def resolve_invisible(
    state: dict[str, Any],
    listed: list[str],
    site_root: Path | None = None,
    remove_sites: bool = True,
) -> list[str]:
    """Repos we used to know that the listing no longer returns.

    The listing is filtered by the token's own visibility, so a repository the
    token lost access to simply disappears. Every name that disappeared is
    probed once: `readable` means it is still ours (a `type=owner` nuance) and
    it is put back in the plan, `refused` means it goes in `invisible` so the
    index can say why its site is frozen, and `gone` means it is forgotten —
    404 is a deletion or a rename, and repeating "not readable by the token"
    about a repository that no longer exists is worse than saying nothing. A
    forgotten repository loses the tree it published, unless the caller may not
    write (`remove_sites=False`, a dry run).

    One 404 is enough to forget, and that is a decision rather than an oversight.
    A fine-grained token answers the same 404 for a repository outside its
    selection as for a repository that is gone, so no guard can tell the two
    apart: a second 404 a run later says the same thing, and an unauthenticated
    lookup proves only that a *public* repository still exists. Several in one
    run is the shape a narrowed token takes, so that case says so on one line
    instead of one line per repository.
    """
    known = {repo_of(key) for key in state["refs"] if isinstance(key, str)}
    known.update(state.get("invisible") or [])
    vanished = sorted(known - set(listed))
    invisible: list[str] = []
    readable_again: list[str] = []
    forgotten: list[str] = []

    for name in vanished:
        try:
            answer = probe_repo(name)
        except (GithubError, ConfigError) as exc:
            # A rate limit or an outage says nothing about the token's visibility,
            # so the previous classification is kept. An unusable name should
            # already have been dropped by `clean_state`; this is the second line
            # of defence, so it cannot end the run either.
            detail = getattr(exc, "message", None) or str(exc)
            print(f"warning: could not probe {name} ({scrub(detail)})", file=sys.stderr)
            if name in (state.get("invisible") or []):
                invisible.append(name)
            continue
        if answer == "readable":
            readable_again.append(name)
        elif answer == "gone":
            if forget_repo(state, name, site_root if remove_sites else None):
                forgotten.append(name)
            elif name in (state.get("invisible") or []):
                # The tree could not be removed. A name with no `refs` rows has
                # this list as its only trace, so dropping it would leave a
                # served tree nothing remembers and no run retries.
                invisible.append(name)
        else:
            invisible.append(name)

    if len(forgotten) > 1:
        # The line names the action, because an alert reads it rather than a person:
        # one repository gone is a deletion, several in one run is a narrowed token.
        names = ", ".join(forgotten)
        print(
            f"# removal burst: {len(forgotten)} repositories forgotten in one run"
            f" ({names}); check that the token still selects them"
        )

    state["invisible"] = sorted(invisible)
    return readable_again


# --------------------------------------------------------------------------- #
# The catalogue page
# --------------------------------------------------------------------------- #

# The catalogue lives at `/sites/`, not at the served tree's root. `/` is the
# front door and the server answers it with a redirect to the handbook, so a
# root `index.html` would shadow that redirect with a page nobody links. The
# catalogue is still the only place a failed build says what broke; it is just
# no longer what a reader meets first.
SITES_DIR_NAME = "sites"

LANDING_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AshuLab documentation</title>
<link rel="icon" href="/brand/ashulab-badge.svg">
<style>
:root {
  --ashu-navy: #0b1220;
  --ashu-raised: #0f1a2b;
  --ashu-cyan: #2dd4ff;
  --ashu-cyan-deep: #0e7490;
  --ashu-paper: #e8eef5;
  --ashu-muted: #93a3b8;
  --ashu-line: rgba(45, 212, 255, .14);
  --ashu-bad: #f58a8a; /* semantic red, not brand: Ashuvidz owns orange and magenta */
}
* { box-sizing: border-box; }
body {
  margin: 0; min-height: 100vh; padding-bottom: 3rem;
  background:
    radial-gradient(80rem 42rem at 15% -12%, #12233f 0%, rgba(11, 18, 32, 0) 60%),
    var(--ashu-navy);
  color: var(--ashu-paper);
  font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Ubuntu, Cantarell, sans-serif;
}
a { color: var(--ashu-cyan); }
a:focus-visible { outline: 2px solid var(--ashu-cyan); outline-offset: 2px; border-radius: 4px; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .88em; }
.wrap { max-width: 64rem; margin: 0 auto; padding: 0 1.25rem; }
.hub { padding: 3.2rem 0 1.4rem; border-bottom: 1px solid var(--ashu-line); }
.hub__brand { display: flex; align-items: center; gap: .85rem; text-decoration: none; }
.hub__mark { flex: none; filter: drop-shadow(0 0 18px rgba(45, 212, 255, .25)); }
.hub__title { margin: 0; font-size: 1.7rem; font-weight: 650; letter-spacing: -.02em; color: var(--ashu-paper); }
.hub__title span { color: var(--ashu-muted); font-weight: 350; }
.hub__lede { margin: 1.1rem 0 0; max-width: 48rem; color: #b9c6d6; font-size: .95rem; }
.meta { margin: .9rem 0 0; color: var(--ashu-muted); font-size: .8rem; font-variant-numeric: tabular-nums; }
main .wrap { padding-top: .4rem; }
h2 {
  margin: 2.2rem 0 .8rem; color: var(--ashu-muted);
  font-size: .72rem; font-weight: 600; letter-spacing: .12em; text-transform: uppercase;
}
.cards { display: grid; gap: .9rem; grid-template-columns: repeat(auto-fill, minmax(19rem, 1fr));
         list-style: none; margin: 0; padding: 0; }
.card {
  border: 1px solid var(--ashu-line); border-radius: 14px; padding: .85rem 1rem 1rem;
  background: linear-gradient(180deg, rgba(45, 212, 255, .05), rgba(45, 212, 255, 0) 45%), var(--ashu-raised);
}
.card__head { display: flex; align-items: baseline; justify-content: space-between; gap: .5rem; }
.card h3 { margin: 0; font-size: 1.05rem; letter-spacing: -.01em; }
.card h3 a { color: var(--ashu-paper); text-decoration: none; }
.card h3 a:hover { color: var(--ashu-cyan); }
.card__count { color: var(--ashu-muted); font-size: .7rem; }
.refs { list-style: none; margin: .65rem 0 0; padding: 0; }
.ref { display: flex; align-items: center; gap: .6rem; padding: .42rem 0;
       border-top: 1px solid rgba(147, 163, 184, .1); }
.ref:first-child { border-top: 0; }
.ref__name { color: var(--ashu-paper); font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
             font-size: .82rem; }
.ref__state { color: var(--ashu-muted); font-size: .78rem; margin-right: auto; overflow: hidden;
              text-overflow: ellipsis; white-space: nowrap; }
.ref__open { border: 1px solid var(--ashu-cyan-deep); border-radius: 999px; color: var(--ashu-cyan);
             flex: none; font-size: .75rem; padding: .08rem .55rem; text-decoration: none; }
.ref__open:hover { background: var(--ashu-cyan); color: var(--ashu-navy); }
.ref--failed .ref__state { color: var(--ashu-bad); }
.ref--absent .ref__state { opacity: .75; }
.empty, .aside { color: var(--ashu-muted); font-size: .85rem; max-width: 52rem; }
footer { margin-top: 2.6rem; padding: 1rem 0 0; border-top: 1px solid var(--ashu-line);
         color: var(--ashu-muted); font-size: .8rem; }
@media (max-width: 34em) { .hub { padding-top: 2rem; } }
</style>
</head>
<body>
<header class="wrap hub">
  <a class="hub__brand" href="/">
    <svg class="hub__mark" viewBox="0 0 512 512" width="46" height="46" aria-hidden="true">
      <circle cx="256" cy="256" r="256" fill="#0b1220"/>
      <g transform="translate(0.50,-3.00) translate(256,256) scale(1.100) translate(-256,-256)"
         stroke="#2dd4ff" stroke-width="28" stroke-linecap="round" stroke-linejoin="round" fill="none">
        <line x1="256" y1="146" x2="146" y2="372"/>
        <line x1="256" y1="146" x2="366" y2="372"/>
        <line x1="185.9" y1="290" x2="326.1" y2="290"/>
      </g>
      <g transform="translate(0.50,-3.00) translate(256,256) scale(1.100) translate(-256,-256)"
         fill="#2dd4ff">
        <circle cx="256" cy="146" r="26"/>
        <circle cx="146" cy="372" r="26"/>
        <circle cx="366" cy="372" r="26"/>
      </g>
    </svg>
    <h1 class="hub__title">AshuLab <span>documentation</span></h1>
  </a>
  <p class="hub__lede">The build catalogue: every repository under the account that carries a
  <code>docs/</code> folder, rendered as a site on its <code>main</code> and <code>develop</code>
  branches. A failed build keeps the previous site answering, and this page is where it says so.</p>
  <p class="meta">@@META@@</p>
</header>
<main class="wrap">
@@BODY@@
</main>
<div class="wrap">
<footer>
  <p>Only <code>main</code> and <code>develop</code> are built, so a page older than its branch is a
  run that has not happened yet. Rebuilt by a Kubernetes CronJob on the schedule
  <code>@@SCHEDULE@@</code>.</p>
</footer>
</div>
</body>
</html>
"""


def _ago(value: str | None) -> str:
    """A stored ISO timestamp as `3 min ago`; the raw value when it is unreadable."""
    if not value:
        return "never"
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    seconds = int((datetime.now(timezone.utc) - moment).total_seconds())
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds // 60} min ago"
    if seconds < 172800:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} d ago"


def _clock(value: str | None) -> str:
    """A stored ISO timestamp as `2026-11-18 00:46 UTC`; the raw value if unreadable."""
    if not value:
        return "never"
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _short(text: str, limit: int = 120) -> str:
    """A build error collapsed to one line short enough for a card."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _catalogue(
    state: dict[str, Any], refs: tuple[str, ...]
) -> list[tuple[str, list[tuple[str, dict[str, Any]]]]]:
    """The state grouped per repository, repositories and branches in display order.

    Branches follow `REFS` (`main` then `develop`), not the alphabet, so the
    page reads the same way as the configuration. A pair whose ref has dropped
    out of `REFS` is left out: it has no site on the served tree any more.
    """
    order = {ref: index for index, ref in enumerate(refs)}
    grouped: dict[str, list[str]] = {}
    for key in state["refs"]:
        repo, _, ref = key.partition("/")
        if ref in order:
            grouped.setdefault(repo, []).append(ref)
    return [
        (
            repo,
            [
                (ref, state["refs"].get(f"{repo}/{ref}") or {})
                for ref in sorted(grouped[repo], key=order.__getitem__)
            ],
        )
        for repo in sorted(grouped)
    ]


def _row_state(entry: dict[str, Any], published: bool) -> tuple[str, str]:
    """The words one pair gets and the mark they carry: `""`, `failed` or `absent`.

    The build's verdict says what the last run did; `published` says whether a
    site is on disk now. A pair recorded `ok` with no site behind it is a swap
    that was killed, and the row says the next run rebuilds it rather than
    offering a link that would 404.
    """
    status = entry.get("status")
    detail = " ".join(str(entry.get("detail") or "").split())
    if status == "ok" and published:
        return "", f"built {_ago(entry.get('built_at'))}"
    if status == "ok":
        return "failed", "site missing — the next run rebuilds it"
    if status == "failed":
        return "failed", "build failed" + (f" — {_short(detail)}" if detail else "")
    if status == "absent":
        return "absent", _short(detail) if detail else "no documentation on this branch"
    if entry:
        return "absent", _short(str(status))
    return "absent", "not built yet"


def _ref_item(
    repo: str,
    ref: str,
    entry: dict[str, Any],
    published: bool,
    shape: list[str],
) -> str:
    """One branch row inside a repository card.

    `published` is the served tree's answer, not the state's: a swap killed
    between its two renames leaves the state saying `ok` with no site behind it,
    and the page must not offer a link that answers 404.

    `shape` is the repository's published branches, which is what decides the
    URL: one takes no segment, more than one keeps it. Passing the whole layout
    with a fallback would render a repository missing from it as the one-branch
    shape, which is the wrong guess for a repository that has two.
    """
    status = entry.get("status")
    detail = " ".join(str(entry.get("detail") or "").split())
    url = f"/{site_path(repo, ref, shape)}/"
    mark, state = _row_state(entry, published)
    css = f" ref--{mark}" if mark else ""
    link = ""
    title = ""
    if status == "ok" and published:
        link = f'<a class="ref__open" href="{url}">Open</a>'
    elif status == "failed":
        title = f' title="{html.escape(detail, quote=True)}"' if detail else ""
        if published:
            link = f'<a class="ref__open" href="{url}">Open last good</a>'
    return (
        f'<li class="ref{css}"><span class="ref__name">{html.escape(ref)}</span>'
        f'<span class="ref__state"{title}>{html.escape(state)}</span>{link}</li>'
    )


def _card(
    repo: str,
    pairs: list[tuple[str, dict[str, Any]]],
    published: set[str],
    layout: dict[str, list[str]],
) -> str:
    """One repository, its branches, and a link to the branch a reader wants first.

    `develop` is the integration branch and the one the documentation is written
    against, so the card's title opens it when it exists, then `main`. The URL
    drops the branch segment when the repository publishes only one.

    The path shape comes from `layout`, never from `published`: `published` says
    which rows have an index on disk this minute, and a pair between builds can
    lag it. Sizing the title's URL from that would link `/repo/` above rows that
    link `/repo/ref/`, so the two would disagree about the same repository.
    """
    shape = layout.get(repo) or sorted(published)
    preferred = open_ref(sorted(published))
    name = html.escape(repo)
    title = (
        f'<a href="/{site_path(repo, preferred, shape)}/">{name}</a>'
        if preferred
        else name
    )
    items = "".join(
        _ref_item(repo, ref, entry, ref in published, shape) for ref, entry in pairs
    )
    count = len(published)
    sites = f"{count} site" + ("" if count == 1 else "s")
    return (
        f'<li class="card"><div class="card__head"><h3>{title}</h3>'
        f'<span class="card__count">{sites}</span></div>\n'
        f'<ul class="refs">\n{items}\n</ul></li>'
    )


def write_index(site_root: Path, state: dict[str, Any]) -> None:
    """Regenerate `<site_root>/sites/index.html`, the catalogue page every repository appears on.

    The page is the only place a reader learns that a repository exists but has
    no documentation, that its last build failed, or that the token cannot see
    it — the three cases where nothing else on the site would say anything. It
    carries no JavaScript and draws the mark inline, so it renders even when no
    build has ever succeeded.

    It is not the front door: `/` redirects to the handbook and this page answers
    at `/sites/`, so it is written one directory down and any catalogue left at
    the root by an older deployment is removed. nginx serves `index.html` for a
    directory, so a page at the root would answer `/` and replace the redirect.

    It is written through a temporary and `os.replace`, so a reader never gets
    half a page, and it is written at the end of a run only: a run that dies
    mid-build leaves the previous index standing, which is a true statement
    about the sites that are actually there.
    """
    try:
        loaded = load_settings()
        schedule, refs = loaded.schedule, loaded.refs
    except ConfigError:
        schedule, refs = ENV_DEFAULTS["SCHEDULE"], ("main", "develop")

    served = layout_of(state, refs, Path(site_root))
    catalogue = _catalogue(state, refs)
    cards: list[str] = []
    published_total = 0
    for repo, pairs in catalogue:
        published = {
            ref
            for ref, _ in pairs
            if (
                site_dir(site_root, repo, ref, served.get(repo, [ref])) / "index.html"
            ).is_file()
        }
        published_total += len(published)
        cards.append(_card(repo, pairs, published, served))

    if cards:
        body = (
            '<h2>Repositories</h2>\n<ul class="cards">\n' + "\n".join(cards) + "\n</ul>"
        )
    else:
        body = (
            '<h2>Repositories</h2>\n<p class="empty">No build has been recorded yet. '
            "The next run fills this page.</p>"
        )

    invisible = sorted(state.get("invisible") or [])
    if invisible:
        names = ", ".join(f"<code>{html.escape(name)}</code>" for name in invisible)
        body += (
            "\n<h2>Not readable by the token</h2>\n"
            f'<p class="aside">{names}: the token cannot see these repositories, so they cannot '
            "be built. A site published earlier still answers.</p>"
        )

    generated = now_iso()
    repositories = len(catalogue)
    sites = f"{published_total} site" + ("" if published_total == 1 else "s")
    owners = f"{repositories} repositor" + ("y" if repositories == 1 else "ies")
    meta = (
        f"{sites} from {owners} · rebuilt every minute · generated "
        f'<time datetime="{html.escape(generated)}">{html.escape(_clock(generated))}</time>'
    )

    page = (
        LANDING_PAGE.replace("@@META@@", meta)
        .replace("@@BODY@@", body)
        .replace("@@SCHEDULE@@", html.escape(schedule))
    )

    target = Path(site_root) / SITES_DIR_NAME / "index.html"
    temporary = target.with_name(f"{target.name}.{run_id()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(page, encoding="utf-8")
        os.chmod(temporary, 0o644)  # nginx serves as uid 101, not as this process
        os.replace(temporary, target)
    except OSError as exc:
        print(
            f"warning: could not write the catalogue page ({scrub(str(exc))})",
            file=sys.stderr,
        )
    finally:
        temporary.unlink(missing_ok=True)

    # A deployment from before the front door wrote its catalogue here. No page
    # links it now and the server answers `/` before it would ever be read, so it
    # is a page a reader could only find by guessing: remove it.
    try:
        (Path(site_root) / "index.html").unlink(missing_ok=True)
    except OSError as exc:
        print(
            f"warning: could not remove the old root catalogue ({scrub(str(exc))})",
            file=sys.stderr,
        )


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #


def execute(
    decisions: list[Decision], state: dict[str, Any], settings: Settings
) -> int:
    """Carry out the plan: fetch and build what was selected, then persist the state.

    One repository's breakage never stops the run, and a build that fails is not
    a run failure: the previous site keeps serving and the state says why. The
    return value is non-zero only when the state could not be written or a
    finished site could not be moved into place, because those are the two ways
    the served tree stops matching what the state claims.
    """
    # Every run unpacks under its own directory, so a run that overruns cannot
    # have its tree removed by the run that follows it.
    run_root = settings.work_root / run_id()
    swap_failed = False

    # The layout is decided once, for the run's end state, and every publish
    # below follows it. A repository whose second branch is publishing for the
    # first time in this run therefore moves its tree *once*, rather than one
    # branch landing at `<repo>/` and the other at `<repo>/<ref>/`.
    layout = planned_layout(state, settings.refs, decisions, settings.site_root)
    rebuilt = {decision.repo for decision in decisions if decision.action == "build"}
    set_aside = prune_sites(
        settings.site_root,
        state,
        layout,
        rebuilt,
        settings.work_root / REPLACED_DIR_NAME,
    )
    put_back: dict[str, Path] = dict(set_aside)
    published_here: set[str] = set()

    for decision in decisions:
        key = decision.key
        stored = state["refs"].get(key) or {}

        if decision.action == "absent":
            # A branch that no longer exists has no site and no row. Its tree is
            # removed first: the layout counts a tree it finds, so an entry left
            # behind would keep the pair published even with its `built_at` gone,
            # and a failed removal keeps the entry so the next run retries it.
            if remove_pair_site(
                settings.site_root, decision.repo, decision.ref, stored, layout
            ):
                state["refs"].pop(key, None)
            else:
                state["refs"][key] = {
                    "sha": None,
                    "etag": None,
                    "digest": entry_digest(None, None),
                    "built_at": None,
                    "status": "absent",
                    "detail": "no such branch",
                    "path": _safe_site_path(stored.get("path")),
                    "failures": 0,
                }
            continue

        if decision.action != "build":
            # A skip leaves the entry untouched: nothing was asked of it.
            continue

        pair_work = run_root / f"{decision.repo}__{decision.ref}"
        try:
            fetched = fetch_tarball(decision.repo, decision.ref, pair_work)
            absent = missing_docs(fetched)
            if absent is not None:
                # The ref exists, so its head is recorded: the pair is skipped
                # until it moves, and the index can say why there is no site. The
                # tree it published before the folder went away is removed. The
                # entry stays so the row keeps naming the reason, and it keeps the
                # recorded `path`: when a removal fails the retry comes with the
                # next rebuild of this pair — a moved head, or the daily full run
                # — because nothing else asks an `absent` pair to build.
                remove_pair_site(
                    settings.site_root, decision.repo, decision.ref, stored, layout
                )
                state["refs"][key] = {
                    "sha": decision.sha,
                    "etag": decision.etag,
                    "digest": entry_digest(decision.sha, decision.etag),
                    "built_at": None,
                    "status": "absent",
                    "detail": absent,
                    "path": _safe_site_path(stored.get("path")),
                    "failures": 0,
                }
                print(f"# absent {key}: {absent}")
                continue

            published = layout.get(decision.repo, [decision.ref])
            build_site(
                decision.repo,
                decision.ref,
                fetched,
                settings.site_root,
                settings.work_root,
                published,
            )
            state["refs"][key] = {
                "sha": decision.sha,
                "etag": decision.etag,
                "digest": entry_digest(decision.sha, decision.etag),
                "built_at": now_iso(),
                "status": "ok",
                "detail": f"built {decision.repo}/{decision.ref}",
                "path": site_path(decision.repo, decision.ref, published),
                "failures": 0,
            }
            print(
                f"# built {key} -> "
                f"{site_dir(settings.site_root, decision.repo, decision.ref, published)}"
            )
            published_here.add(decision.repo)
        except Exception as exc:  # noqa: BLE001 - one repository never stops the run
            # The head that was attempted is recorded, not the one before it:
            # the failure counter can only bound the retries if the comparison
            # it feeds converges. `decide` still retries a `failed` entry at
            # once for the first `FAILURE_LIMIT` runs, because the status says
            # so; the sha is what lets the sixth run wait for the head to move.
            sha = decision.sha if isinstance(decision.sha, str) else stored.get("sha")
            etag = (
                decision.etag if isinstance(decision.etag, str) else stored.get("etag")
            )
            state["refs"][key] = {
                "sha": sha,
                "etag": etag,
                "digest": entry_digest(sha if isinstance(sha, str) else None, etag),
                "built_at": stored.get("built_at"),
                "status": "failed",
                "detail": scrub(_failure_detail(exc))[:DETAIL_LIMIT],
                "failures": failure_count(stored) + 1,
            }
            swap_failed = swap_failed or bool(getattr(exc, "swap", False))
            print(f"# failed {key}: {scrub(_failure_detail(exc))}", file=sys.stderr)
            # A 403 or 404 from codeload is the repository talking, not the ref:
            # the head check already ruled the ref out. The index says so
            # instead of showing a hole.
            if isinstance(exc, GithubError) and exc.status in (403, 404):
                state["invisible"] = sorted(
                    set(state.get("invisible") or []) | {decision.repo}
                )
        finally:
            shutil.rmtree(pair_work, ignore_errors=True)
            try:
                run_root.rmdir()
            except OSError:
                pass  # another pair in this same run still has work under it

    # A repository whose tree was moved aside and then published nothing this run
    # has no site at all right now: the build failed, or the branch turned out to
    # hold no `docs/`. Putting the old tree back is what keeps the file's promise
    # that a failed build leaves the previous site serving. A repository that
    # published *any* branch keeps the new shape: restoring the old tree as well
    # would answer on both paths at once, which is the state this change removes.
    for repo, aside in sorted(put_back.items()):
        if repo in published_here:
            shutil.rmtree(aside, ignore_errors=True)
            continue
        target = settings.site_root / repo
        try:
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            os.replace(aside, target)
            print(f"# restored {repo}: this run published nothing for it")
        except OSError as exc:
            print(
                f"warning: could not restore {repo} ({exc}); it stays under {aside}",
                file=sys.stderr,
            )

    try:
        save_state(settings.state_path, state)
    except OSError as exc:
        print(f"error: could not write state ({scrub(str(exc))})", file=sys.stderr)
        return 1

    return 1 if swap_failed else 0


def _failure_detail(exc: BaseException) -> str:
    """What the state records for one failed pair.

    A `BuildError` already carries the builder's own words, cut to length; anything
    else gets its type, which is the part that says where to look.
    """
    if isinstance(exc, BuildError):
        return exc.detail
    return f"{type(exc).__name__}: {exc}"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discover repositories and rebuild what moved.")
    parser.add_argument("--dry-run", action="store_true", help="print the plan and write nothing")
    parser.add_argument("--full", action="store_true", help="ignore FULL_REBUILD_AGE")
    parser.add_argument("--repo", metavar="NAME", help="restrict the run to one repository")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.repo is not None:
        try:
            repos = [check_name("repository", args.repo)]
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        whole_catalogue = False
    else:
        try:
            repos = list_repos(settings.owner)
        except GithubError as exc:
            print(f"error: repository listing failed: {scrub(exc.message)}", file=sys.stderr)
            # An unreachable GitHub is not a failed build: nothing was built,
            # nothing changed, and the next run a minute from now is the retry.
            # Exiting non-zero here let `JobFailed` open a card for every blip —
            # six failed runs on 2026-11-26 and 2026-11-30, both at :39–:42,
            # all of them a network that came back on its own.
            return 0 if is_github_outage(exc) else 1
        whole_catalogue = True

    # The token is the site's whole reach: it reads every repository the account
    # holds. GitHub cannot say what a fine-grained token may do, so the guard is
    # a request that only a write-capable one can answer the other way. It sits
    # before the first build, so a wrong token publishes nothing.
    if repos:
        try:
            assert_read_only_token(settings, repos[0])
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except GithubError as exc:
            print(f"error: token check failed: {scrub(exc.message)}", file=sys.stderr)
            return 0 if is_github_outage(exc) else 1

    if not args.dry_run:
        # A dry run writes nothing, so it does not sweep either. A real run
        # clears what a killed predecessor left behind before unpacking anything.
        sweep_stale(settings)
        # Before the builds: the catalogue page and the bars link the brand at an
        # absolute path, and a run that builds nothing must still serve it.
        publish_brand(settings.site_root)

    state = load_state(settings.state_path)

    if not args.repo:
        readable_again = resolve_invisible(
            state, repos, settings.site_root, remove_sites=not args.dry_run
        )
        if readable_again:
            repos = sorted(set(repos) | set(readable_again))

    forced = args.full
    full = full_rebuild_due(state, settings.full_rebuild_age, forced)
    stamp = builder_stamp()
    retry_failed = state.get("builder") != stamp

    if full:
        reason = (
            "--full" if forced else "FULL_REBUILD_AGE elapsed or no previous full run"
        )
        print(f"# full rebuild: {reason}")
    if retry_failed:
        print(f"# new builder ({stamp}): failed pairs are retried once")

    decisions = plan_run(
        repos, settings.refs, state, full, retry_failed, settings.site_root
    )
    for decision in decisions:
        print(decision.line())

    if args.dry_run:
        # Nothing is written: the state records what was built, and a dry run
        # builds nothing, so recording it would make the next real run skip.
        print(f"# dry run: {len(repos)} repositories, nothing written")
        return 0

    if full:
        # A --repo run covers one repository, so it cannot speak for the catalogue.
        if whole_catalogue:
            state["last_full"] = now_iso()

    code = execute(decisions, state, settings)

    if whole_catalogue and code == 0 and retry_failed:
        # Recorded only once the run that used it finished cleanly: a run killed
        # before this point leaves the old stamp, so the retry is not spent.
        state["builder"] = stamp
        save_state(settings.state_path, state)

    # After the builds and before the index: the bar links the served tree, so a
    # repository rebuilt in this run has both of its branches restamped — the
    # page list on one side may have changed what the other side can offer. The
    # layout is the one `execute` published with, which is the run's end state.
    layout = planned_layout(state, settings.refs, decisions, settings.site_root)
    stamped = stamp_sites(
        settings.site_root,
        settings.refs,
        brand_stamp(),
        {decision.repo for decision in decisions if decision.action == "build"},
        layout,
    )
    if stamped:
        print(f"# stamped {stamped} pages with the branch bar")

    write_index(settings.site_root, state)

    counts: dict[str, int] = {}
    for decision in decisions:
        counts[decision.action] = counts.get(decision.action, 0) + 1
    summary = ", ".join(
        f"{name} {counts[name]}"
        for name in ("build", "skip", "absent", "failed")
        if name in counts
    )
    spent = ""
    if "remaining" in RATE_LIMIT:
        spent = (
            f", API calls left {RATE_LIMIT['remaining']}/{RATE_LIMIT.get('limit', '?')}"
        )
    print(f"# {summary or 'nothing to do'}{spent}")
    return code


if __name__ == "__main__":
    sys.exit(main())
