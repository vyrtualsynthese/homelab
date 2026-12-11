import pathlib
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
        manifest = route_inventory.render_chart(FIXTURE_CHART)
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
                route_inventory.render_chart(chart)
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
                    route_inventory.render_chart(chart)
            after = set(pathlib.Path(tempfile.gettempdir()).glob("route-inventory-*"))
        finally:
            import shutil

            shutil.rmtree(chart, ignore_errors=True)
        self.assertEqual(after - before, set())


if __name__ == "__main__":
    unittest.main()
