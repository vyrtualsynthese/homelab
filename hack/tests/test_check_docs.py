import contextlib
import io
import pathlib
import shutil
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_docs  # noqa: E402
import gen_docs  # noqa: E402

FIXTURE_DOCS = HACK / "fixtures" / "docs"


@contextlib.contextmanager
def temp_tree(files: dict[str, str]):
    root = pathlib.Path(tempfile.mkdtemp())
    try:
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        yield root
    finally:
        shutil.rmtree(root)


@contextlib.contextmanager
def fixture_root(nav_extra: str = "", unlisted: bool = False):
    root = pathlib.Path(tempfile.mkdtemp())
    try:
        for source in FIXTURE_DOCS.rglob("*"):
            if not source.is_file():
                continue
            target = root / source.relative_to(FIXTURE_DOCS)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        if unlisted:
            page = root / "docs" / "things" / "two.md"
            page.parent.mkdir(parents=True, exist_ok=True)
            page.write_text("# Two\n\nNot listed, and that is the fixture.\n", encoding="utf-8")
        if nav_extra:
            mkdocs = root / "mkdocs.yml"
            mkdocs.write_text(mkdocs.read_text(encoding="utf-8") + nav_extra, encoding="utf-8")
        yield root
    finally:
        shutil.rmtree(root)


class ReferenceTests(unittest.TestCase):
    def test_a_cited_path_with_an_anchor_resolves(self):
        with temp_tree({"docs/a.md": "see docs/b.md#later\n", "docs/b.md": "# Later\n"}) as root:
            self.assertEqual(check_docs.reference_problems(root), [])

    def test_a_cited_path_in_a_yaml_comment_that_is_missing_is_reported(self):
        with temp_tree({"docs/a.md": "x\n", "chart/values.yaml": "# see docs/gone.md\n"}) as root:
            self.assertEqual(check_docs.reference_problems(root), ["chart/values.yaml: docs/gone.md"])

    def test_a_crlf_citation_resolves(self):
        with temp_tree({"docs/a.md": "x\r\nsee docs/b.md\r\n", "docs/b.md": "y\r\n"}) as root:
            self.assertEqual(check_docs.reference_problems(root), [])

    def test_a_path_inside_superpowers_is_not_checked(self):
        with temp_tree({"docs/a.md": "x\n", "docs/superpowers/plans/p.md": "see docs/gone.md\n"}) as root:
            self.assertEqual(check_docs.reference_problems(root), [])


class NavTests(unittest.TestCase):
    def test_a_page_missing_from_the_nav_is_reported(self):
        with fixture_root(unlisted=True) as root:
            self.assertEqual(check_docs.nav_problems(root), ["docs/things/two.md: no nav entry"])

    def test_a_nav_entry_with_no_file_is_reported(self):
        with fixture_root(nav_extra="  - Missing: things/ghost.md\n") as root:
            self.assertEqual(check_docs.nav_problems(root), ["mkdocs.yml: things/ghost.md does not exist"])

    def test_a_directory_in_the_nav_says_so(self):
        with fixture_root(nav_extra="  - A folder: things/\n") as root:
            self.assertTrue(any("is a directory" in p for p in check_docs.nav_problems(root)))

    def test_a_not_in_nav_pattern_matches_the_page_itself(self):
        with fixture_root(unlisted=True, nav_extra="") as root:
            config = root / "mkdocs.yml"
            config.write_text(
                config.read_text(encoding="utf-8") + "not_in_nav: |\n  things/*.md\n", encoding="utf-8"
            )
            self.assertEqual(check_docs.nav_problems(root), [])

    def test_a_url_in_the_nav_is_ignored(self):
        with fixture_root(nav_extra="  - Board: https://vikunja.kub.local\n") as root:
            self.assertEqual(check_docs.nav_problems(root), [])


class CatalogueTests(unittest.TestCase):
    def test_a_row_without_an_application_is_reported(self):
        with temp_tree(
            {
                "cluster/argocd/projects/a/real.yaml": "kind: Application\nmetadata: {name: real}\nspec: {}\n",
                "docs/how-it-works/applications.md": "| `real` | x |\n| `ghost` | x |\n",
            }
        ) as root:
            self.assertEqual(
                check_docs.catalogue_problems(root),
                ["docs/how-it-works/applications.md: row `ghost` has no Application"],
            )

    def test_an_application_without_a_row_is_reported(self):
        with temp_tree(
            {
                "cluster/argocd/projects/a/real.yaml": "kind: Application\nmetadata: {name: real}\nspec: {}\n",
                "docs/how-it-works/applications.md": "| `real` | x |\n",
                "cluster/argocd/projects/a/new.yaml": "kind: Application\nmetadata: {name: new}\nspec: {}\n",
            }
        ) as root:
            self.assertEqual(
                check_docs.catalogue_problems(root),
                ["docs/how-it-works/applications.md: Application `new` has no row"],
            )

    def test_an_application_without_a_name_is_named_by_its_file_stem(self):
        with temp_tree(
            {
                "cluster/argocd/projects/a/real.yaml": "kind: Application\nmetadata: {}\nspec: {}\n",
                "docs/how-it-works/applications.md": "| `real` | x |\n",
            }
        ) as root:
            self.assertEqual(check_docs.catalogue_problems(root), [])


EXEMPTION_PAGE = """# Charts

A chart that pins no versioned tag states why on a line in `Chart.yaml`. Two do:

| Chart | Why the check does not read it |
|---|---|
| `argocd` | the controller image belongs to a dependency |
| `platform/network-policy` | renders `NetworkPolicy` objects only |

`hack/check-app-version.sh` enforces this.
"""

ANNOTATED = "appVersion: 0.0.0\n# appVersion-check: exempt — a reason\n"


class AppVersionTableTests(unittest.TestCase):
    def test_a_table_that_agrees_with_the_charts_passes(self):
        with temp_tree(
            {
                "cluster/helm/argocd/Chart.yaml": ANNOTATED,
                "cluster/helm/platform/network-policy/Chart.yaml": ANNOTATED,
                "docs/charts/README.md": EXEMPTION_PAGE,
            }
        ) as root:
            self.assertEqual(check_docs.appversion_problems(root), [])

    def test_an_annotated_chart_with_no_row_is_reported(self):
        with temp_tree(
            {
                "cluster/helm/argocd/Chart.yaml": ANNOTATED,
                "cluster/helm/platform/network-policy/Chart.yaml": ANNOTATED,
                "cluster/helm/docs-site/Chart.yaml": ANNOTATED,
                "docs/charts/README.md": EXEMPTION_PAGE,
            }
        ) as root:
            self.assertEqual(
                check_docs.appversion_problems(root),
                ["docs/charts/README.md: chart `docs-site` carries the annotation and has no row"],
            )

    def test_a_row_with_no_annotation_is_reported(self):
        page = EXEMPTION_PAGE.replace("Two do:", "Three do:").replace(
            "| `platform/network-policy` | renders `NetworkPolicy` objects only |\n",
            "| `platform/network-policy` | renders `NetworkPolicy` objects only |\n"
            "| `docs-site` | gone |\n",
        )
        with temp_tree(
            {
                "cluster/helm/argocd/Chart.yaml": ANNOTATED,
                "cluster/helm/platform/network-policy/Chart.yaml": ANNOTATED,
                "docs/charts/README.md": page,
            }
        ) as root:
            self.assertEqual(
                check_docs.appversion_problems(root),
                ["docs/charts/README.md: row `docs-site` names a chart with no annotation"],
            )

    def test_a_count_word_that_disagrees_is_reported(self):
        page = EXEMPTION_PAGE.replace("Two do:", "Five do:")
        with temp_tree(
            {
                "cluster/helm/argocd/Chart.yaml": ANNOTATED,
                "cluster/helm/platform/network-policy/Chart.yaml": ANNOTATED,
                "docs/charts/README.md": page,
            }
        ) as root:
            self.assertEqual(
                check_docs.appversion_problems(root),
                ["docs/charts/README.md: `Five do` against 2 rows"],
            )

    def test_a_page_with_no_exemption_table_is_reported(self):
        with temp_tree({"docs/charts/README.md": "# Charts\n\nNothing here.\n"}) as root:
            self.assertEqual(
                check_docs.appversion_problems(root),
                ["docs/charts/README.md: no `| Chart | Why the check does not read it |` table"],
            )


class SecretsTests(unittest.TestCase):
    def test_a_private_key_block_is_reported(self):
        with temp_tree({"docs/a.md": "-----BEGIN OPENSSH PRIVATE KEY-----\n"}) as root:
            self.assertEqual(len(check_docs.secret_problems(root)), 1)

    def test_an_access_key_id_is_reported(self):
        with temp_tree({"docs/a.md": "key AKIAIOSFODNN7EXAMPLE here\n"}) as root:
            self.assertEqual(len(check_docs.secret_problems(root)), 1)

    def test_a_password_assignment_is_reported(self):
        with temp_tree({"docs/a.md": "password: sup3r-s3cret-value\n"}) as root:
            self.assertEqual(len(check_docs.secret_problems(root)), 1)

    def test_a_placeholder_is_not(self):
        with temp_tree({"docs/a.md": "token: `<from the operator>`\npassword: REDACTED\n"}) as root:
            self.assertEqual(check_docs.secret_problems(root), [])

    def test_a_secret_name_and_its_keys_are_not(self):
        with temp_tree({"docs/a.md": "The Secret `backup-restic` holds RESTIC_PASSWORD.\n"}) as root:
            self.assertEqual(check_docs.secret_problems(root), [])

    def test_a_prefixed_variable_with_a_value_is_reported(self):
        with temp_tree({"docs/a.md": "RESTIC_PASSWORD=sup3r-s3cret-value\n"}) as root:
            self.assertEqual(len(check_docs.secret_problems(root)), 1)

    def test_an_underscored_setting_with_a_value_is_reported(self):
        with temp_tree({"docs/a.md": "grafana_admin_password: sup3r-s3cret-value\n"}) as root:
            self.assertEqual(len(check_docs.secret_problems(root)), 1)


BANNER = """> **In one line.** What it answers.
> **Use it when** x · **Verified** 2026-11-22 · **Kind:** explanation
>
> **Sources** `cluster/helm/backup/values.yaml`
"""


class BannerTests(unittest.TestCase):
    def test_a_complete_banner_passes(self):
        with temp_tree({"docs/a.md": "# A\n\n" + BANNER + "\nbody\n"}) as root:
            self.assertEqual(check_docs.banner_problems([root / "docs/a.md"], root), [])

    def test_a_missing_sources_line_is_named(self):
        page = BANNER.replace("> **Sources** `cluster/helm/backup/values.yaml`\n", "")
        with temp_tree({"docs/a.md": "# A\n\n" + page + "\nbody\n"}) as root:
            self.assertEqual(
                check_docs.banner_problems([root / "docs/a.md"], root), ["docs/a.md: missing Sources"]
            )

    def test_an_old_kind_label_is_named(self):
        page = BANNER.replace("explanation", "living page")
        with temp_tree({"docs/a.md": "# A\n\n" + page + "\nbody\n"}) as root:
            self.assertEqual(
                check_docs.banner_problems([root / "docs/a.md"], root),
                ["docs/a.md: kind `living page` is not one of explanation, how-to, reference, record"],
            )

    def test_a_generated_page_needs_no_five_line_banner(self):
        page = gen_docs.GENERATED_MARKER + "\n# A\n\nRegenerate: `python3 hack/gen_docs.py --write --only routes`\n"
        with temp_tree({"docs/a.md": page}) as root:
            self.assertEqual(check_docs.banner_problems([root / "docs/a.md"], root), [])

    def test_a_page_outside_docs_is_ignored(self):
        with temp_tree({"AGENTS.md": "# No banner here\n"}) as root:
            self.assertEqual(check_docs.banner_problems([root / "AGENTS.md"], root), [])

    def test_every_page_under_docs_is_checked_not_only_a_changed_one(self):
        with temp_tree(
            {
                "docs/a.md": "# A\n",
                "docs/sub/b.md": "# B\n",
                "docs/superpowers/c.md": "# C\n",
                "README.md": "# R\n",
            }
        ) as root:
            pages = [p.relative_to(root).as_posix() for p in check_docs.banner_pages(root)]
            self.assertEqual(pages, ["docs/a.md", "docs/sub/b.md", "docs/superpowers/c.md"])

    def test_banner_only_names_an_untouched_page(self):
        with temp_tree(
            {
                "docs/old.md": "# Old\n\nNo banner.\n",
                "docs/superpowers/c.md": "# C\n\nNo banner, and not read.\n",
            }
        ) as root:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = check_docs.main(["--only", "banner", "--root", str(root)])
            self.assertEqual(status, 1)
            self.assertIn("docs/old.md: missing In one line", output.getvalue())
            self.assertNotIn("docs/superpowers/c.md", output.getvalue())


ROUTES = """# Routes

## Internal over TLS (2)

| Host | Application | Namespace | Gate | TLS | Public? |
|---|---|---|---|---|---|
| `grafana.kub.internal` | grafana | `monitoring` | `lan-only` | internal CA | no |
| `legacy.kub.local` | legacy | `monitoring` | `lan-only` | internal CA | no |

## Internal without TLS (1)

| Host | Application | Namespace | Gate | TLS | Public? |
|---|---|---|---|---|---|
| `pgadmin.kub.internal` | pgadmin | `databases` | `lan-only` | none | no |
"""


class TlsHttpTests(unittest.TestCase):
    def test_a_live_page_calling_a_tls_host_over_http_is_reported(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": "Run it:\n\n```bash\ncurl http://grafana.kub.internal/api/v1/query\n```\n",
            }
        ) as root:
            self.assertEqual(
                check_docs.tls_http_problems(root),
                ["docs/runbooks/a.md:4: http://grafana.kub.internal"],
            )

    def test_the_https_call_is_not_reported(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": "```bash\ncurl https://grafana.kub.internal/api\n```\n",
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_host_the_page_lists_as_plain_http_is_not_reported(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": "```bash\ncurl http://pgadmin.kub.internal/browser/\n```\n",
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_kub_local_legacy_name_waits_for_card_936(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": "```bash\ncurl http://legacy.kub.local/\n```\n",
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_superpowers_plan_is_not_scanned(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/superpowers/plans/p.md": "```bash\ncurl http://grafana.kub.internal/\n```\n",
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_record_page_is_history_and_is_not_scanned(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/first-start.md": (
                    "> **In one line.** x\n> **Kind:** record\n\n"
                    "```bash\ncurl http://grafana.kub.internal/\n```\n"
                ),
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_chart_readme_is_scanned(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "cluster/helm/a/b/Chart.yaml": "apiVersion: v2\n",
                "cluster/helm/a/b/README.md": "```bash\ncurl http://grafana.kub.internal/\n```\n",
            }
        ) as root:
            self.assertEqual(
                check_docs.tls_http_problems(root),
                ["cluster/helm/a/b/README.md:2: http://grafana.kub.internal"],
            )

    def test_a_readme_outside_a_chart_is_not_scanned(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "cluster/helm/monitoring/grafana/export/x/README.md": (
                    "```bash\ncurl http://grafana.kub.internal/\n```\n"
                ),
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_redirect_probe_is_allowed(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": (
                    "```bash\n"
                    "curl -sI http://grafana.kub.internal/ | grep -i '^location'\n"
                    "curl -s -o /dev/null -w '%{http_code}' http://grafana.kub.internal/\n"
                    "```\n"
                ),
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_prose_and_inline_code_are_not_scanned(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": "Call `http://grafana.kub.internal/` only outside a fence.\n",
            }
        ) as root:
            self.assertEqual(check_docs.tls_http_problems(root), [])

    def test_a_host_followed_by_a_full_stop_is_still_reported(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": "```bash\n# the old address was http://grafana.kub.internal.\n```\n",
            }
        ) as root:
            self.assertEqual(
                check_docs.tls_http_problems(root),
                ["docs/runbooks/a.md:2: http://grafana.kub.internal"],
            )

    def test_an_xargs_i_is_not_a_head_probe(self):
        with temp_tree(
            {
                "docs/reference/routes.md": ROUTES,
                "docs/runbooks/a.md": (
                    "```bash\nfind . | xargs -I {} curl http://grafana.kub.internal/{}\n```\n"
                ),
            }
        ) as root:
            self.assertEqual(
                check_docs.tls_http_problems(root),
                ["docs/runbooks/a.md:2: http://grafana.kub.internal"],
            )


if __name__ == "__main__":
    unittest.main()
