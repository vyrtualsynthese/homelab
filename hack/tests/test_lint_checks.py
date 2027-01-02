"""The language linters in the shared gate catch a seeded violation.

Each lens runs the real tool on a throwaway git checkout, so the test proves
the check fails on a defect and passes a clean tree, not just that the tool
exists.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
REPO = HACK.parent
sys.path.insert(0, str(HACK))

import check_lint  # noqa: E402

CONFIGS = (".shellcheckrc", ".yamllint.yml", "ruff.toml")


def git_tree(files: dict[str, str | bytes], configs: bool = True) -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    if configs:
        for name in CONFIGS:
            shutil.copy(REPO / name, root / name)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(root), "add", "-A"], check=True, capture_output=True
    )
    return root


class LintCheckTests(unittest.TestCase):
    def setUp(self):
        self.roots: list[pathlib.Path] = []

    def tearDown(self):
        for root in self.roots:
            shutil.rmtree(root)

    def tree(self, files: dict[str, str | bytes], configs: bool = True) -> pathlib.Path:
        root = git_tree(files, configs=configs)
        self.roots.append(root)
        return root

    def assertFailsThenPasses(
        self, lens: str, bad: dict[str, str], good: dict[str, str]
    ):
        bad_root = self.tree(bad)
        self.assertNotEqual(
            check_lint.lint(bad_root, lens), 0, f"{lens} missed a seeded violation"
        )
        good_root = self.tree(good)
        self.assertEqual(
            check_lint.lint(good_root, lens), 0, f"{lens} failed a clean tree"
        )

    def test_shellcheck_catches_an_unquoted_variable(self):
        self.assertFailsThenPasses(
            "shellcheck",
            {"hack/demo.sh": "#!/usr/bin/env bash\nls $HOME\n"},
            {"hack/demo.sh": '#!/usr/bin/env bash\nls "$HOME"\n'},
        )

    def test_yamllint_catches_a_trailing_space(self):
        self.assertFailsThenPasses(
            "yamllint",
            {"app.yaml": "name: demo \n"},
            {"app.yaml": "name: demo\n"},
        )

    def test_yamllint_accepts_the_crlf_argocd_files(self):
        root = self.tree(
            {
                "cluster/argocd/projects/demo.yaml": b"apiVersion: v1\r\nkind: Application\r\n"
            }
        )
        self.assertEqual(check_lint.lint(root, "yamllint"), 0)

    def test_yamllint_skips_helm_templates(self):
        # Go template syntax is not YAML; helm lint and helm template check it.
        root = self.tree(
            {
                "cluster/helm/app/templates/configmap.yaml": "data:\n  x: {{ .Values.x | quote }}\n"
            }
        )
        self.assertEqual(check_lint.lint(root, "yamllint"), 0)

    def test_actionlint_catches_a_workflow_with_no_runs_on(self):
        self.assertFailsThenPasses(
            "actionlint",
            {
                ".github/workflows/ci.yml": (
                    "name: ci\non: push\njobs:\n  x:\n    steps:\n      - run: echo ok\n"
                )
            },
            {
                ".github/workflows/ci.yml": (
                    "name: ci\non: push\njobs:\n  x:\n    runs-on: ubuntu-latest\n"
                    "    steps:\n      - run: echo ok\n"
                )
            },
        )

    def test_ruff_catches_an_undefined_name(self):
        self.assertFailsThenPasses(
            "ruff",
            {"hack/demo.py": "print(not_defined)\n"},
            {"hack/demo.py": "print('ok')\n"},
        )

    def test_ansible_lint_catches_a_shell_where_a_module_belongs(self):
        self.assertFailsThenPasses(
            "ansible-lint",
            {
                "ansible/play.yml": (
                    "---\n- name: Demo\n  hosts: localhost\n  tasks:\n"
                    "    - name: Cleanup\n      ansible.builtin.shell: echo hi\n"
                )
            },
            {
                "ansible/play.yml": (
                    "---\n- name: Demo\n  hosts: localhost\n  tasks:\n"
                    "    - name: Message\n      ansible.builtin.debug:\n        msg: ok\n"
                )
            },
        )
