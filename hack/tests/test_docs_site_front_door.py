"""The docs site's front door: `/` is a redirect, and the catalogue is at `/sites/`.

Every claim here is about what the served pod will answer later, and all of them
are read from the rendered chart — no cluster, no nginx needed:

* `/` answers 302 to the front page and never a file, because the catalogue the
  builder writes sits one directory down: a root `index.html` would be served
  instead of the redirect and the front door would quietly disappear;
* the redirect is decided on the served tree, not on the builder's state, so a
  handbook whose build failed (its previous site still serving) is still the
  front page, and a handbook that has never built falls back to `/sites/` — the
  catalogue — rather than to a 404;
* the front page is a chart value, refused at render time when it is blank or
  escapes the served tree, because the value is pasted into an nginx file path
  and a redirect target;
* nothing reads the retired headline values any more.
"""

import pathlib
import importlib.util
import subprocess
import sys
import unittest

import yaml

CLUSTER = pathlib.Path(__file__).resolve().parents[2] / "cluster"
CHART = CLUSTER / "helm" / "docs-site"
BUILDER = CHART / "files" / "build.py"
FRONT_PAGE = "handbook"


def builder():
    """The builder module, imported for its catalogue directory name."""
    spec = importlib.util.spec_from_file_location("docs_site_build_front_door", BUILDER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def docs(*extra):
    """The chart's rendered documents; a template error fails the test."""
    command = [
        "helm", "template", "docs-site", str(CHART),
        "-n", "docs", "--namespace", "docs",
    ]
    out = subprocess.run(command + list(extra), check=True, capture_output=True, text=True)
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def values():
    return yaml.safe_load((CHART / "values.yaml").read_text())


def by_kind(kind):
    return [d for d in docs() if d["kind"] == kind]


def nginx_conf():
    config = next(
        d for d in by_kind("ConfigMap")
        if d["metadata"]["name"].endswith("-nginx")
    )
    return config["data"]["nginx.conf"]


class FrontDoorTests(unittest.TestCase):
    def test_the_root_redirects_to_the_front_page(self):
        conf = nginx_conf()
        self.assertIn("location = / {", conf, "the root has no redirect of its own")
        self.assertIn(f"return 302 /{FRONT_PAGE}/;", conf)

    def test_the_redirect_is_decided_on_the_served_tree(self):
        """A failed build keeps the previous site, so presence on disk is the answer."""
        self.assertIn(
            f"if (-f /data/site/{FRONT_PAGE}/index.html)", nginx_conf()
        )

    def test_the_redirect_is_relative(self):
        """Behind Traefik the pod's port and scheme are not the reader's.

        nginx turns a relative redirect into an absolute URL using its own
        address unless told otherwise, which would send a browser to
        `http://docs.kub.internal:8080/…`.
        """
        self.assertIn("absolute_redirect off;", nginx_conf())

    def test_a_missing_front_page_falls_back_to_the_catalogue(self):
        self.assertIn("return 302 /sites/;", nginx_conf())

    def test_the_root_is_not_a_page(self):
        """A root index.html would be served in place of the redirect."""
        conf = nginx_conf()
        root = conf[conf.index("location = / {") :]
        self.assertNotIn("try_files $uri", root.split("location /")[0])

    def test_the_front_page_value_is_the_one_the_config_checks(self):
        self.assertEqual(values()["frontPage"], FRONT_PAGE)
        rendered = docs("--set", "frontPage=other")
        conf = next(
            d for d in rendered
            if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-nginx")
        )["data"]["nginx.conf"]
        self.assertIn("if (-f /data/site/other/index.html)", conf)
        self.assertIn("return 302 /other/;", conf)

    def test_a_front_page_outside_the_served_tree_is_refused(self):
        for bad in ("", "../etc", "a/b/c", "handbook/main/deeper"):
            with self.subTest(value=bad):
                result = subprocess.run(
                    ["helm", "template", "docs-site", str(CHART), "-n", "docs",
                     "--set", f"frontPage={bad}"],
                    capture_output=True, text=True,
                )
                self.assertNotEqual(result.returncode, 0, "an unsafe value rendered")


class CataloguePlacementTests(unittest.TestCase):
    def test_the_placeholder_is_the_catalogues_not_the_roots(self):
        deployment = by_kind("Deployment")[0]
        init = next(
            c for c in deployment["spec"]["template"]["spec"]["initContainers"]
            if c["name"] == "prepare-site"
        )
        script = init["command"][2]
        self.assertIn("/data/site/sites/index.html", script)
        self.assertNotIn("/data/site/index.html\"", script, "a page at the root")

    def test_the_chart_names_the_directory_the_builder_writes(self):
        """The path is a constant in the script and a literal in the chart.

        A rename in one and not the other would redirect to, or probe, a
        directory nothing writes — so both are read against the constant
        rather than against a second copy of the name written here.
        """
        sites = builder().SITES_DIR_NAME
        deployment = by_kind("Deployment")[0]
        init = next(
            c for c in deployment["spec"]["template"]["spec"]["initContainers"]
            if c["name"] == "prepare-site"
        )
        self.assertIn(f"/data/site/{sites}/index.html", init["command"][2])
        self.assertIn(f"return 302 /{sites}/;", nginx_conf())

    def test_the_probes_ask_for_a_page_not_the_redirect(self):
        """`/` answers 302 whether or not the served tree is there."""
        deployment = by_kind("Deployment")[0]
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        for probe in ("readinessProbe", "livenessProbe"):
            with self.subTest(probe=probe):
                self.assertEqual(container[probe]["httpGet"]["path"], "/sites/")

    def test_no_workload_reads_the_retired_headline_values(self):
        for document in by_kind("CronJob") + by_kind("Deployment"):
            env = (
                document["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
                if document["kind"] == "CronJob"
                else document["spec"]["template"]["spec"]["containers"]
            )
            names = [item["name"] for container in env for item in container.get("env", [])]
            self.assertNotIn("HEADLINE_REPO", names)
            self.assertNotIn("HEADLINE_TAGLINE", names)
        self.assertNotIn("headline", values(), "the retired block is still in values")


if __name__ == "__main__":
    unittest.main()
