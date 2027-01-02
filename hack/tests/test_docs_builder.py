#!/usr/bin/env python3
"""Tests for the docs-site builder's identity and branch bar.

Run from the repository root:

    python3 hack/tests/test_docs_builder.py

The builder ships inside a Helm chart (`cluster/helm/docs-site/files/build.py`) and runs from a
ConfigMap; it is imported here by path so the functions that touch the served tree can be exercised
without GitHub, Zensical or a cluster. Three properties are load-bearing and each has a test:

- the identity link and the bar are written once, not stacked;
- a chip points at the same page on the other branch when that page exists, and at that branch's
  start page when it does not;
- the catalogue page is complete without a browser: every branch is named, a failure is shown with
  the previous site still reachable, and no placeholder survives;
- the catalogue lives at `/sites/`, never at the site root, because `/` is a redirect the server
  answers and a root `index.html` would shadow it.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
from typing import Any
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

# `DocsBuilderTest` builds one served tree in `setUpClass` and its tests add pages
# to it, so they must run in order and in one worker. Without this the marker-less
# distribution splits the class across processes and a test reads a tree another
# test built.
pytestmark = pytest.mark.xdist_group("docs-builder")

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "cluster/helm/docs-site/files/build.py"

PAGE = (
    '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
    '<title>t</title>\n</head>\n<body>\n<header class="md-header">\n'
    '<nav class="md-header__inner">h</nav>\n</header>\n'
    '<div class="md-container">content</div>\n</body></html>\n'
)


class DocsBuilderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="docs-builder-"))
        os.environ.update(
            GITHUB_TOKEN="test",
            SITE_ROOT=str(cls.tmp / "site"),
            WORK_ROOT=str(cls.tmp / "work"),
            STATE=str(cls.tmp / "state.json"),
            BUILDER_REVISION="5",
        )
        spec = importlib.util.spec_from_file_location("docs_site_build", BUILDER)
        assert spec and spec.loader
        cls.build = importlib.util.module_from_spec(spec)
        sys.modules["docs_site_build"] = cls.build
        spec.loader.exec_module(cls.build)
        cls.site = cls.tmp / "site"
        cls.stamp = cls.build.brand_stamp()
        cls.layout = {"homelab": ["main", "develop"]}
        cls.write_pages(
            "homelab/develop/index.html",
            "homelab/develop/how-it-works/index.html",
            "homelab/main/index.html",
            "homelab/main/guide/index.html",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def write_pages(cls, *relative: str) -> None:
        for name in relative:
            target = cls.site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")

    def read(self, relative: str) -> str:
        return (self.site / relative).read_text(encoding="utf-8")

    def stamp_all(self, touched: set[str] | None = None) -> int:
        return self.build.stamp_sites(
            self.site, ("main", "develop"), self.stamp, touched, self.layout
        )

    def test_brand_is_published_once_and_readable(self) -> None:
        self.build.publish_brand(self.site)
        for name in self.build.BRAND_FILES:
            target = self.site / "brand" / name
            self.assertTrue(target.is_file(), f"{name} not published")
            self.assertEqual(
                target.stat().st_mode & 0o777, 0o644, f"{name} not world-readable"
            )
        # A second run must not rewrite what is already correct.
        before = (self.site / "brand/ashulab.css").stat().st_mtime_ns
        self.build.publish_brand(self.site)
        self.assertEqual(before, (self.site / "brand/ashulab.css").stat().st_mtime_ns)

    def test_bar_links_the_same_page_and_falls_back_to_the_root(self) -> None:
        self.stamp_all()
        home = self.read("homelab/develop/index.html")
        self.assertEqual(
            home.count('href="/brand/ashulab.css"'), 1, "stylesheet linked twice"
        )
        self.assertEqual(home.count("ashulab-refbar:start"), 1, "bar injected twice")
        self.assertLess(home.index("</header>"), home.index("ashulab-refbar:start"))
        self.assertIn('aria-current="true">develop<', home)
        self.assertIn('href="/homelab/main/" title="this page on main">main</a>', home)

        # `how-it-works/` exists on develop only, so the main chip opens main's root.
        deeper = self.read("homelab/develop/how-it-works/index.html")
        self.assertIn(
            'href="/homelab/main/" title="its start page on main">main</a>', deeper
        )

        # `guide/` exists on main only, so the develop chip opens develop's root.
        main_page = self.read("homelab/main/guide/index.html")
        self.assertIn(
            'href="/homelab/develop/" title="its start page on develop">develop</a>',
            main_page,
        )

    def test_second_pass_writes_nothing_and_a_touched_repo_catches_up(self) -> None:
        self.stamp_all()
        self.assertEqual(self.stamp_all(), 0, "an idle pass must not rewrite pages")

        # A page appears on develop: the stamp still matches, but main's chip for
        # the same page is now wrong, so the touched repository is rewritten.
        self.write_pages("homelab/develop/guide/index.html")
        self.assertGreaterEqual(self.stamp_all(touched={"homelab"}), 1)
        main_page = self.read("homelab/main/guide/index.html")
        self.assertIn(
            'href="/homelab/develop/guide/" title="this page on develop">develop</a>',
            main_page,
        )

    def test_a_single_branch_repository_carries_no_chip_and_no_branch_segment(
        self,
    ) -> None:
        """One chip naming the only branch is furniture; its URL names no branch."""
        self.write_pages("solo/index.html", "solo/guide/index.html")
        layout = {"homelab": ["main", "develop"], "solo": ["main"]}
        self.build.stamp_sites(self.site, ("main", "develop"), self.stamp, None, layout)
        page = self.read("solo/guide/index.html")
        self.assertEqual(page.count("ashulab-refbar:start"), 1, "bar injected twice")
        self.assertIn('class="ashulab-refbar__repo">solo<', page)
        self.assertNotIn(
            "ashulab-refbar__refs", page, "a chip on a repository without branches"
        )
        # And it still links back to the hub, which is the bar's other job.
        self.assertIn('<a class="ashulab-refbar__home" href="/">', page)

        # The two-branch repository keeps its chips, and they point at the paths
        # that repository's layout actually serves.
        homelab = self.read("homelab/develop/index.html")
        self.assertIn('aria-current="true">develop<', homelab)

    def test_catalogue_names_every_branch_and_survives_a_failure(self) -> None:
        state = {
            "refs": {
                "homelab/develop": {
                    "status": "ok",
                    "built_at": self.build.now_iso(),
                    "detail": "built",
                },
                "homelab/main": {
                    "status": "ok",
                    "built_at": self.build.now_iso(),
                    "detail": "built",
                },
                "config/develop": {
                    "status": "absent",
                    "detail": "no docs/ folder",
                    "built_at": None,
                },
                "config/main": {
                    "status": "absent",
                    "detail": "no such branch",
                    "built_at": None,
                },
                "scripts/main": {
                    "status": "failed",
                    "detail": "mkdocs said something long\nand then more",
                    "built_at": self.build.now_iso(),
                },
            },
            "invisible": ["secret-repo"],
        }
        self.build.write_index(self.site, state)
        page = self.read("sites/index.html")

        self.assertNotIn("@@", page, "a placeholder survived into the page")
        for needle in (
            "AshuLab <span>documentation</span>",
            "2 sites from 3 repositories",
            'class="card"',
            "build failed",
            "no docs/ folder",
            "no such branch",
            "secret-repo",
            'class="ref ref--failed"',
        ):
            self.assertIn(needle, page)
        self.assertIn('href="/homelab/develop/"', page)
        self.assertTrue(
            (self.site / "sites/index.html").stat().st_mode & 0o444,
            "catalogue not readable",
        )

    def test_the_catalogue_never_lands_at_the_site_root(self) -> None:
        """`/` is a redirect the server answers, so a root page must not exist.

        nginx serves `index.html` for a directory; a catalogue at the root would
        answer `/` with 200 and quietly replace the front door.
        """
        self.build.write_index(
            self.site,
            {
                "refs": {
                    "homelab/develop": {
                        "status": "ok",
                        "built_at": self.build.now_iso(),
                        "detail": "built",
                    }
                }
            },
        )
        self.assertFalse(
            (self.site / "index.html").exists(),
            "the catalogue was written at the site root",
        )
        self.assertTrue((self.site / "sites/index.html").is_file())

    def test_a_catalogue_left_at_the_root_by_an_older_build_is_removed(self) -> None:
        """A deployment from before the front door wrote its catalogue at `/`."""
        (self.site / "index.html").write_text(PAGE, encoding="utf-8")
        self.build.write_index(self.site, {"refs": {}})
        self.assertFalse(
            (self.site / "index.html").exists(),
            "the stale root catalogue outlived the move to /sites/",
        )

    def test_the_catalogue_names_no_repository_as_the_entry_point(self) -> None:
        """The handbook is the front door itself now; the band had no job left."""
        self.build.write_index(self.site, {"refs": {}})
        page = self.read("sites/index.html")
        self.assertNotIn("Start here", page)
        self.assertNotIn("headline", page)

    def test_the_catalogue_links_a_single_branch_repository_without_a_segment(
        self,
    ) -> None:
        """`scripts` published one branch and failed, so its card still names it."""
        state = {
            "refs": {
                "scripts/main": {
                    "status": "ok",
                    "built_at": self.build.now_iso(),
                    "detail": "built",
                },
            }
        }
        self.write_pages("scripts/index.html")
        self.build.write_index(self.site, state)
        page = self.read("sites/index.html")
        self.assertIn(
            'href="/scripts/"', page, "a one-branch repository needs its segment"
        )
        self.assertNotIn('href="/scripts/main/"', page, "the branch segment came back")

    def test_execute_publishes_a_single_branch_repository_at_the_root(self) -> None:
        """The whole run, not the helpers: a fake checkout, then the served tree.

        This is the card's claim end to end — `handbook` publishes `main` alone,
        so the site lands at `<site>/handbook/`, and a run that reached
        `Validation` leaves nothing at `<site>/handbook/main/`.
        """
        site = self.tmp / "e2e-site"
        state_path = self.tmp / "e2e-state.json"
        originals = (self.build.fetch_tarball, self.build.build_site, dict(os.environ))

        def fake_tarball(repo: str, ref: str, workdir: Path) -> Path:
            checkout = Path(workdir) / f"{repo}__{ref}" / "src"
            (checkout / "docs").mkdir(parents=True)
            (checkout / "docs/index.md").write_text("# page\n", encoding="utf-8")
            return checkout

        def fake_build(repo, ref, src, root, work, published) -> None:
            self.build._publish(repo, ref, self.make_site(), root, work, published)

        self.build.fetch_tarball = fake_tarball
        self.build.build_site = fake_build
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path), REFS="main")
        self.build._SETTINGS = None  # the settings are read once per process
        try:
            settings = self.build.load_settings()
            decisions = [self.build.Decision("handbook", "main", "build")]
            code = self.build.execute(decisions, self.build.empty_state(), settings)
        finally:
            self.build.fetch_tarball, self.build.build_site = originals[0], originals[1]
            os.environ.clear()
            os.environ.update(originals[2])
            self.build._SETTINGS = None
        self.assertEqual(code, 0)
        self.assertTrue(
            (site / "handbook/index.html").is_file(), "no site at /handbook/"
        )
        self.assertFalse(
            (site / "handbook/main").exists(), "/handbook/main/ was left behind"
        )
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(recorded["refs"]["handbook/main"]["path"], "handbook")

    def make_site(self) -> Path:
        """A staging tree a publish can move, with an index the bar will accept."""
        staging = Path(tempfile.mkdtemp(prefix="staging-", dir=self.tmp))
        (staging / "index.html").write_text(PAGE, encoding="utf-8")
        return staging

    def test_a_gained_branch_prunes_the_root_index_end_to_end(self) -> None:
        """The card's other direction: one branch → two, against an old state.

        `_publish` renames only the branch tree, so the root index a one-branch
        layout left behind survives the move unless it is pruned first. The state
        here is the one a cluster running the deployed builder holds — `ok` and
        no `path` — because the field is newer than every state on disk.
        """
        site = self.tmp / "gain-site"
        state_path = self.tmp / "gain-state.json"
        (site / "gained").mkdir(parents=True)
        (site / "gained/index.html").write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["gained/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
        }
        originals = (self.build.fetch_tarball, self.build.build_site, dict(os.environ))

        def fake_tarball(repo: str, ref: str, workdir: Path) -> Path:
            checkout = Path(workdir) / f"{repo}__{ref}" / "src"
            (checkout / "docs").mkdir(parents=True)
            (checkout / "docs/index.md").write_text("# page\n", encoding="utf-8")
            return checkout

        def fake_build(repo, ref, src, root, work, published) -> None:
            self.build._publish(repo, ref, self.make_site(), root, work, published)

        self.build.fetch_tarball = fake_tarball
        self.build.build_site = fake_build
        os.environ.update(
            SITE_ROOT=str(site), STATE=str(state_path), REFS="main,develop"
        )
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            # Both branches are in the plan, so the layout has two and the tree
            # at the root is the leftover of the shape it is leaving.
            decisions = [
                self.build.Decision("gained", "main", "build"),
                self.build.Decision("gained", "develop", "build"),
            ]
            code = self.build.execute(decisions, state, settings)
        finally:
            self.build.fetch_tarball, self.build.build_site = originals[0], originals[1]
            os.environ.clear()
            os.environ.update(originals[2])
            self.build._SETTINGS = None
        self.assertEqual(code, 0)
        self.assertFalse(
            (site / "gained/index.html").exists(),
            "the stale root index outlived the move to two branches",
        )
        self.assertTrue(
            (site / "gained/main/index.html").is_file(), "no site at /gained/main/"
        )
        self.assertTrue(
            (site / "gained/develop/index.html").is_file(),
            "no site at /gained/develop/",
        )
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(recorded["refs"]["gained/main"]["path"], "gained/main")

    def test_a_failed_build_after_a_shape_change_restores_the_old_site(self) -> None:
        """The file's promise: a failed build leaves the previous site serving.

        The tree was moved aside to make room for the new shape, so the failure
        has to put it back — otherwise a run that changes nothing about what is
        published would leave the repository answering nothing at all.
        """
        site = self.tmp / "restore-site"
        state_path = self.tmp / "restore-state.json"
        (site / "solo/main").mkdir(parents=True)
        (site / "solo/main/index.html").write_text(PAGE, encoding="utf-8")
        originals = (self.build.fetch_tarball, dict(os.environ))
        self.build.fetch_tarball = lambda repo, ref, work: (_ for _ in ()).throw(
            self.build.BuildError("mkdocs said no")
        )
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path), REFS="main")
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            state = self.build.empty_state()
            # The state says the pair lives at `solo/main`; one branch means it
            # now belongs at `solo/`, so the run moves the tree aside first.
            state["refs"]["solo/main"] = {"status": "ok", "path": "solo/main"}
            code = self.build.execute(
                [self.build.Decision("solo", "main", "build")], state, settings
            )
        finally:
            self.build.fetch_tarball = originals[0]
            os.environ.clear()
            os.environ.update(originals[1])
            self.build._SETTINGS = None
        self.assertEqual(code, 0, "one failed repository is not a run failure")
        self.assertTrue(
            (site / "solo/main/index.html").is_file(),
            "the old site was not put back after the build failed",
        )
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(
            recorded["refs"]["solo/main"]["path"],
            "solo/main",
            "a failed rebuild forgot where the pair was published",
        )

    def test_a_failed_first_build_records_a_path_key(self) -> None:
        """Every state entry carries the same shape, even before a site exists."""
        site = self.tmp / "first-fail-site"
        state_path = self.tmp / "first-fail-state.json"
        site.mkdir(parents=True)
        originals = (self.build.fetch_tarball, dict(os.environ))
        self.build.fetch_tarball = lambda repo, ref, work: (_ for _ in ()).throw(
            self.build.BuildError("mkdocs said no")
        )
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path), REFS="main")
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            code = self.build.execute(
                [self.build.Decision("never", "main", "build")],
                self.build.empty_state(),
                settings,
            )
        finally:
            self.build.fetch_tarball = originals[0]
            os.environ.clear()
            os.environ.update(originals[1])
            self.build._SETTINGS = None
        self.assertEqual(code, 0, "one failed repository is not a run failure")
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(
            recorded["refs"]["never/main"]["path"],
            "",
            "a failed first build must still record its (empty) published path",
        )

    def test_a_vanished_branch_loses_its_tree_and_its_row(self) -> None:
        """A branch that no longer exists leaves nothing behind.

        The state predates the recorded `path`, which is what the cluster holds
        for `infra-main/develop`: the pair published on 2026-11-21, before the
        field existed. The tree to remove is the one the run's layout names, so
        the surviving branch keeps its own site.
        """
        site = self.tmp / "gone-site"
        state_path = self.tmp / "gone-state.json"
        for name in ("pair/main/index.html", "pair/develop/index.html"):
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["pair/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "path": "pair/main",
        }
        state["refs"]["pair/develop"] = {
            "status": "absent",
            "detail": "no such branch",
            "built_at": "2026-11-21T00:00:00Z",
        }
        originals = dict(os.environ)
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path))
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            code = self.build.execute(
                [
                    self.build.Decision("pair", "main", "skip"),
                    self.build.Decision("pair", "develop", "absent"),
                ],
                state,
                settings,
            )
            self.build.write_index(site, state)
            page = (site / "sites/index.html").read_text(encoding="utf-8")
        finally:
            os.environ.clear()
            os.environ.update(originals)
            self.build._SETTINGS = None
        self.assertEqual(code, 0)
        self.assertFalse(
            (site / "pair/develop").exists(),
            "the vanished branch's site still answers",
        )
        self.assertTrue(
            (site / "pair/main/index.html").is_file(),
            "the surviving branch lost its site",
        )
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertNotIn(
            "pair/develop", recorded["refs"], "the vanished branch kept a state row"
        )
        self.assertNotIn("/pair/develop/", page, "the index still links the vanished branch")
        self.assertNotIn("no such branch", page, "the index still names the vanished branch")
        self.assertIn(
            "site missing — the next run rebuilds it",
            page,
            "the collapse window the runbook describes is not shown",
        )
        self.assertIn("pair", page, "the repository left the index with its branch")

    def test_a_branch_that_drops_its_docs_loses_its_tree_but_keeps_its_row(self) -> None:
        """The other absence: the branch is there, its documentation is not.

        The index must still say why there is no site, but the pages built
        before the folder went away may not keep answering behind it.
        """
        site = self.tmp / "docsless-site"
        state_path = self.tmp / "docsless-state.json"
        for name in ("pair/main/index.html", "pair/develop/index.html"):
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["pair/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "path": "pair/main",
        }
        state["refs"]["pair/develop"] = {
            "status": "ok",
            "built_at": "2026-11-21T00:00:00Z",
            "path": "pair/develop",
        }
        originals = (self.build.fetch_tarball, dict(os.environ))

        def fake_tarball(repo: str, ref: str, workdir: Path) -> Path:
            checkout = Path(workdir) / f"{repo}__{ref}" / "src"
            checkout.mkdir(parents=True)
            return checkout

        self.build.fetch_tarball = fake_tarball
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path))
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            code = self.build.execute(
                [
                    self.build.Decision("pair", "main", "skip"),
                    self.build.Decision("pair", "develop", "build"),
                ],
                state,
                settings,
            )
            self.build.write_index(site, state)
            page = (site / "sites/index.html").read_text(encoding="utf-8")
        finally:
            self.build.fetch_tarball = originals[0]
            os.environ.clear()
            os.environ.update(originals[1])
            self.build._SETTINGS = None
        self.assertEqual(code, 0)
        self.assertFalse(
            (site / "pair/develop").exists(),
            "the site built before the folder went away still answers",
        )
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(recorded["refs"]["pair/develop"]["status"], "absent")
        self.assertIsNone(recorded["refs"]["pair/develop"]["built_at"])
        self.assertIn("no docs/ directory", page, "the index stopped explaining the hole")
        self.assertNotIn("/pair/develop/", page, "the index links a branch with no site")

    def test_a_vanished_branch_does_not_take_a_surviving_root_tree_with_it(
        self,
    ) -> None:
        """A recorded root path belongs to the shape it was published in.

        `develop` once published alone, at the repository root; `main` has its
        own tree beside it. Removing the recorded root because the vanished pair
        names it would delete the surviving branch's pages, which the collapse
        this run starts rebuilds on the next one.
        """
        site = self.tmp / "root-guard-site"
        state_path = self.tmp / "root-guard-state.json"
        for name in ("pair/index.html", "pair/main/index.html"):
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["pair/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "path": "pair/main",
        }
        state["refs"]["pair/develop"] = {
            "status": "absent",
            "detail": "no such branch",
            "built_at": "2026-11-21T00:00:00Z",
            "path": "pair",
        }
        originals = dict(os.environ)
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path))
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            self.build.execute(
                [
                    self.build.Decision("pair", "main", "skip"),
                    self.build.Decision("pair", "develop", "absent"),
                ],
                state,
                settings,
            )
        finally:
            os.environ.clear()
            os.environ.update(originals)
            self.build._SETTINGS = None
        self.assertTrue(
            (site / "pair/main/index.html").is_file(),
            "the surviving branch's tree was removed with the vanished one",
        )

    def test_a_recorded_path_for_another_pair_is_not_removed(self) -> None:
        """A corrupt state may not point a removal into a neighbour's site.

        The recorded path falls back to the run's layout for this pair, so the
        tree the pair actually published is the one that goes.
        """
        site = self.tmp / "corrupt-path-site"
        state_path = self.tmp / "corrupt-path-state.json"
        for name in (
            "pair/main/index.html",
            "pair/develop/index.html",
            "other/main/index.html",
        ):
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["pair/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "path": "pair/main",
        }
        state["refs"]["pair/develop"] = {
            "status": "absent",
            "detail": "no such branch",
            "built_at": "2026-11-21T00:00:00Z",
            "path": "other/main",
        }
        originals = dict(os.environ)
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path))
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            self.build.execute(
                [
                    self.build.Decision("pair", "main", "skip"),
                    self.build.Decision("pair", "develop", "absent"),
                ],
                state,
                settings,
            )
        finally:
            os.environ.clear()
            os.environ.update(originals)
            self.build._SETTINGS = None
        self.assertTrue(
            (site / "other/main/index.html").is_file(),
            "a corrupt path steered the removal into another repository",
        )
        self.assertFalse(
            (site / "pair/develop").exists(),
            "the pair's own tree was not removed",
        )

    def test_a_symlink_where_a_tree_belongs_is_unlinked_not_retried(self) -> None:
        """`rmtree` refuses a symlink, so the entry would retry for ever."""
        site = self.tmp / "symlink-site"
        state_path = self.tmp / "symlink-state.json"
        (site / "pair/main").mkdir(parents=True)
        (site / "pair/main/index.html").write_text(PAGE, encoding="utf-8")
        (site / "pair/develop").symlink_to("main")
        state = self.build.empty_state()
        state["refs"]["pair/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "path": "pair/main",
        }
        state["refs"]["pair/develop"] = {
            "status": "absent",
            "detail": "no such branch",
            "built_at": "2026-11-21T00:00:00Z",
            "path": "pair/develop",
        }
        originals = dict(os.environ)
        os.environ.update(SITE_ROOT=str(site), STATE=str(state_path))
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            self.build.execute(
                [
                    self.build.Decision("pair", "main", "skip"),
                    self.build.Decision("pair", "develop", "absent"),
                ],
                state,
                settings,
            )
        finally:
            os.environ.clear()
            os.environ.update(originals)
            self.build._SETTINGS = None
        self.assertFalse(
            os.path.lexists(site / "pair/develop"),
            "the symlink was left for the next run to trip over",
        )
        self.assertTrue(
            (site / "pair/main/index.html").is_file(),
            "unlinking the symlink took its target with it",
        )
        recorded = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertNotIn("pair/develop", recorded["refs"])

    def test_docs_dir_is_read_as_yaml_not_line_by_line(self) -> None:
        """A quoted key, flow style or a block scalar must not slip past the refusal."""
        src = self.tmp / "checkout"
        src.mkdir(exist_ok=True)
        cases = {
            "quoted key": '"docs_dir": /etc\nsite_name: x\n',
            "flow style": "{docs_dir: /etc, site_name: x}\n",
            "block scalar": "docs_dir: |-\n  /etc\nsite_name: x\n",
            "unknown tag": "docs_dir: /etc\nsite_name: !!python/object:x.Y {a: b}\n",
        }
        for name, text in cases.items():
            config = self.tmp / f"{name.replace(' ', '-')}.yml"
            config.write_text(text, encoding="utf-8")
            with self.subTest(case=name):
                with self.assertRaises(self.build.BuildError):
                    self.build.check_docs_dir(config, src)

    def test_docs_dir_inside_the_checkout_or_not_at_the_top_level_is_left_alone(
        self,
    ) -> None:
        src = self.tmp / "checkout"
        src.mkdir(exist_ok=True)
        cases = {
            "inside": "docs_dir: documentation\nsite_name: x\n",
            "nested": "site_name: x\nnav:\n  - docs_dir: /etc\n",
            "unparsable": "docs_dir: [ /etc\nsite_name: x\n",
        }
        for name, text in cases.items():
            config = self.tmp / f"allowed-{name}.yml"
            config.write_text(text, encoding="utf-8")
            with self.subTest(case=name):
                self.build.check_docs_dir(config, src)

    def test_a_repository_config_is_built_in_the_checkout_with_the_site_dir_rewritten(
        self,
    ) -> None:
        """Zensical resolves both directories against the config, inside the project root.

        So the config the build reads is a copy, beside the repository's own
        files, and whatever `site_dir` the repository asked for is replaced
        rather than left to point at a path Zensical would refuse.
        """
        src = self.tmp / "own-config"
        src.mkdir(exist_ok=True)
        config = src / "mkdocs.yml"
        config.write_text(
            "site_name: x\nsite_dir: /var/www/site\ndocs_dir: docs\n", encoding="utf-8"
        )
        built = self.build.config_for_build(config, src)
        self.assertEqual(built.parent, src, "the build config must sit in the checkout")
        text = built.read_text(encoding="utf-8")
        self.assertIn(f'site_dir: "{self.build.BUILD_SITE_DIR_NAME}"', text)
        self.assertNotIn("/var/www/site", text)
        self.assertEqual(text.count("site_dir:"), 1, "a duplicate key would not parse")
        self.assertIn("docs_dir: docs", text, "the repository's own docs_dir is left alone")

    def test_a_config_without_a_theme_gets_the_shared_one(self) -> None:
        """The look is stated once, in the shared template, and inherited."""
        src = self.tmp / "no-theme"
        src.mkdir(exist_ok=True)
        config = src / "mkdocs.yml"
        config.write_text("site_name: x\n", encoding="utf-8")
        built = self.build.config_for_build(config, src)
        parsed = self.build._parse_config(built)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["theme"], self.build.shared_theme())

    def test_a_config_with_its_own_theme_keeps_it(self) -> None:
        src = self.tmp / "own-theme"
        src.mkdir(exist_ok=True)
        config = src / "mkdocs.yml"
        config.write_text("site_name: x\ntheme:\n  name: readthedocs\n", encoding="utf-8")
        built = self.build.config_for_build(config, src)
        parsed = self.build._parse_config(built)
        self.assertEqual(parsed["theme"], {"name": "readthedocs"})

    def test_a_config_declaring_hooks_is_refused_rather_than_silently_dropped(
        self,
    ) -> None:
        """Zensical runs no hooks, so a site built from one would have lost its work."""
        src = self.tmp / "hooks"
        src.mkdir(exist_ok=True)
        config = src / "mkdocs.yml"
        config.write_text("site_name: x\nhooks:\n  - hooks.py\n", encoding="utf-8")
        with self.assertRaises(self.build.BuildError) as raised:
            self.build.config_for_build(config, src)
        self.assertIn("hooks", raised.exception.detail)
        # An empty list is not a hook, and must not stop a repository.
        config.write_text("site_name: x\nhooks: []\n", encoding="utf-8")
        self.build.config_for_build(config, src)

    def test_the_render_environment_is_an_allowlist_not_a_denylist(self) -> None:
        """A credential whose name matches no known pattern must not reach the render."""
        originals = dict(os.environ)
        try:
            os.environ.update(
                GITHUB_PAT="secret",
                GH_APP="secret",
                DOCS_TOKEN="secret",
                UNRELATED_SETTING="x",
                REPO_OWNER="example",
            )
            env = self.build.build_env()
            expected = {name for name in self.build.BUILD_ENV_KEYS if name in os.environ}
        finally:
            os.environ.clear()
            os.environ.update(originals)
        # The whole contract, so a name dropped from the tuple cannot pass.
        self.assertEqual(set(env), expected)
        for name in (
            "GITHUB_TOKEN",
            "GITHUB_PAT",
            "GH_APP",
            "DOCS_TOKEN",
            "UNRELATED_SETTING",
            "HOME",
        ):
            self.assertNotIn(name, env)
        self.assertEqual(env["REPO_OWNER"], "example")
        # `zensical` is `/usr/local/bin/zensical` in the image, and an exec with
        # no PATH searches `/bin:/usr/bin` only, so this one has to survive.
        if "PATH" in originals:
            self.assertEqual(env["PATH"], originals["PATH"])

    def test_a_duplicate_site_dir_collapses_and_a_flow_root_is_refused(self) -> None:
        """The rewrite is textual, so a config it cannot take has to say so."""
        src = self.tmp / "site-dir-cases"
        src.mkdir(exist_ok=True)
        config = src / "mkdocs.yml"
        config.write_text(
            "site_name: x\nsite_dir: /one\nsite_dir: /two\n", encoding="utf-8"
        )
        built = self.build.config_for_build(config, src)
        parsed = self.build._parse_config(built)
        self.assertEqual(parsed["site_dir"], self.build.BUILD_SITE_DIR_NAME)

        config.write_text("{site_name: x}\n", encoding="utf-8")
        with self.assertRaises(self.build.BuildError) as raised:
            self.build.config_for_build(config, src)
        self.assertIn("block mapping", raised.exception.detail)

    def test_the_shared_template_is_the_one_home_of_the_identity(self) -> None:
        """One theme, the brand mark at /brand/, and no Google Fonts request."""
        template = BUILDER.with_name("mkdocs.yml.tpl").read_text(encoding="utf-8")
        self.assertEqual(template.count("\ntheme:"), 1)
        rendered = self.tmp / "rendered.yml"
        self.build.render_config(rendered, "repo ref", Path("docs"), Path(".site"))
        text = rendered.read_text(encoding="utf-8")
        for expected in (
            'docs_dir: "docs"',
            'site_dir: ".site"',
            "logo: /brand/ashulab-badge-transparent.svg",
            "favicon: /brand/ashulab-badge.svg",
            "font: false",
            "extra_css:\n  - /brand/ashulab.css",
        ):
            self.assertIn(expected, text)
        parsed = self.build._parse_config(rendered)
        self.assertEqual(parsed["theme"], self.build.shared_theme())

    def test_a_failed_pair_that_lost_its_site_is_rebuilt_past_the_failure_limit(
        self,
    ) -> None:
        """A swap failure records `failed`; skipping it forever would strand the pair."""
        original = self.build.head_sha
        self.build.head_sha = lambda repo, ref, etag: ("sha1", "etag1", "ok")
        try:
            published_before = {
                "status": "failed",
                "sha": "sha1",
                "etag": "etag1",
                "digest": self.build.entry_digest("sha1", "etag1"),
                "built_at": "2026-11-17T00:00:00+00:00",
                "detail": "could not publish",
                "failures": self.build.FAILURE_LIMIT,
            }
            self.assertEqual(
                self.build.classify(
                    self.build.probe_head("ghost", "develop", published_before),
                    published_before,
                    full=False,
                ).action,
                "build",
                "a pair whose site disappeared must not wait for its head to move",
            )

            never_published = dict(
                published_before, built_at=None, detail="mkdocs refused"
            )
            self.assertEqual(
                self.build.classify(
                    self.build.probe_head("ghost", "main", never_published),
                    never_published,
                    full=False,
                ).action,
                "skip",
                "a pair that never published keeps its backoff",
            )
        finally:
            self.build.head_sha = original

    def test_a_probed_head_is_classified_the_same_way_under_every_layout(
        self,
    ) -> None:
        """A head is probed once and the answer does not vary with the layout.

        The answers are pinned against literal expectations: what is asserted is
        what `classify` decides once the head is known, which is the only
        question left now that `main` plans a run.
        """
        original = self.build.head_sha
        self.build.head_sha = lambda repo, ref, etag: ("sha1", "etag1", "changed")
        try:
            stored = {
                "sha": "sha0",
                "etag": "etag0",
                "digest": self.build.entry_digest("sha0", "etag0"),
                "built_at": "2026-11-30T00:00:00+00:00",
                "status": "ok",
            }
            self.write_pages("repo/index.html")
            head = self.build.probe_head("repo", "main", stored)
            self.assertEqual(head.action, "fetch")
            self.assertEqual(head.sha, "sha1")
            self.assertTrue(head.trusted, "the recorded sha and etag agree")

            # A moved head is rebuilt whichever shape is in play, and the site is
            # there, so `lost` must not fire for either layout.
            for layout in (None, {}, {"repo": ["main"]}, {"repo": ["main", "develop"]}):
                decision = self.build.classify(head, stored, False, False, layout)
                self.assertEqual(decision.action, "build")
                self.assertEqual((decision.sha, decision.etag), ("sha1", "etag1"))

            # An unchanged head with a site present is skipped: the recorded sha
            # is the head, and the digest is trustworthy, so nothing was asked for.
            self.build.head_sha = lambda repo, ref, etag: ("sha0", "etag0", "unchanged")
            head = self.build.probe_head("repo", "main", stored)
            self.assertEqual(head.sha, "sha0", "a 304 keeps the recorded sha")
            self.assertEqual(
                self.build.classify(
                    head, stored, False, False, {"repo": ["main"]}
                ).action,
                "skip",
            )
        finally:
            self.build.head_sha = original

    def test_a_failed_head_stays_that_pairs_failure(self) -> None:
        """A refused head is one pair's failure, not an exception out of the plan."""
        original = self.build.head_sha

        def refuse(repo: str, ref: str, etag: str | None):
            raise self.build.GithubError(403, "Resource not accessible by integration")

        self.build.head_sha = refuse
        try:
            head = self.build.probe_head("repo", "main", {})
            self.assertEqual(head.action, "failed")
            self.assertIn("not accessible", head.detail)
            self.assertEqual(self.build.classify(head, {}, False).action, "failed")
            # Through the loop that uses it: the other pair still gets its plan.
            decisions = self.build.plan_run(
                ["repo"], ("main", "develop"), self.build.empty_state(), False
            )
            self.assertEqual(
                {d.key: d.action for d in decisions},
                {"repo/main": "failed", "repo/develop": "failed"},
            )
        finally:
            self.build.head_sha = original

    def test_the_run_that_adds_a_branch_builds_both(self) -> None:
        """The card: `main` is not lost because the run leaves the one-branch shape."""
        site = self.tmp / "both-site"
        state_path = self.tmp / "both-state.json"
        (site / "growing").mkdir(parents=True)
        (site / "growing/index.html").write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["growing/main"] = {
            "status": "ok",
            "built_at": self.build.now_iso(),
            "sha": "sha-main",
            "etag": "etag-main",
            "digest": self.build.entry_digest("sha-main", "etag-main"),
        }
        originals = (
            self.build.head_sha,
            self.build.fetch_tarball,
            self.build.build_site,
            dict(os.environ),
        )
        self.build.head_sha = lambda repo, ref, etag: (
            ("sha-main", "etag-main", "unchanged")
            if ref == "main"
            else ("sha-develop", "etag-develop", "changed")
        )

        def fake_tarball(repo: str, ref: str, workdir: Path) -> Path:
            checkout = Path(workdir) / f"{repo}__{ref}" / "src"
            (checkout / "docs").mkdir(parents=True)
            (checkout / "docs/index.md").write_text("# page\n", encoding="utf-8")
            return checkout

        def fake_build(repo, ref, src, root, work, published) -> None:
            self.build._publish(repo, ref, self.make_site(), root, work, published)

        self.build.fetch_tarball = fake_tarball
        self.build.build_site = fake_build
        os.environ.update(
            SITE_ROOT=str(site), STATE=str(state_path), REFS="main,develop"
        )
        self.build._SETTINGS = None
        try:
            settings = self.build.load_settings()
            decisions = self.build.plan_run(
                ["growing"], settings.refs, state, False, False, settings.site_root
            )
            self.assertEqual(
                {d.key: d.action for d in decisions},
                {"growing/main": "build", "growing/develop": "build"},
                "`main` is present at the one-branch path the run is leaving",
            )
            code = self.build.execute(decisions, state, settings)
        finally:
            self.build.head_sha = originals[0]
            self.build.fetch_tarball, self.build.build_site = originals[1], originals[2]
            os.environ.clear()
            os.environ.update(originals[3])
            self.build._SETTINGS = None
        self.assertEqual(code, 0)
        self.assertTrue(
            (site / "growing/main/index.html").is_file(), "no site at /growing/main/"
        )
        self.assertTrue(
            (site / "growing/develop/index.html").is_file(),
            "no site at /growing/develop/",
        )
        self.assertFalse(
            (site / "growing/index.html").exists(), "the root index survived"
        )

    def test_a_settled_plan_asks_each_head_once(self) -> None:
        """The loop must not spend a conditional request per pass."""
        calls: list[tuple[str, str]] = []
        original = self.build.head_sha

        def counting(repo: str, ref: str, etag: str | None):
            calls.append((repo, ref))
            return "sha-" + ref, "etag-" + ref, "changed"

        self.build.head_sha = counting
        try:
            state = self.build.empty_state()
            decisions = self.build.plan_run(
                ["one", "two"], ("main", "develop"), state, False
            )
        finally:
            self.build.head_sha = original
        self.assertEqual(
            sorted(calls),
            [("one", "develop"), ("one", "main"), ("two", "develop"), ("two", "main")],
            "one conditional request per pair, not one per classification pass",
        )
        self.assertEqual(len(decisions), 4)

    def test_a_branch_with_no_docs_does_not_move_the_surviving_site(self) -> None:
        """An `absent` branch holds no documentation, so it names no path.

        The loop only ever grows the layout from branches it is about to build,
        so the mirror case — a repository that *loses* a branch — is discovered in
        `execute`, which restores the tree it moved aside. What is reachable here
        is the mixed repository: one branch publishing, one with nothing to
        publish, and the survivor must stay where it is.
        """
        original = self.build.head_sha
        self.build.head_sha = lambda repo, ref, etag: (
            ("sha-main", "etag-main", "unchanged")
            if ref == "main"
            else (None, None, "absent")
        )
        try:
            state = self.build.empty_state()
            state["refs"]["mixed/main"] = {
                "status": "ok",
                "built_at": self.build.now_iso(),
                "sha": "sha-main",
                "etag": "etag-main",
                "digest": self.build.entry_digest("sha-main", "etag-main"),
                "path": "mixed",
            }
            state["refs"]["mixed/develop"] = {"status": "absent"}
            self.write_pages("mixed/index.html")
            decisions = self.build.plan_run(
                ["mixed"], ("main", "develop"), state, False
            )
            planned = self.build.planned_layout(state, ("main", "develop"), decisions)
        finally:
            self.build.head_sha = original
        self.assertEqual(
            {d.key: d.action for d in decisions},
            {"mixed/main": "skip", "mixed/develop": "absent"},
        )
        self.assertEqual(
            planned,
            {"mixed": ["main"]},
            "a branch with no docs must not give the repository a second path",
        )

    def test_the_layout_may_rename_a_lost_pair_and_still_converge(self) -> None:
        """The convergence claim is about membership, not about monotone lostness.

        A repository serving `<repo>/main/index.html` with no root index reads
        `lost` while the layout is one branch and present once it is two — a pair
        going the *other* way. The loop must still stop, and must not skip the
        branch it is about to publish for the first time.
        """
        original = self.build.head_sha
        self.build.head_sha = lambda repo, ref, etag: (
            ("sha-main", "etag-main", "unchanged")
            if ref == "main"
            else ("sha-develop", "etag-develop", "changed")
        )
        try:
            state = self.build.empty_state()
            state["refs"]["renamed/main"] = {
                "status": "ok",
                "built_at": self.build.now_iso(),
                "sha": "sha-main",
                "etag": "etag-main",
                "digest": self.build.entry_digest("sha-main", "etag-main"),
            }
            # The collapsed tree: the branch lives one level down already.
            self.write_pages("renamed/main/index.html")
            decisions = self.build.plan_run(
                ["renamed"], ("main", "develop"), state, False
            )
        finally:
            self.build.head_sha = original
        self.assertEqual(
            {d.key: d.action for d in decisions},
            {"renamed/main": "skip", "renamed/develop": "build"},
            "`main` is present at the path the two-branch shape will use",
        )
        self.assertEqual(
            self.build.planned_layout(state, ("main", "develop"), decisions),
            {"renamed": ["main", "develop"]},
        )

    def test_the_layout_module_says_which_layout_a_caller_wants(self) -> None:
        """Three functions, two answers, and the map says which is which."""
        source = BUILDER.read_text(encoding="utf-8")
        block = source[
            source.index("# The served layout") : source.index("def site_path(")
        ]
        for name in ("layout_of", "planned_layout", "plan_run"):
            self.assertIn(
                f"`{name}`", block, f"the served-layout map does not name {name}"
            )

    def test_probe_tells_a_deleted_repository_from_a_refused_one(self) -> None:
        original = self.build.http_get
        try:
            self.build.http_get = lambda url, headers: (404, {}, b"{}")
            self.assertEqual(self.build.probe_repo("gone"), "gone")
            self.build.http_get = lambda url, headers: (403, {}, b"{}")
            self.assertEqual(self.build.probe_repo("hidden"), "refused")
            self.build.http_get = lambda url, headers: (200, {}, b"{}")
            self.assertEqual(self.build.probe_repo("fine"), "readable")
        finally:
            self.build.http_get = original

    @contextlib.contextmanager
    def patched_request(self, answer: Any):
        """Answer every HTTP request the builder makes, and keep the calls.

        The module is loaded once for the whole class, so the real primitive is
        put back rather than deleted: a later test that calls `http_get` would
        otherwise resolve a global that no longer exists.
        """
        calls: list[tuple[str, str, dict[str, str]]] = []

        def fake(method: str, url: str, headers: dict[str, str], **kw):
            calls.append((method, url, headers))
            return answer(method, url, headers) if callable(answer) else answer

        original = self.build.http_request
        self.build.http_request = fake
        try:
            yield calls
        finally:
            self.build.http_request = original

    def test_a_read_only_token_passes_the_probe(self) -> None:
        """403 is the answer a token without `Contents: write` gets, and it must not stop the run."""
        with self.patched_request((403, {}, b'{"message": "Resource not accessible"}')) as calls:
            self.build.assert_read_only_token(self.build.load_settings(), "homelab")
        method, url, _ = calls[0]
        self.assertEqual(method, "DELETE")
        self.assertTrue(
            url.startswith(
                "https://api.github.com/repos/vyrtualsynthese/homelab/git/refs/heads/"
            ),
            url,
        )
        self.assertIn(self.build.READ_ONLY_PROBE_PREFIX, url)

    def test_a_write_capable_token_stops_the_run(self) -> None:
        """422 means the permission check passed and the ref was simply absent."""
        with self.patched_request((422, {}, b"{}")):
            with self.assertRaises(self.build.ConfigError) as caught:
                self.build.assert_read_only_token(self.build.load_settings(), "homelab")
        self.assertIn("can write", str(caught.exception))
        self.assertIn("homelab", str(caught.exception))

    def test_a_token_that_cannot_see_the_repository_is_refused(self) -> None:
        for status in (401, 404):
            with self.patched_request((status, {}, b"{}")):
                with self.assertRaises(self.build.ConfigError):
                    self.build.assert_read_only_token(self.build.load_settings(), "homelab")

    def test_an_outage_during_the_probe_is_not_a_bad_token(self) -> None:
        with self.patched_request((503, {}, b"{}")):
            with self.assertRaises(self.build.GithubError) as caught:
                self.build.assert_read_only_token(self.build.load_settings(), "homelab")
        self.assertTrue(self.build.is_github_outage(caught.exception))

    def test_a_rate_limited_403_is_not_the_read_only_proof(self) -> None:
        """GitHub uses 403 for a missing permission and for its own rate limit.

        Only the first proves the token is read-only; a rate-limited check proved
        nothing, so the run defers to the next minute instead of passing or
        opening a card about a token that may be fine.
        """
        answer = (
            403,
            {"X-RateLimit-Remaining": "0"},
            b'{"message": "API rate limit exceeded for user ID 1."}',
        )
        with self.patched_request(answer):
            with self.assertRaises(self.build.GithubError) as caught:
                self.build.assert_read_only_token(self.build.load_settings(), "homelab")
        self.assertTrue(self.build.is_github_outage(caught.exception))

    def test_a_secondary_rate_limit_403_is_told_from_a_permission_one(self) -> None:
        """The message says it even when a proxy in front reset the budget header."""
        answer = (
            403,
            {},
            b'{"message": "You have exceeded a secondary rate limit."}',
        )
        with self.patched_request(answer):
            with self.assertRaises(self.build.GithubError):
                self.build.assert_read_only_token(self.build.load_settings(), "homelab")

    def test_the_probe_ref_is_different_on_every_call(self) -> None:
        """A fixed name could one day be a real branch; the suffix rules that out."""
        seen: list[str] = []

        def answer(method, url, headers):
            seen.append(url)
            return (403, {}, b'{"message": "Resource not accessible"}')

        with self.patched_request(answer):
            self.build.assert_read_only_token(self.build.load_settings(), "homelab")
            self.build.assert_read_only_token(self.build.load_settings(), "homelab")
        self.assertNotEqual(seen[0], seen[1])

    def test_a_deleted_repository_is_forgotten_and_a_refused_one_is_kept(self) -> None:
        state = {
            "refs": {
                "gone/develop": {"status": "ok"},
                "hidden/main": {"status": "ok"},
            },
            "invisible": ["gone"],
        }
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: {"gone": "gone", "hidden": "refused"}[name]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    self.build.resolve_invisible(state, [], self.tmp / "no-site"), []
                )
        finally:
            self.build.probe_repo = original
        self.assertNotIn("gone/develop", state["refs"], "a deleted repository was kept")
        self.assertNotIn(
            "gone", state["invisible"], "a deleted repository stays on the index"
        )
        self.assertIn(
            "hidden/main", state["refs"], "a refused repository lost its branches"
        )
        self.assertEqual(state["invisible"], ["hidden"])

    def test_a_deleted_repository_loses_its_tree_and_its_row(self) -> None:
        """A repository GitHub answers 404 for stops answering on the site.

        A branch that goes away is handled by `execute`, which removes the tree
        it published. A repository that goes away is forgotten before the plan,
        so no decision names it and that removal is never reached: every page of
        every branch it had keeps being served under `/<repo>/` for ever.
        """
        site = self.tmp / "repo-gone-site"
        for name in ("gone/index.html", "gone/main/index.html", "kept/index.html"):
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["gone/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        state["refs"]["gone/develop"] = {"status": "ok", "built_at": self.build.now_iso()}
        state["refs"]["kept/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        state["invisible"] = ["gone"]
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: {"gone": "gone", "kept": "refused"}[name]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    self.build.resolve_invisible(state, ["elsewhere"], site), []
                )
        finally:
            self.build.probe_repo = original
        self.assertFalse(
            (site / "gone").exists(), "a deleted repository's site still answers"
        )
        self.assertTrue(
            (site / "kept/index.html").is_file(),
            "a repository the token still sees lost its site",
        )
        self.assertEqual(state["refs"], {"kept/main": state["refs"].get("kept/main")})
        self.assertNotIn(
            "gone", state["invisible"], "the deleted repository stays on the index"
        )
        self.assertEqual(state["invisible"], ["kept"])


    def test_a_repository_the_token_only_lost_access_to_keeps_its_tree(self) -> None:
        """A refused repository is not deleted: the token lost it, not GitHub.

        Its site stays frozen behind the index row that says why. Removing it
        would make a permissions mistake destroy the served copy of a site.
        """
        site = self.tmp / "repo-hidden-site"
        target = site / "hidden/main/index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["hidden/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: "refused"
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.build.resolve_invisible(state, [], site)
        finally:
            self.build.probe_repo = original
        self.assertTrue(
            (site / "hidden/main/index.html").is_file(),
            "an unreadable repository's site was removed",
        )
        self.assertIn("hidden/main", state["refs"])
        self.assertEqual(state["invisible"], ["hidden"])

    def test_a_failed_removal_keeps_the_rows_so_the_next_run_retries(self) -> None:
        """Forgetting the rows before the tree is gone would lose the retry.

        The tree is the only thing that keeps answering, so a removal that
        failed has to leave the state entry behind: the next run probes the name
        again, gets its 404 again and tries once more.
        """
        site = self.tmp / "repo-retry-site"
        target = site / "gone/main/index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["gone/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        originals = (self.build.probe_repo, self.build.shutil.rmtree)

        def broken(path: Path, *args, **kwargs):
            raise OSError(13, "Permission denied")

        self.build.probe_repo = lambda name: "gone"
        self.build.shutil.rmtree = broken
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    self.build.resolve_invisible(state, [], site)
        finally:
            self.build.probe_repo, self.build.shutil.rmtree = originals
        self.assertIn("gone/main", state["refs"], "the failed removal lost its retry")
        self.assertIn("could not remove", err.getvalue(), "the failure was not reported")
        self.assertEqual(out.getvalue().strip(), "", "a failed removal claims success")

    def test_a_symlink_where_a_repository_tree_belongs_is_unlinked(self) -> None:
        """A symlink is not a tree, and `rmtree` refuses it.

        Left in place it would keep being served and keep the removal failing on
        every run, so the link goes and what it points at stays.
        """
        site = self.tmp / "repo-link-site"
        site.mkdir(parents=True, exist_ok=True)
        outside = self.tmp / "repo-link-target"
        outside.mkdir(parents=True, exist_ok=True)
        (outside / "index.html").write_text(PAGE, encoding="utf-8")
        (site / "gone").symlink_to(outside, target_is_directory=True)
        state = self.build.empty_state()
        state["refs"]["gone/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: "gone"
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.build.resolve_invisible(state, [], site)
        finally:
            self.build.probe_repo = original
        self.assertFalse((site / "gone").exists(), "the symlink still answers")
        self.assertTrue(
            (outside / "index.html").is_file(), "the link's target was deleted"
        )

    def test_a_repository_named_like_a_builder_directory_deletes_nothing(self) -> None:
        """`/brand/` and `/sites/` are the builder's, not a repository's.

        A repository may be named either — the names pass `check_name`, and one
        could really be deleted on GitHub. Removing the directory because a
        state row names it would take the stylesheet or the catalogue with it.
        """
        site = self.tmp / "repo-reserved-site"
        for name in ("brand/ashulab.css", "sites/index.html"):
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["brand/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        state["refs"]["sites/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: "gone"
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.build.resolve_invisible(state, [], site)
        finally:
            self.build.probe_repo = original
        self.assertTrue(
            (site / "brand/ashulab.css").is_file(), "the brand assets were deleted"
        )
        self.assertTrue(
            (site / "sites/index.html").is_file(), "the catalogue was deleted"
        )
        self.assertNotIn("brand/main", state["refs"])

    def test_a_failed_removal_keeps_a_name_known_only_through_invisible(self) -> None:
        """The rows are the retry, and `invisible` may be the only row there is.

        A repository that was never built has no `refs` entry; its only trace is
        the `invisible` list. Dropping that on a failed removal would leave a
        served tree that nothing remembers and no run ever retries.
        """
        site = self.tmp / "repo-orphan-site"
        target = site / "gone/main/index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["invisible"] = ["gone"]
        originals = (self.build.probe_repo, self.build.shutil.rmtree)

        def broken(path: Path, *args, **kwargs):
            raise OSError(13, "Permission denied")

        self.build.probe_repo = lambda name: "gone"
        self.build.shutil.rmtree = broken
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.build.resolve_invisible(state, [], site)
        finally:
            self.build.probe_repo, self.build.shutil.rmtree = originals
        self.assertEqual(
            state["invisible"],
            ["gone"],
            "a failed removal forgot the only row that would retry it",
        )

    def test_a_dry_run_removes_no_repository_tree(self) -> None:
        """A dry run writes nothing, and a deletion is a write.

        The plan still has to be the one a real run would make, so the name is
        probed and the rows are dropped in memory; only the tree is left alone.
        """
        site = self.tmp / "repo-dry-site"
        target = site / "gone/main/index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(PAGE, encoding="utf-8")
        state = self.build.empty_state()
        state["refs"]["gone/main"] = {"status": "ok", "built_at": self.build.now_iso()}
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: "gone"
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.build.resolve_invisible(state, [], site, remove_sites=False)
        finally:
            self.build.probe_repo = original
        self.assertTrue(
            (site / "gone/main/index.html").is_file(),
            "a dry run deleted a repository's site",
        )
        self.assertNotIn("gone/main", state["refs"])

    def test_a_deleted_repository_removal_is_said_on_one_line(self) -> None:
        """The line an alert reads exists for a single removal, and says what happened."""
        state = {"refs": {"solo/main": {"status": "ok"}}, "invisible": []}
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: "gone"
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.build.resolve_invisible(state, [])
        finally:
            self.build.probe_repo = original
        printed = out.getvalue()
        self.assertIn(
            "# forgot solo: GitHub answers 404, so the repository is gone", printed
        )
        self.assertNotIn(
            "removal burst", printed, "one deletion was reported as a burst"
        )

    def test_a_run_that_forgets_several_says_so_for_the_alert(self) -> None:
        """One 404 deletes; several in one run is the narrowed-token shape.

        A fine-grained token answers the same 404 for a repository outside its
        selection, so the builder cannot tell that from a deletion. It deletes
        either way and prints this line, which the `DocsSiteRemovalBurst` rule
        matches, so the deletion is not silent.
        """
        state = {
            "refs": {"gone-a/main": {"status": "ok"}, "gone-b/main": {"status": "ok"}},
            "invisible": [],
        }
        original = self.build.probe_repo
        self.build.probe_repo = lambda name: "gone"
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.build.resolve_invisible(state, [])
        finally:
            self.build.probe_repo = original
        self.assertIn(
            "# removal burst: 2 repositories forgotten in one run"
            " (gone-a, gone-b); check that the token still selects them",
            out.getvalue(),
        )
        self.assertEqual(state["refs"], {}, "a burst kept state rows")

    def test_a_github_outage_does_not_fail_the_run(self) -> None:
        """An unreachable GitHub builds nothing, and breaks nothing either.

        The CronJob fires every minute and `JobFailed` opens a card for any
        failed run, so a transport blip must not exit non-zero: the next run is
        the retry, and nobody can act on a card for a network that came back.
        """
        original = self.build.list_repos
        try:

            def unreachable(owner: str) -> list[str]:
                raise self.build.GithubError(
                    None,
                    "https://api.github.com/user/repos: URLError: [Errno 113] Host is unreachable",
                )

            def github_broken(owner: str) -> list[str]:
                raise self.build.GithubError(502, "repository listing page 1: HTTP 502")

            def refused(owner: str) -> list[str]:
                raise self.build.GithubError(
                    401, "repository listing page 1: Bad credentials"
                )

            for name, answer in (("transport", unreachable), ("5xx", github_broken)):
                self.build.list_repos = answer
                err = io.StringIO()
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(err),
                ):
                    code = self.build.main([])
                self.assertEqual(
                    code, 0, f"a {name} failure is not the builder's failure"
                )
                self.assertIn("repository listing failed", err.getvalue())

            # An answer from GitHub itself is still a report: a refused token is
            # a defect somebody has to fix, so the run fails as before.
            self.build.list_repos = refused
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(self.build.main([]), 1)
        finally:
            self.build.list_repos = original

    def aside_root(self) -> Path:
        return self.tmp / "aside"

    def prune(
        self, state: dict, layout: dict, rebuilt: set[str]
    ) -> list[tuple[str, Path]]:
        return self.build.prune_sites(
            self.site, state, layout, rebuilt, self.aside_root()
        )

    def test_pruning_moves_the_tree_aside_when_a_repository_loses_its_second_branch(
        self,
    ) -> None:
        """`/handbook/main/` must stop answering once `/handbook/` is the site."""
        self.write_pages("solo/main/index.html", "solo/index.html")
        state = {"refs": {"solo/main": {"status": "ok", "path": "solo/main"}}}
        pruned = self.prune(state, {"solo": ["main"]}, {"solo"})
        self.assertEqual([repo for repo, _ in pruned], ["solo"])
        self.assertFalse(
            (self.site / "solo").exists(), "the stale two-level tree stayed"
        )
        self.assertTrue(
            (pruned[0][1] / "main/index.html").is_file(),
            "the old tree was deleted rather than set aside",
        )

    def test_a_gained_branch_moves_the_whole_repository(self) -> None:
        """One recorded path for the pair, so `<repo>/` is the leftover now."""
        self.write_pages("pair/index.html")
        state = {"refs": {"pair/main": {"status": "ok", "path": "pair"}}}
        pruned = self.prune(state, {"pair": ["main", "develop"]}, {"pair"})
        self.assertEqual([repo for repo, _ in pruned], ["pair"])
        self.assertFalse(
            (self.site / "pair/index.html").exists(), "the root index stayed"
        )

    def test_an_unchanged_shape_is_not_pruned(self) -> None:
        self.write_pages("pair/main/index.html")
        state = {"refs": {"pair/main": {"status": "ok", "path": "pair/main"}}}
        self.assertEqual(
            self.prune(state, {"pair": ["main", "develop"]}, {"pair"}),
            [],
            "a live site was moved",
        )
        self.assertTrue((self.site / "pair/main/index.html").is_file())

    def test_a_repository_this_run_does_not_rebuild_keeps_its_tree(self) -> None:
        """Only a rebuild can put the new shape back, so an idle run moves nothing."""
        self.write_pages("solo/main/index.html")
        state = {"refs": {"solo/main": {"status": "ok", "path": "solo/main"}}}
        self.assertEqual(self.prune(state, {"solo": ["main"]}, set()), [])
        self.assertTrue((self.site / "solo/main/index.html").is_file())

    def test_an_unrecorded_two_branch_shape_still_keeps_its_tree(self) -> None:
        """No `path` and two branches: the root index is a leftover, the rest stands.

        A state written before `path` was recorded says nothing about where the
        pair was published. The one thing the tree can be asked is whether the
        repository has a site at its own root, which only the one-branch shape
        writes — so with two branches planned, that index is the leftover and the
        tree moves whole. Guessing the other way would remove a live site.
        """
        self.write_pages("gained/index.html", "gained/main/index.html")
        state = {"refs": {"gained/main": {"status": "ok"}}}
        pruned = self.prune(state, {"gained": ["main", "develop"]}, {"gained"})
        self.assertEqual([repo for repo, _ in pruned], ["gained"])
        self.assertFalse(
            (self.site / "gained/index.html").exists(), "the stale root index stayed"
        )
        self.assertTrue(
            (pruned[0][1] / "main/index.html").is_file(),
            "the branch tree was deleted rather than set aside",
        )

    def test_an_unrecorded_one_branch_shape_is_not_guessed_at(self) -> None:
        """The shape the recorded path would have named is the shape it already has."""
        self.write_pages("kept/main/index.html")
        state = {"refs": {"kept/main": {"status": "ok"}}}
        self.assertEqual(self.prune(state, {"kept": ["main"]}, {"kept"}), [])
        self.assertTrue((self.site / "kept/main").is_dir())

    def test_an_unrecorded_shape_with_no_root_index_is_left_alone(self) -> None:
        """A two-branch tree with no site at the root has nothing stale to remove."""
        self.write_pages("plain/develop/index.html")
        state = {"refs": {"plain/develop": {"status": "ok"}}}
        self.assertEqual(
            self.prune(state, {"plain": ["main", "develop"]}, {"plain"}), []
        )
        self.assertTrue((self.site / "plain/develop").is_dir())

    def test_a_recorded_path_outside_one_or_two_segments_is_refused(self) -> None:
        for name, value in (
            ("parent", "../../etc"),
            ("three segments", "a/b/c"),
            ("absolute", "/etc/passwd"),
            ("empty", ""),
            ("not a string", 7),
        ):
            with self.subTest(case=name):
                self.assertEqual(self.build._safe_site_path(value), "")
        self.assertEqual(self.build._safe_site_path("repo"), "repo")
        self.assertEqual(self.build._safe_site_path("repo/main"), "repo/main")

    def test_the_planned_layout_includes_what_this_run_builds(self) -> None:
        """The path follows the run's end state, not the one it starts in."""
        state = {"refs": {"pair/main": {"status": "ok"}}}
        decisions = [
            self.build.Decision("pair", "main", "build"),
            self.build.Decision("pair", "develop", "build"),
        ]
        self.assertEqual(
            self.build.planned_layout(state, ("main", "develop"), decisions),
            {"pair": ["main", "develop"]},
        )
        # An `absent` branch holds no documentation, so it never names a path.
        decisions = [
            self.build.Decision("hold", "main", "build"),
            self.build.Decision("hold", "develop", "absent"),
        ]
        self.assertEqual(
            self.build.planned_layout({}, ("main", "develop"), decisions),
            {"hold": ["main"]},
        )

    def test_clock_and_ago_read_the_states_timestamps(self) -> None:
        moment = "2026-11-18T00:46:45+00:00"
        self.assertEqual(self.build._clock(moment), "2026-11-18 00:46 UTC")
        self.assertEqual(self.build._clock(None), "never")
        self.assertEqual(self.build._clock("not a date"), "not a date")
        self.assertEqual(self.build._ago(None), "never")

    def test_a_path_names_no_branch_when_the_repository_publishes_one(self) -> None:
        """A repository on one branch is served at `/repo/`, not `/repo/ref/`."""
        self.assertEqual(self.build.site_path("handbook", "main", ["main"]), "handbook")
        self.assertEqual(
            self.build.site_path("homelab", "main", ["main", "develop"]), "homelab/main"
        )
        # A ref outside the published list has no site, so it names none.
        self.assertEqual(
            self.build.site_path("homelab", "develop", ["main"]), "homelab"
        )

    def test_the_open_branch_is_the_one_the_repository_publishes(self) -> None:
        self.assertEqual(self.build.open_ref(["main", "develop"]), "develop")
        self.assertEqual(self.build.open_ref(["main"]), "main")
        self.assertEqual(self.build.open_ref(["develop"]), "develop")
        self.assertIsNone(self.build.open_ref([]))

    def test_the_layout_follows_the_branches_that_have_a_site(self) -> None:
        """Only a branch with a site takes a segment; `absent` does not.

        A `failed` pair that published before still owns its path, so a bad day
        does not change a repository's URL shape.
        """
        state = {
            "refs": {
                "handbook/main": {"status": "ok"},
                "handbook/develop": {"status": "absent"},
                "homelab/main": {"status": "ok"},
                "homelab/develop": {
                    "status": "failed",
                    "built_at": "2026-12-01T00:00:00Z",
                },
                "gone/main": {"status": "failed"},
            }
        }
        layout = self.build.layout_of(state, ("main", "develop"))
        self.assertEqual(layout["handbook"], ["main"])
        self.assertEqual(layout["homelab"], ["main", "develop"])
        # A pair that never published has no site, so it does not name one.
        self.assertNotIn("gone", layout)

    def test_an_absent_pair_that_published_before_is_not_published_now(self) -> None:
        """A branch that no longer exists owns no path, whatever it built before.

        The old rule counted the recorded `built_at`, so a pair that vanished
        kept its URL in the layout — and every link and row that follows it.
        """
        state = {
            "refs": {
                "pair/main": {"status": "ok", "built_at": self.build.now_iso()},
                "pair/develop": {
                    "status": "absent",
                    "detail": "no such branch",
                    "built_at": "2026-11-21T00:00:00Z",
                },
            }
        }
        self.assertEqual(
            self.build.layout_of(state, ("main", "develop"), self.site),
            {"pair": ["main"]},
        )

    def test_a_site_at_the_repository_root_names_its_one_branch(self) -> None:
        """The one-branch shape is read off the tree, not only off the state.

        A run killed between its two renames leaves a site and no `ok` entry; the
        shape must not move under it, and the root index belongs to the branch the
        state names when that is the only one.
        """
        self.write_pages("solo/index.html")
        layout = self.build.layout_of(
            {"refs": {"solo/main": {"status": "failed"}}},
            ("main", "develop"),
            self.site,
        )
        self.assertEqual(layout["solo"], ["main"])

    def test_a_root_index_is_not_attributed_to_a_two_branch_repository(self) -> None:
        """A leftover root index must not invent a third branch-less site."""
        self.write_pages("pair/index.html", "pair/main/index.html")
        layout = self.build.layout_of(
            {
                "refs": {
                    "pair/main": {"status": "ok"},
                    "pair/develop": {"status": "ok"},
                }
            },
            ("main", "develop"),
            self.site,
        )
        self.assertEqual(layout["pair"], ["main", "develop"])

    def test_a_card_title_and_its_rows_agree_on_the_path_shape(self) -> None:
        """The title must not link `/repo/` above rows linking `/repo/ref/`.

        `published` lags the layout by one build, so sizing the title from it
        would put the two halves of one card on different paths.
        """
        state = {
            "refs": {
                "pair/main": {"status": "ok", "built_at": self.build.now_iso()},
                "pair/develop": {"status": "ok", "built_at": self.build.now_iso()},
            }
        }
        # Only `main` has landed on disk so far: `published` is one branch, the
        # layout is two, and every link on the card must follow the layout.
        self.write_pages("pair/main/index.html")
        self.build.write_index(self.site, state)
        page = self.read("sites/index.html")
        self.assertIn('href="/pair/main/"', page, "the card title used the short path")
        self.assertNotIn('href="/pair/"', page, "the card mixed two path shapes")

    def test_presence_without_a_layout_checks_both_shapes(self) -> None:
        """Neither shape holding an index is the only thing that means "lost".

        Without a layout the builder still has to be able to say a site is there:
        reporting a present site as lost would rebuild it every run.
        """
        self.write_pages("solo/index.html")
        self.assertFalse(
            self.build.published_missing("solo", "main"),
            "a site at the repository root was read as lost",
        )
        self.write_pages("pair/main/index.html")
        self.assertFalse(
            self.build.published_missing("pair", "main"),
            "a site in a branch directory was read as lost",
        )
        self.assertTrue(
            self.build.published_missing("nothing", "main"),
            "a repository with no site at all was read as present",
        )

    def test_a_published_site_moves_when_its_layout_collapses(self) -> None:
        """The served index decides presence, and a collapsed layout reads as lost."""
        layout = {"solo": ["main"], "pair": ["main", "develop"]}
        self.write_pages("pair/main/index.html")
        self.assertFalse(self.build.published_missing("pair", "main", layout))
        # `solo` publishes one branch, so its site belongs at `site/solo/`, and
        # a two-level tree left by an earlier run is the loss the rebuild repairs.
        self.write_pages("solo/main/index.html")
        self.assertTrue(self.build.published_missing("solo", "main", layout))


if __name__ == "__main__":
    unittest.main()
