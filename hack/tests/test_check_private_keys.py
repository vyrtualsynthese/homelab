import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HACK))

import check_private_keys  # noqa: E402

HEADER = "-----BEGIN OPENSSH PRIVATE KEY-----"


def git_tree(files: dict[str, str]) -> pathlib.Path:
    """A throwaway git checkout holding `files`, so git ls-files can name them."""
    root = pathlib.Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    return root


class PrivateKeyTests(unittest.TestCase):
    def setUp(self):
        self.roots: list[pathlib.Path] = []

    def tearDown(self):
        for root in self.roots:
            shutil.rmtree(root)

    def tree(self, files: dict[str, str]) -> pathlib.Path:
        root = git_tree(files)
        self.roots.append(root)
        return root

    def test_a_tracked_key_block_is_reported_with_its_path(self):
        root = self.tree({"cluster/helm/app/files/tls.pem": f"certificate\n{HEADER}\n"})
        self.assertEqual(
            check_private_keys.problems(root),
            ["cluster/helm/app/files/tls.pem:2: private key block"],
        )

    def test_a_plain_rsa_key_block_is_reported(self):
        root = self.tree({"fixture.key": "-----BEGIN RSA PRIVATE KEY-----\n"})
        self.assertEqual(len(check_private_keys.problems(root)), 1)

    def test_a_certificate_block_is_not_reported(self):
        root = self.tree({"cluster/helm/app/files/tls.crt": "-----BEGIN CERTIFICATE-----\n"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_a_public_key_block_is_not_reported(self):
        root = self.tree({"notes.txt": "-----BEGIN PUBLIC KEY-----\nssh-ed25519 AAAA example\n"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_an_untracked_key_block_is_not_reported(self):
        root = self.tree({"README": "x\n"})
        (root / "leaked.pem").write_text(HEADER + "\n", encoding="utf-8")
        self.assertEqual(check_private_keys.problems(root), [])

    def test_the_secret_scans_exemptions_hold(self):
        files = {
            "docs/superpowers/plans/p.md": HEADER + "\n",
            "hack/fixtures/key.pem": HEADER + "\n",
            "hack/tests/test_example.py": f'HEADER = "{HEADER}"\n',
        }
        self.assertEqual(check_private_keys.problems(self.tree(files)), [])

    def test_exit_is_one_when_a_key_is_found(self):
        root = self.tree({"leaked.pem": HEADER + "\n"})
        self.assertEqual(check_private_keys.main(["--root", str(root)]), 1)

    def test_exit_is_zero_when_clean(self):
        root = self.tree({"README": "# clean\n"})
        self.assertEqual(check_private_keys.main(["--root", str(root)]), 0)

    def test_exit_is_two_when_the_root_is_not_a_git_checkout(self):
        root = pathlib.Path(tempfile.mkdtemp())
        self.roots.append(root)
        self.assertEqual(check_private_keys.main(["--root", str(root)]), 2)


if __name__ == "__main__":
    unittest.main()
