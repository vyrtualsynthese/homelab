import pathlib
import shutil
import sys
import tempfile
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
ROOT = HACK.parent
sys.path.insert(0, str(HACK))

import check_host_addresses  # noqa: E402

# Every production file that repeats the NAS address; the inventory is the
# authority and is copied too.
COPIED = [
    "ansible/inventory/hosts.yml",
    "ansible/pi/hosts-pi.sh",
    "cluster/helm/backup/values.yaml",
    "cluster/helm/filebrowser/values.yaml",
    "cluster/helm/nfs/provisioner/values.yaml",
    "cluster/helm/platform/network-policy/values/filebrowser.yaml",
    "cluster/helm/platform/network-policy/values/media-stack.yaml",
    "cluster/helm/security/crowdsec/values.yaml",
]


class AuthorityTests(unittest.TestCase):
    def fixture(self):
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        for relative in COPIED:
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / relative, target)
        return root

    def test_the_repo_matches_the_inventory_authority(self):
        self.assertEqual(check_host_addresses.problems(ROOT), [])

    def test_a_moved_nas_address_is_reported_at_every_copy(self):
        root = self.fixture()
        inventory = root / "ansible/inventory/hosts.yml"
        inventory.write_text(inventory.read_text().replace("192.168.1.41", "192.168.1.99"))
        found = check_host_addresses.problems(root)
        for relative in COPIED[1:]:
            self.assertTrue(
                any(relative in problem for problem in found),
                f"{relative} is not named in {found}",
            )

    def test_a_wrong_backup_server_is_reported(self):
        root = self.fixture()
        path = root / "cluster/helm/backup/values.yaml"
        text = path.read_text().replace("server: 192.168.1.41", "server: 192.168.1.99")
        path.write_text(text)
        found = check_host_addresses.problems(root)
        self.assertEqual(len(found), 1, found)
        self.assertIn("cluster/helm/backup/values.yaml", found[0])

    def test_a_wrong_edge_firewall_node_list_is_reported(self):
        root = self.fixture()
        path = root / "ansible/pi/hosts-pi.sh"
        text = path.read_text().replace(
            'CLUSTER_ADDRESSES="192.168.1.41 192.168.1.27 192.168.1.46 192.168.1.48"',
            'CLUSTER_ADDRESSES="192.168.1.99 192.168.1.27 192.168.1.46 192.168.1.48"',
        )
        path.write_text(text)
        found = check_host_addresses.problems(root)
        self.assertEqual(len(found), 1, found)
        self.assertIn("ansible/pi/hosts-pi.sh", found[0])


if __name__ == "__main__":
    unittest.main()
