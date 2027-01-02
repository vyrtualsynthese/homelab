import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import route_inventory  # noqa: E402

FIXTURE_CHART = (
    HACK / "fixtures" / "docsgen" / "cluster" / "helm" / "media-stack" / "fixture"
)


class RenderChartTests(unittest.TestCase):
    def test_a_fixture_chart_renders_the_route_it_declares(self):
        manifest = route_inventory.render_chart(FIXTURE_CHART, cache=False)
        self.assertIn("Host(`fixture.kub.local`)", manifest)

    def test_a_missing_dependency_is_a_build_failure(self):
        chart = pathlib.Path(tempfile.mkdtemp())
        try:
            (chart / "Chart.yaml").write_text(
                "apiVersion: v2\nname: broken\n"
                "dependencies: [{name: upstream, version: 1.0.0, repository: https://example.invalid}]\n",
                encoding="utf-8",
            )
            with self.assertRaises(route_inventory.RenderError) as caught:
                route_inventory.render_chart(chart, cache=False)
        finally:
            import shutil

            shutil.rmtree(chart, ignore_errors=True)
        self.assertEqual(caught.exception.returncode, 3)
        self.assertIn("helm dependency build", str(caught.exception))

    def test_a_failure_in_the_temporary_setup_leaves_no_copied_config(self):
        chart = pathlib.Path(tempfile.mkdtemp())
        before = set(pathlib.Path(tempfile.gettempdir()).glob("route-inventory-*"))
        try:
            (chart / "Chart.yaml").write_text(
                "apiVersion: v2\nname: copy\n"
                "dependencies: [{name: upstream, version: 1.0.0, repository: https://example.invalid}]\n",
                encoding="utf-8",
            )
            with mock.patch.object(
                route_inventory, "_private_repo_env", side_effect=RuntimeError("setup failed")
            ):
                with self.assertRaises(RuntimeError):
                    route_inventory.render_chart(chart, cache=False)
            after = set(pathlib.Path(tempfile.gettempdir()).glob("route-inventory-*"))
        finally:
            import shutil

            shutil.rmtree(chart, ignore_errors=True)
        self.assertEqual(after - before, set())


class RenderCacheTests(unittest.TestCase):
    """The cache is what lets three checks share one render; it must not outlive its input."""

    def setUp(self):
        self.cache = pathlib.Path(tempfile.mkdtemp(prefix="render-cache-"))
        self.addCleanup(shutil.rmtree, self.cache, True)
        self.env = mock.patch.dict(
            os.environ, {route_inventory.CACHE_ENV: str(self.cache)}
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        route_inventory._helm_version.cache_clear()
        self.addCleanup(route_inventory._helm_version.cache_clear)
        self.templates: list[list[str]] = []
        self.run = mock.patch.object(
            route_inventory.subprocess, "run", side_effect=self.fake_run
        )
        self.run.start()
        self.addCleanup(self.run.stop)

    def fake_run(self, argv, **kwargs):
        if argv[1:3] == ["version", "--short"]:
            return subprocess.CompletedProcess(argv, 0, "v3.7.19", "")
        if len(argv) > 1 and argv[1] == "template":
            self.templates.append(list(argv))
            return subprocess.CompletedProcess(
                argv, 0, f"kind: ConfigMap # render {len(self.templates)}\n", ""
            )
        return subprocess.CompletedProcess(argv, 0, "", "")

    def test_a_second_render_is_answered_from_the_cache(self):
        first = route_inventory.render_chart(FIXTURE_CHART)
        second = route_inventory.render_chart(FIXTURE_CHART)
        self.assertEqual(first, second)
        self.assertEqual(len(self.templates), 1)
        self.assertEqual(
            len(list((self.cache / "manifests").glob("*.yaml"))), 1
        )

    def test_editing_a_chart_file_renders_again(self):
        chart = self.cache / "chart"
        shutil.copytree(FIXTURE_CHART, chart)
        route_inventory.render_chart(chart)
        with (chart / "values.yaml").open("a", encoding="utf-8") as values:
            values.write("\n# a change the cache must notice\n")
        route_inventory.render_chart(chart)
        self.assertEqual(len(self.templates), 2)

    def test_the_cache_can_be_turned_off(self):
        os.environ[route_inventory.CACHE_ENV] = "off"
        route_inventory.render_chart(FIXTURE_CHART)
        route_inventory.render_chart(FIXTURE_CHART)
        self.assertEqual(len(self.templates), 2)
        self.assertFalse((self.cache / "manifests").exists())

    def test_the_gate_check_writes_the_manifest_every_other_check_reads(self):
        route_inventory.check_chart(FIXTURE_CHART)
        manifest = route_inventory.render_chart(FIXTURE_CHART)
        self.assertIn("kind: ConfigMap", manifest)
        self.assertEqual(len(self.templates), 1)
        self.assertEqual(
            len(list((self.cache / "manifests").glob(f"*-{route_inventory.RELEASE}.yaml"))), 1
        )

    def test_the_check_command_shares_the_default_release(self):
        with mock.patch.object(route_inventory, "check_chart") as checked:
            self.assertEqual(route_inventory.main(["check", "chart"]), 0)
        checked.assert_called_once_with("chart", release=route_inventory.RELEASE)


if __name__ == "__main__":
    unittest.main()
