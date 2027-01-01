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
    return git_tree_bytes({name: text.encode("utf-8") for name, text in files.items()})


def git_tree_bytes(files: dict[str, bytes]) -> pathlib.Path:
    """The same, for a fixture that is not text (a binary DER key)."""
    root = pathlib.Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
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

    def tree_bytes(self, files: dict[str, bytes]) -> pathlib.Path:
        root = git_tree_bytes(files)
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

    def test_a_pgp_key_block_is_reported(self):
        root = self.tree({"archive.asc": "-----BEGIN PGP PRIVATE KEY BLOCK-----\n\nlQOYBG\n"})
        self.assertEqual(
            check_private_keys.problems(root),
            ["archive.asc:1: private key block"],
        )

    def test_a_putty_ppk_is_reported(self):
        root = self.tree({"id_rsa.ppk": "PuTTY-User-Key-File-3: ssh-rsa\nEncryption: none\n"})
        self.assertEqual(
            check_private_keys.problems(root),
            ["id_rsa.ppk:1: private key block"],
        )

    def test_an_rfc4716_ssh2_key_is_reported(self):
        root = self.tree({"id_ecdsa": "---- BEGIN SSH2 ENCRYPTED PRIVATE KEY ----\nComment: x\n"})
        self.assertEqual(
            check_private_keys.problems(root),
            ["id_ecdsa:1: private key block"],
        )

    def test_a_lowercase_header_is_reported(self):
        root = self.tree({"tls.pem": "-----begin rsa private key-----\n"})
        self.assertEqual(len(check_private_keys.problems(root)), 1)

    def test_a_binary_der_key_is_reported(self):
        # PKCS#8 PrivateKeyInfo: SEQUENCE, then INTEGER 0, then the algorithm.
        der = b"\x30\x0a\x02\x01\x00\x30\x05\x06\x03\x2a\x03\x04"
        root = self.tree_bytes({"id_rsa.der": der})
        self.assertEqual(
            check_private_keys.problems(root),
            ["id_rsa.der: binary DER private key"],
        )

    def test_a_sec1_der_key_is_reported(self):
        # SEC1 ECPrivateKey writes version 1.
        der = b"\x30\x0c\x02\x01\x01\x04\x07\x00\x11\x22\x33\x44\x55\x66"
        root = self.tree_bytes({"id_ec.der": der})
        self.assertEqual(
            check_private_keys.problems(root),
            ["id_ec.der: binary DER private key"],
        )

    def test_a_der_certificate_is_not_reported(self):
        # A certificate's outer SEQUENCE opens with the tbsCertificate SEQUENCE.
        root = self.tree_bytes({"tls.der": b"\x30\x03\x30\x01\x00"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_a_pkcs7_bundle_is_not_reported(self):
        # A .p7b SignedData is SEQUENCE { INTEGER version, SET algorithms } — a
        # SET, not a key body, follows the version.
        root = self.tree_bytes({"ca-bundle.p7b": b"\x30\x07\x02\x01\x01\x31\x02\x05\x00"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_an_encrypted_pkcs8_prefix_is_not_reported(self):
        # EncryptedPrivateKeyInfo opens SEQUENCE { AlgorithmIdentifier SEQUENCE }.
        root = self.tree_bytes({"key.p8": b"\x30\x05\x30\x03\x02\x01\x00"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_a_certificate_block_is_not_reported(self):
        root = self.tree({"cluster/helm/app/files/tls.crt": "-----BEGIN CERTIFICATE-----\n"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_a_public_key_block_is_not_reported(self):
        root = self.tree({"notes.txt": "-----BEGIN PUBLIC KEY-----\nssh-ed25519 AAAA example\n"})
        self.assertEqual(check_private_keys.problems(root), [])

    def test_a_pgp_public_key_block_is_not_reported(self):
        root = self.tree({"key.asc": "-----BEGIN PGP PUBLIC KEY BLOCK-----\n"})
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

    def test_exit_is_one_on_a_tracked_ppk(self):
        root = self.tree({"id_rsa.ppk": "PuTTY-User-Key-File-2: ssh-rsa\n"})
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
