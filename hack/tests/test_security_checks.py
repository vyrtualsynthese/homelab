"""The security scanners in the shared gate catch a seeded finding.

Each lens runs the real scanner on a throwaway tree, so the test proves the
check fails on a defect and passes a clean tree, not just that the tool
exists. Trivy and Semgrep run the pinned versions installed by the CI
`prepare` step; a workstation without them skips those lenses.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_security  # noqa: E402


def tree(files: dict[str, str]) -> pathlib.Path:
    root = pathlib.Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


class SecurityCheckTests(unittest.TestCase):
    def setUp(self):
        self.roots: list[pathlib.Path] = []

    def make(self, files: dict[str, str]) -> pathlib.Path:
        root = tree(files)
        self.roots.append(root)
        return root

    def tearDown(self):
        for root in self.roots:
            shutil.rmtree(root)

    def assertFailsThenPasses(
        self, lens: str, bad: dict[str, str], good: dict[str, str]
    ):
        bad_root = self.make(bad)
        self.assertNotEqual(
            check_security.check(bad_root, lens),
            0,
            f"{lens} missed a seeded finding",
        )
        good_root = self.make(good)
        self.assertEqual(
            check_security.check(good_root, lens),
            0,
            f"{lens} failed a clean tree",
        )

    @unittest.skipUnless(shutil.which("trivy"), "trivy is not installed")
    def test_trivy_config_catches_a_wildcard_cluster_role(self):
        self.assertFailsThenPasses(
            "trivy-config",
            {
                "rbac.yaml": (
                    "apiVersion: rbac.authorization.k8s.io/v1\n"
                    "kind: ClusterRole\n"
                    "metadata:\n"
                    "  name: demo\n"
                    "rules:\n"
                    '  - apiGroups: ["*"]\n'
                    '    resources: ["*"]\n'
                    '    verbs: ["get"]\n'
                )
            },
            {
                "config.yaml": (
                    "apiVersion: v1\n"
                    "kind: ConfigMap\n"
                    "metadata:\n"
                    "  name: demo\n"
                    "data:\n"
                    "  key: value\n"
                )
            },
        )

    @unittest.skipUnless(shutil.which("semgrep"), "semgrep is not installed")
    def test_semgrep_catches_a_shell_subprocess(self):
        self.assertFailsThenPasses(
            "semgrep",
            {
                "demo.py": (
                    "import subprocess\n"
                    "def run(cmd):\n"
                    "    subprocess.call(cmd, shell=True)\n"
                )
            },
            {"demo.py": 'print("ok")\n'},
        )


if __name__ == "__main__":
    unittest.main()
