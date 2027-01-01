"""Check the NAS address copies against the one authority, `ansible/inventory/hosts.yml`.

Charts cannot read the inventory at render time and a Helm chart cannot reach
outside its directory, so a handful of files repeat the NAS address as a literal.
The inventory stays the authority: every copy must equal `nas`'s
`ansible_host`, and the edge firewall's cluster address list must equal the
`cluster` group in inventory order.

    hack/check_host_addresses.py                 # check the repository
    hack/check_host_addresses.py <root>          # check another tree
"""

from __future__ import annotations

import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
INVENTORY = "ansible/inventory/hosts.yml"


def _load(root: pathlib.Path, relative: str):
    return yaml.safe_load((root / relative).read_text(encoding="utf-8"))


def inventory_hosts(root: pathlib.Path) -> dict[str, str]:
    """Host name -> its `ansible_host`, from every inventory group."""
    children = _load(root, INVENTORY)["all"]["children"]
    hosts: dict[str, str] = {}
    for group in children.values():
        for name, spec in (group.get("hosts") or {}).items():
            hosts[name] = str(spec["ansible_host"])
    return hosts


def cluster_addresses(root: pathlib.Path) -> list[str]:
    """The `cluster` group's addresses, in inventory order."""
    children = _load(root, INVENTORY)["all"]["children"]
    return [str(spec["ansible_host"]) for spec in children["cluster"]["hosts"].values()]


def nas_address(root: pathlib.Path) -> str:
    return inventory_hosts(root)["nas"]


def _mismatch(relative: str, where: str, actual, expected) -> str | None:
    if actual == expected:
        return None
    return f"{relative}: {where} is {actual!r}, authority says {expected!r}"


def _egress_cidr(values, entry_name: str, port: int):
    entry = next(
        (item for item in values.get("egress", {}).get("allow", [])
         if item.get("name") == entry_name),
        None,
    )
    if entry is None:
        return None
    cidrs = [
        peer.get("cidr")
        for peer in entry.get("to", [])
        if port in (peer.get("ports") or []) and peer.get("cidr")
    ]
    return cidrs[0] if len(cidrs) == 1 else None


def problems(root: pathlib.Path) -> list[str]:
    """Every NAS-address copy that disagrees with the inventory authority."""
    root = pathlib.Path(root)
    nas = nas_address(root)
    found: list[str | None] = []

    relative = "cluster/helm/backup/values.yaml"
    values = _load(root, relative)
    found.append(_mismatch(relative, "nfs.server", values.get("nfs", {}).get("server"), nas))

    relative = "cluster/helm/filebrowser/values.yaml"
    values = _load(root, relative)
    found.append(_mismatch(relative, "nfsServer", values.get("nfsServer"), nas))

    relative = "cluster/helm/nfs/provisioner/values.yaml"
    values = _load(root, relative)
    server = (
        values.get("nfs-subdir-external-provisioner", {})
        .get("nfs", {})
        .get("server")
    )
    found.append(_mismatch(relative, "nfs.server", server, nas))

    relative = "cluster/helm/platform/network-policy/values/filebrowser.yaml"
    values = _load(root, relative)
    found.append(
        _mismatch(
            relative,
            "egress filebrowser NFS cidr",
            _egress_cidr(values, "filebrowser", 2049),
            f"{nas}/32",
        )
    )

    relative = "cluster/helm/platform/network-policy/values/media-stack.yaml"
    values = _load(root, relative)
    found.append(
        _mismatch(
            relative,
            "egress media-nfs cidr",
            _egress_cidr(values, "media-nfs", 2049),
            f"{nas}/32",
        )
    )

    relative = "cluster/helm/security/crowdsec/values.yaml"
    values = _load(root, relative)
    whitelist_text = (
        values.get("crowdsec", {})
        .get("config", {})
        .get("postoverflows", {})
        .get("s01-whitelist", {})
        .get("whitelist-lan.yaml", "")
    )
    whitelist = yaml.safe_load(whitelist_text) or {}
    ips = [str(item) for item in (whitelist.get("whitelist", {}).get("ip") or [])]
    expected_cluster = cluster_addresses(root)
    if set(ips) != set(expected_cluster):
        found.append(
            f"{relative}: whitelist ip is {sorted(ips)!r}, authority says "
            f"{sorted(expected_cluster)!r}"
        )

    relative = "ansible/pi/hosts-pi.sh"
    script = (root / relative).read_text(encoding="utf-8")
    match = re.search(r'^CLUSTER_ADDRESSES="([^"]*)"', script, re.MULTILINE)
    declared = match.group(1).split() if match else None
    found.append(_mismatch(relative, "CLUSTER_ADDRESSES", declared, expected_cluster))

    return [problem for problem in found if problem]


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[1]) if len(argv) > 1 else ROOT
    found = problems(root)
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
