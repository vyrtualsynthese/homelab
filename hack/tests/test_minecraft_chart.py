"""The Minecraft chart's rendered contract.

The chart is held at `replicaCount: 0` until the beta gate passes, but the
config delivery layer and every plugin URL are real: a wrong pin or a key that
never reaches the Deployment only shows up on a first boot that costs a world.
These tests render the chart with `helm template`, so a broken template fails
here rather than at ArgoCD sync time.
"""

import functools
import gzip
import hashlib
import http.server
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import tomllib
import unittest
import xml.etree.ElementTree as ET
import zipfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "cluster/helm/minecraft/minecraft-server"
RELEASE = "minecraft-server"
CONFIGMAP_NAME = f"{RELEASE}-config"

# Plugin name -> (exact release version, exact pinned URL). A Modrinth CDN URL
# whose file name carries no version still pins an immutable version id in its
# path: SpawnProtection 1.5 is `versions/20GgUcNT/SpawnProtection.jar`.
PINNED_PLUGINS = {
    "Multiverse-Core": (
        "5.8.3",
        "https://github.com/Multiverse/Multiverse-Core/releases/download/5.8.3/multiverse-core-5.8.3.jar",
    ),
    "Multiverse-Portals": (
        "5.3.0",
        "https://github.com/Multiverse/Multiverse-Portals/releases/download/5.3.0/multiverse-portals-5.3.0.jar",
    ),
    "Multiverse-NetherPortals": (
        "5.1.0",
        "https://github.com/Multiverse/Multiverse-NetherPortals/releases/download/5.1.0/multiverse-netherportals-5.1.0.jar",
    ),
    "Multiverse-Inventories": (
        "5.3.7",
        "https://github.com/Multiverse/Multiverse-Inventories/releases/download/5.3.7/multiverse-inventories-5.3.7.jar",
    ),
    "LuckPerms": (
        "5.5.96",
        "https://download.luckperms.net/1683/bukkit/loader/LuckPerms-Bukkit-5.5.96.jar",
    ),
    "Towny": (
        "0.103.3.1",
        "https://github.com/TownyAdvanced/Towny/releases/download/0.103.3.1/towny-0.103.3.1.jar",
    ),
    "NBTAPI": (
        "2.16.2",
        "https://cdn.modrinth.com/data/nfGCP9fk/versions/YbFHnngu/item-nbt-api-plugin-2.16.2.jar",
    ),
    "Prism": (
        "4.5",
        "https://github.com/prism/prism/releases/download/v4.5/prism-paper-v4.5.jar",
    ),
    "SpawnProtection": (
        "1.5",
        "https://cdn.modrinth.com/data/dl7Te7dw/versions/20GgUcNT/SpawnProtection.jar",
    ),
    "MailboxGUI": (
        "6.1.0",
        "https://cdn.modrinth.com/data/34j7WS4b/versions/S1jlWfPu/MailboxGUI-6.1.0.jar",
    ),
    "GravesX": (
        "2026.4.9.3",
        "https://cdn.modrinth.com/data/vCFaodCy/versions/4n77mgrV/GravesX-2026.4.9.3.jar",
    ),
    "NoCure": (
        "1.2.1",
        "https://cdn.modrinth.com/data/t8uQzGuv/versions/XXQYfh32/NoCure-1.2.1.jar",
    ),
    "WorldEdit": (
        "7.4.6",
        "https://cdn.modrinth.com/data/1u6JkXh5/versions/YFnqiUlL/worldedit-bukkit-7.4.6.jar",
    ),
    "WorldGuard": (
        "7.0.19",
        "https://cdn.modrinth.com/data/DKY9btbd/versions/TtfwTyi6/worldguard-bukkit-7.0.19.jar",
    ),
    "HiddenOre": (
        "1.6.3",
        "https://hangarcdn.papermc.io/plugins/VolmitSoftware/hiddenore/versions/1.6.3-26.1.2-26.3/PAPER/HiddenOre%20v1.6.3%20%5BCraftBukkit%5D%2026.1.2-26.3.jar",
    ),
    "DonutTeams": (
        "2.0.2",
        "https://cdn.modrinth.com/data/W75KfqfW/versions/noH5GMA9/DonutTeams-2.0.2.jar",
    ),
    "Strings": (
        "1.8.0",
        "https://cdn.modrinth.com/data/I0GlpBxu/versions/LnUuAFYe/strings-bukkit-1.8.0.jar",
    ),
    "StringsModeration": (
        "1.8.0",
        "https://cdn.modrinth.com/data/LYIgkhBF/versions/A2HzSnDp/strings-moderation-1.8.0.jar",
    ),
    "TownyChat": (
        "0.122",
        "https://github.com/TownyAdvanced/TownyChat/releases/download/0.122/TownyChat-0.122.jar",
    ),
    "LibertyBans": (
        "1.1.4",
        "https://cdn.modrinth.com/data/PgXAUxLZ/versions/7WLjonzv/LibertyBans_Release-1.1.4.jar",
    ),
    "GrimAC": (
        "2.3.75-a5e8a5d",
        "https://cdn.modrinth.com/data/LJNGWSvH/versions/8UNOqvp2/grimac-bukkit-2.3.75-a5e8a5d.jar",
    ),
    "TickScope": (
        "2.1.1",
        "https://github.com/gzimbric/TickScope/releases/download/v2.1.1/TickScope-2.1.1.jar",
    ),
    "Chunky": (
        "1.5.120",
        "https://cdn.modrinth.com/data/fALzjamp/versions/IGu4woND/Chunky-Paper-1.5.120.jar",
    ),
}

# SHA-256 of each pinned jar recorded in the chart README's plugin table, so a
# first boot can be checked offline against what the author verified.
PLUGIN_SHA256 = {
    "Multiverse-Core": "7d573bcf796960f9d389a5e686a427e59205d199d817c95a80590f144751efa2",
    "Multiverse-Portals": "345f0f296bb54e1fd98494260f93fb1ab97ba92f8ad7f6bfba129ea90021ea8d",
    "Multiverse-NetherPortals": "a4b3750970b5b710aa942baaff07a8fcef56802cf286b9dcda7e69dd904492cc",
    "Multiverse-Inventories": "6e0c19a4bca45f8da1a231a3df0b8a9154708ea55d6fc0d8f4a2e3053b4d5a9f",
    "LuckPerms": "7434ccd9e69dd8443f6c8ff1411f54c869058ec6d049cfcec856589c57f6e0cc",
    "Towny": "cf0832394162ff62e1f4d7b1d42950753866cb65e3848d8e1ec98dfc1eedab0c",
    "NBTAPI": "5808e514107bc6c0b62a71f1bfa0a605e5467c7983c70bae2f41ff31b17e4ef4",
    "Prism": "d0d205ba092e7af10fbf3957dd7df71c28e496d2fe75082da7e4197045f2aa43",
    "SpawnProtection": "bd554d86169c336ee87ec27684b3a9e18ac9ebd66747230402b2acc6ae46106d",
    "MailboxGUI": "8f138f2047e5e14b93dc259db4d018ac44a0cf04b53353eb2e89d984b2833007",
    "GravesX": "c88c52ea8ce83e57c26db6d65244b6f16e26e76b0f86c533440c638dab5e6c2c",
    "NoCure": "584054efe0a286d32134da8a3dc87a7838d87dc219f6afa23ebb125b8a1802b5",
    "WorldEdit": "e0ce67d870ad1fef8a40dd9d7926360caf3bb44722438545d6b20b55f82a0c91",
    "WorldGuard": "396df065f1cf38bab9878a0f53a776d5a085ebbf3c41813938b73f95d4eaca03",
    "HiddenOre": "9dfa2002ee395953b529a12acc3713f188c1867f965a6d6d5efebc9e227e1ed6",
    "DonutTeams": "14b455f82cd0e73852de3a33fafb00d6a9dc4e6ad751ecf7d73e0ead86da13be",
    "Strings": "253f2895032b3ffdc567944527edb60f8add0e65214662c39b06fe5d727a7c79",
    "StringsModeration": "3f730b012dff7706ef06a596697deba7a231e15a8ab326ca5fa64f180615c499",
    "TownyChat": "725669475433d685febb12a5b5c7aa753c79d4f356f6e6d70105d26226836b8e",
    "LibertyBans": "57303df011ff49747856af4ed818546f19b5dd84b8c627a6666431d0df962634",
    "GrimAC": "2b9353dc305b323c72be82288e35f3aed783578f17c560cab42a3a58efa4398e",
    "TickScope": "df388478d1d2e014416735bedc26c11178da94bfb5972883b21bdfb05ee5ce5f",
    "Chunky": "9a389d6f33b6eb26c69dee6054e45877acca5a49aa26850c67ebdf43113d1b4a",
}

# Managed paths under the chart's config/ tree that this task must deliver. A
# ConfigMap data key cannot contain `/` (Kubernetes restricts keys to
# alphanumerics, `-`, `_` and `.`), so the template writes each path with `/`
# replaced by `-` and the volume's `items` list restores the directory tree.
MANAGED_PATHS = (
    "log4j2.xml",
    "config/paper-global.yml",
    "config/paper-world-defaults.yml",
    "plugins/Multiverse-Core/config.yml",
    "commands.yml",
    "plugins/LibertyBans/config.yml",
    "plugins/prism/prism.conf",
    "plugins/prism/storage.conf",
    "plugins/Towny/settings/config.yml",
    "plugins/Towny/settings/townyperms.yml",
    "plugins/SpawnProtection/config.yml",
    "plugins/MailboxGUI/config.yml",
    "plugins/Multiverse-Inventories/groups.yml",
    "plugins/Multiverse-NetherPortals/links.yml",
    "plugins/Multiverse-Portals/portals.yml",
    "plugins/WorldGuard/worlds/community/regions.yml",
    "plugins/WorldGuard/worlds/friends/regions.yml",
    "plugins/WorldGuard/worlds/vip/regions.yml",
    "plugins/WorldGuard/worlds/farm_s1/regions.yml",
    "plugins/GravesX/config/grave.yml",
    "plugins/GravesX/config/config.yml",
    "plugins/GravesX/config/language/fr-FR.yml",
    "plugins/NoCure/config.yml",
    "plugins/HiddenOre/hiddenore.toml",
    "plugins/TickScope/config.yml",
    "datapacks/lobby-strip/pack.mcmeta",
    "datapacks/lobby-strip/README.md",
    "datapacks/lobby-strip/data/minecraft/worldgen/configured_feature/monster_room.json",
    "datapacks/lobby-strip/data/minecraft/worldgen/placed_feature/monster_room.json",
    "datapacks/lobby-strip/data/minecraft/worldgen/placed_feature/monster_room_deep.json",
)


def render():
    out = subprocess.run(
        ["helm", "template", RELEASE, str(CHART), "--namespace", "minecraft"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def deployment():
    return next(d for d in render() if d["kind"] == "Deployment")


def pod_spec():
    return deployment()["spec"]["template"]["spec"]


def server_env_items():
    server = next(c for c in pod_spec()["containers"] if c["name"] == "minecraft-server")
    return {item["name"]: item for item in server.get("env", [])}


def env_map():
    return {name: item.get("value") for name, item in server_env_items().items()}


def configmap():
    return next(
        d
        for d in render()
        if d["kind"] == "ConfigMap" and d["metadata"]["name"] == CONFIGMAP_NAME
    )


def plugin_manifest():
    return next(
        d
        for d in render()
        if d["kind"] == "ConfigMap"
        and d["metadata"]["name"] == f"{RELEASE}-plugins"
    )


def plugin_entries():
    entries = []
    for line in plugin_manifest()["data"]["manifest"].splitlines():
        if not line.strip():
            continue
        sha, url = line.split()
        entries.append((url, sha))
    return entries


def plugin_urls():
    return [url for url, _ in plugin_entries()]


def key_for(path):
    return path.replace("/", "-")


class MinecraftChartTests(unittest.TestCase):
    def test_replicas_are_one_for_the_temporary_beta_boot(self):
        self.assertEqual(deployment()["spec"]["replicas"], 1)

    def test_plugins_are_pinned_and_named(self):
        urls = plugin_urls()
        self.assertGreater(len(urls), 0)
        self.assertEqual(len(urls), len(set(urls)), "duplicate plugin URL")

        for url in urls:
            self.assertNotIn("latest", url.lower(), url)
            self.assertTrue(url.startswith("https://"), url)
            self.assertTrue(url.endswith(".jar"), url)

        basenames = {url.rsplit("/", 1)[-1]: url for url in urls}
        self.assertEqual(
            len(basenames), len(urls), "two plugin URLs share a jar file name"
        )
        self.assertEqual(set(urls), {url for _, url in PINNED_PLUGINS.values()})
        for expected_name, (version, expected_url) in PINNED_PLUGINS.items():
            self.assertIn(expected_url, urls, f"{expected_name} {version} is not pinned")
            basename = expected_url.rsplit("/", 1)[-1]
            self.assertEqual(basenames.get(basename), expected_url)
            # Every URL names its release explicitly: either the version is in
            # the file name or, for the Modrinth CDN file without one, the
            # immutable version id in the path is the pinned release.
            self.assertTrue(
                version in expected_url or "/versions/" in expected_url,
                f"{expected_name} URL does not name release {version}: {expected_url}",
            )

    def test_readme_plugin_table_records_version_source_and_checksum(self):
        readme = CHART_README.read_text(encoding="utf-8")
        rows = {line.split("|")[1].strip(): line for line in readme.splitlines()
                if line.startswith("| ") and line.count("|") >= 4}
        for name, (version, url) in PINNED_PLUGINS.items():
            display = name.replace("DonutTeams", "Donut Teams").replace("NBTAPI", "NBT API")
            row = rows.get(name) or rows.get(display)
            self.assertIsNotNone(row, f"README plugin table has no row for {name}")
            self.assertIn(version, row, f"README row for {name} omits {version}")
            self.assertIn(f"]({url})", row, f"README row for {name} does not link its pinned URL")
            self.assertIn(PLUGIN_SHA256[name], row, f"README row for {name} omits its SHA-256")

    def test_plugin_manifest_records_checksum_for_every_pinned_jar(self):
        entries = plugin_entries()
        self.assertEqual(len(entries), len(PINNED_PLUGINS))
        by_url = dict(entries)
        self.assertEqual(set(by_url), {url for _, url in PINNED_PLUGINS.values()})
        values_plugins = yaml.safe_load(
            (CHART / "values.yaml").read_text(encoding="utf-8")
        )["plugins"]
        self.assertEqual([p["name"] for p in values_plugins], list(PINNED_PLUGINS))
        for entry in values_plugins:
            self.assertEqual(by_url[entry["url"]], entry["sha256"])
        for name, (_version, url) in PINNED_PLUGINS.items():
            sha = by_url[url]
            self.assertRegex(
                sha, r"^[0-9a-f]{64}$", f"plugin manifest hash for {name} is malformed"
            )
            self.assertEqual(
                sha, PLUGIN_SHA256[name], f"plugin manifest hash for {name} drifted"
            )

    def test_plugin_bootstrap_init_container_owns_downloads(self):
        pod = pod_spec()
        # The game container must not receive the raw URL list: the itzg image
        # would download the jars itself and bypass the checksum gate.
        self.assertNotIn("PLUGINS", env_map())

        init = next(
            c for c in pod["initContainers"] if c["name"] == "plugin-bootstrap"
        )
        volumes = {v["name"]: v for v in pod["volumes"]}
        manifest_volume = next(
            name
            for name, v in volumes.items()
            if v.get("configMap", {}).get("name") == f"{RELEASE}-plugins"
        )
        mounts = {m["mountPath"]: m for m in init["volumeMounts"]}
        self.assertIn("/plugin-manifest", mounts)
        self.assertEqual(mounts["/plugin-manifest"]["name"], manifest_volume)
        self.assertTrue(mounts["/plugin-manifest"].get("readOnly"))
        self.assertIn("/data", mounts)
        self.assertFalse(mounts["/data"].get("readOnly", False))

        script = "\n".join([*init.get("command", []), *init.get("args", [])])
        for needle in ("sha256sum", "wget", "refusing to start", "1000:1000"):
            self.assertIn(needle, script)

        security = init["securityContext"]
        self.assertFalse(security["allowPrivilegeEscalation"])
        self.assertTrue(security.get("readOnlyRootFilesystem"))
        self.assertEqual(security["capabilities"]["drop"], ["ALL"])
        self.assertTrue(
            set(security["capabilities"].get("add", []))
            <= {"CHOWN", "FOWNER", "DAC_OVERRIDE"}
        )
        self.assertEqual(
            security.get("seccompProfile"),
            {"type": "RuntimeDefault"},
        )
        image = init["image"]
        self.assertIn("busybox:", image)
        self.assertNotIn("latest", image)
        self.assertEqual(image.rsplit(":", 1)[-1], "1.38.0")

    def test_checksum_plugins_rolls_when_a_plugin_hash_changes(self):
        annotations = deployment()["spec"]["template"]["metadata"]["annotations"]
        self.assertRegex(annotations["checksum/plugins"], r"^[0-9a-f]{64}$")
        out = subprocess.run(
            [
                "helm",
                "template",
                RELEASE,
                str(CHART),
                "--namespace",
                "minecraft",
                "--set",
                "plugins[0].sha256=" + "0" * 64,
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        changed = next(
            doc for doc in yaml.safe_load_all(out) if doc and doc["kind"] == "Deployment"
        )
        changed_checksum = changed["spec"]["template"]["metadata"]["annotations"][
            "checksum/plugins"
        ]
        self.assertRegex(changed_checksum, r"^[0-9a-f]{64}$")
        self.assertNotEqual(changed_checksum, annotations["checksum/plugins"])

    def test_plugin_bootstrap_verifies_and_fails_closed(self):
        script = (CHART / "files/plugin-bootstrap.sh").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cdn = root / "cdn"
            cdn.mkdir()
            good_bytes = b"good-plugin-jar"
            bad_bytes = b"tampered-plugin-jar"
            (cdn / "good.jar").write_bytes(good_bytes)
            (cdn / "bad.jar").write_bytes(bad_bytes)
            good_sha = hashlib.sha256(good_bytes).hexdigest()

            class QuietHandler(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

            handler = functools.partial(QuietHandler, directory=str(cdn))
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                base = f"http://127.0.0.1:{port}"
                manifest = root / "manifest"
                dst = root / "data"
                rewritten = (
                    script.replace(
                        "manifest=/plugin-manifest/manifest", f"manifest={manifest}"
                    )
                    .replace("dst_root=/data", f"dst_root={dst}")
                    .replace("chown 1000:1000", ":")
                )
                script_path = root / "plugin-bootstrap.sh"
                script_path.write_text(rewritten, encoding="utf-8")
                env = {
                    k: v for k, v in os.environ.items() if "proxy" not in k.lower()
                }

                # A mismatching hash refuses the plugin and stops the init.
                manifest.write_text(
                    f"{'0' * 64} {base}/bad.jar\n", encoding="utf-8"
                )
                failed = subprocess.run(
                    ["sh", str(script_path)],
                    capture_output=True,
                    text=True,
                    env=env,
                )
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("mismatch", failed.stderr.lower())
                self.assertIn("refusing to start", failed.stderr.lower())
                self.assertFalse((dst / "plugins/bad.jar").exists())

                # The matching jar is downloaded, verified and installed; a
                # stale managed jar is removed and a second run reuses the
                # local file without the network.
                manifest.write_text(
                    f"{good_sha} {base}/good.jar\n", encoding="utf-8"
                )
                subprocess.run(
                    ["sh", str(script_path)], check=True, capture_output=True, env=env
                )
                installed = dst / "plugins/good.jar"
                self.assertEqual(installed.read_bytes(), good_bytes)
                stale = dst / "plugins/stale.jar"
                stale.write_bytes(b"old")
                subprocess.run(
                    ["sh", str(script_path)], check=True, capture_output=True, env=env
                )
                self.assertEqual(installed.read_bytes(), good_bytes)
                self.assertFalse(stale.exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

            # With the server gone, a matching local jar still verifies offline.
            subprocess.run(
                ["sh", str(script_path)], check=True, capture_output=True, env=env
            )
            self.assertEqual((dst / "plugins/good.jar").read_bytes(), good_bytes)

            # A tampered local jar with the server gone fails closed.
            (dst / "plugins/good.jar").write_bytes(b"tampered")
            failed = subprocess.run(
                ["sh", str(script_path)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("refusing to start", failed.stderr.lower())

    def test_configmap_contains_managed_files(self):
        data = configmap().get("data", {})
        self.assertGreater(len(data), 0)
        for path in MANAGED_PATHS:
            key = key_for(path)
            self.assertIn(key, data, f"ConfigMap has no key for {path}")
            self.assertRegex(key, r"^[-._a-zA-Z0-9]+$", "invalid Kubernetes ConfigMap key")
            self.assertIsInstance(data[key], str)
            self.assertGreater(len(data[key]), 0, path)

        # The volume rebuilds the tree from `items`: every managed file under
        # config/ needs a key and a path, or the copy container never sees it.
        config_files = sorted(
            str(p.relative_to(CHART / "config")).replace("\\", "/")
            for p in (CHART / "config").rglob("*")
            if p.is_file()
        )
        self.assertGreater(len(config_files), 0)
        for path in MANAGED_PATHS:
            self.assertIn(path, config_files)
        volumes = {v["name"]: v for v in pod_spec()["volumes"]}
        config_volume = next(
            v
            for v in volumes.values()
            if v.get("configMap", {}).get("name") == CONFIGMAP_NAME
        )
        mounted = {
            item["key"]: item["path"] for item in config_volume["configMap"]["items"]
        }
        self.assertEqual(sorted(mounted.values()), config_files)
        for path in config_files:
            self.assertEqual(mounted.get(key_for(path)), path)

    def test_configmap_flat_keys_are_unique(self):
        config_files = sorted(
            str(p.relative_to(CHART / "config")).replace("\\", "/")
            for p in (CHART / "config").rglob("*")
            if p.is_file()
        )
        keys = [key_for(path) for path in config_files]
        self.assertEqual(
            len(keys),
            len(set(keys)),
            "flattening config paths with '-' produced a duplicate ConfigMap key",
        )
        data = configmap().get("data", {})
        self.assertEqual(set(data), set(keys))
        for key in data:
            self.assertRegex(key, r"^[-._a-zA-Z0-9]+$")

    def test_configmap_size_is_well_under_limit(self):
        data = configmap().get("data", {})
        total = sum(
            len(key.encode("utf-8")) + len(value.encode("utf-8"))
            for key, value in data.items()
        )
        self.assertGreater(len(data), 0)
        self.assertLess(
            total,
            700_000,
            f"rendered ConfigMap key+value data is {total} bytes; split before 700 KB",
        )
        self.assertLess(total, 1024 * 1024, "Kubernetes ConfigMap 1 MiB limit")

    def test_init_container_copies_config_and_chowns_only_copied_paths(self):
        pod = pod_spec()
        init = next(c for c in pod["initContainers"] if c["name"] == "config-copy")
        volumes = {v["name"]: v for v in pod["volumes"]}
        config_volume_name = next(
            name
            for name, v in volumes.items()
            if v.get("configMap", {}).get("name") == CONFIGMAP_NAME
        )
        mounts = {m["mountPath"]: m for m in init["volumeMounts"]}
        self.assertIn("/config-template", mounts)
        self.assertEqual(mounts["/config-template"]["name"], config_volume_name)
        self.assertTrue(mounts["/config-template"].get("readOnly"))
        self.assertIn("/data", mounts)
        self.assertFalse(mounts["/data"].get("readOnly", False))

        script = "\n".join([*init.get("command", []), *init.get("args", [])])
        self.assertIn("/config-template", script)
        self.assertIn("/data", script)
        self.assertRegex(script, r"\bcp\b")
        self.assertNotIn("cp -r", script)
        self.assertIn("chown 1000:1000", script)
        self.assertNotIn("chown -R", script)
        self.assertIn('chmod 0777 "$dst_root"', script)
        self.assertIn('mkdir -p "$dst_root"', script)
        chown_lines = [
            line for line in script.splitlines() if re.search(r"\bchown\b", line)
        ]
        self.assertGreater(len(chown_lines), 0)
        chown_lines = [line for line in chown_lines if not line.lstrip().startswith("#")]
        for line in chown_lines:
            self.assertIn("1000:1000", line)
            self.assertNotIn("-R", line)
            self.assertNotIn("/data", line, "chown must name only a copied target, not /data")

        security = init["securityContext"]
        self.assertFalse(security["allowPrivilegeEscalation"])
        capabilities = security["capabilities"]
        self.assertEqual(capabilities["drop"], ["ALL"])
        self.assertTrue(
            set(capabilities.get("add", [])) <= {"CHOWN", "FOWNER", "DAC_OVERRIDE"}
        )
        self.assertIn("CHOWN", capabilities.get("add", []))
        seccomp = security.get("seccompProfile") or pod.get("securityContext", {}).get(
            "seccompProfile"
        )
        self.assertEqual(seccomp, {"type": "RuntimeDefault"})
        image = init["image"]
        self.assertIn("busybox:", image)
        self.assertNotIn("latest", image)
        self.assertEqual(image.rsplit(":", 1)[-1], "1.38.0")

        # The server reads /data only through the world claim; the config
        # template must not be mounted at /data or shadow the claim.
        server = next(c for c in pod["containers"] if c["name"] == "minecraft-server")
        data_mounts = [
            m for m in server["volumeMounts"] if m["mountPath"].rstrip("/") == "/data"
        ]
        self.assertEqual(len(data_mounts), 1)
        self.assertNotEqual(data_mounts[0]["name"], config_volume_name)
        self.assertNotIn(
            config_volume_name, {m["name"] for m in server.get("volumeMounts", [])}
        )

    def test_server_runs_as_uid_1000_without_gosu(self):
        server = next(c for c in pod_spec()["containers"] if c["name"] == "minecraft-server")
        security = server["securityContext"]
        self.assertEqual(security["runAsUser"], 1000)
        self.assertEqual(security["runAsGroup"], 1000)
        self.assertFalse(security["allowPrivilegeEscalation"])
        self.assertEqual(security["capabilities"]["drop"], ["ALL"])
        self.assertEqual(security["capabilities"].get("add", []), [])
        env = {e["name"]: e.get("value") for e in server.get("env", [])}
        self.assertEqual(env.get("HOME"), "/data")

    def test_checksum_rolls_the_pod(self):
        annotations = deployment()["spec"]["template"]["metadata"]["annotations"]
        self.assertRegex(annotations["checksum/config"], r"^[0-9a-f]{64}$")

    def test_checksum_rolls_when_log4j2_changes(self):
        original = deployment()["spec"]["template"]["metadata"]["annotations"][
            "checksum/config"
        ]
        with tempfile.TemporaryDirectory() as tmp:
            copy = pathlib.Path(tmp) / "minecraft-server"
            shutil.copytree(CHART, copy)
            log4j2 = copy / "config/log4j2.xml"
            log4j2.write_text(
                log4j2.read_text(encoding="utf-8") + "\n<!-- test change -->\n",
                encoding="utf-8",
            )
            out = subprocess.run(
                ["helm", "template", RELEASE, str(copy), "--namespace", "minecraft"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            changed = next(
                doc for doc in yaml.safe_load_all(out) if doc and doc["kind"] == "Deployment"
            )
            changed_checksum = changed["spec"]["template"]["metadata"]["annotations"][
                "checksum/config"
            ]
        self.assertRegex(changed_checksum, r"^[0-9a-f]{64}$")
        self.assertNotEqual(changed_checksum, original)

    def test_log4j2_is_managed_and_image_regeneration_is_disabled(self):
        env = env_map()
        self.assertEqual(env["ENABLE_ROLLING_LOGS"], "true")
        self.assertEqual(env["REGENERATE_LOG4J2"], "false")
        log4j2 = (CHART / "config/log4j2.xml").read_text(encoding="utf-8")
        self.assertEqual(configmap()["data"]["log4j2.xml"], log4j2)
        volumes = {v["name"]: v for v in pod_spec()["volumes"]}
        config_volume = next(
            v
            for v in volumes.values()
            if v.get("configMap", {}).get("name") == CONFIGMAP_NAME
        )
        items = {item["key"]: item["path"] for item in config_volume["configMap"]["items"]}
        self.assertEqual(items.get("log4j2.xml"), "log4j2.xml")
        script = (CHART / "files/config-copy.sh").read_text(encoding="utf-8")
        self.assertNotIn("rm ", script)
        self.assertIn('cp "$src" "$dst"', script)

    def test_log4j2_console_warning_keeps_audit_lines_and_file_keeps_info(self):
        document = ET.parse(CHART / "config/log4j2.xml").getroot()
        appenders = {
            child.attrib["name"]: child
            for child in document.find("Appenders")
        }
        self.assertIn("File", appenders)
        self.assertEqual(appenders["File"].tag, "RollingRandomAccessFile")
        # The local rolling file keeps the full INFO log; only the console is filtered.
        self.assertIsNone(appenders["File"].find("Filters"))

        for name in ("SysOut", "TerminalConsole"):
            appender = appenders[name]
            filters = appender.find("Filters")
            self.assertIsNotNone(filters, f"{name} has no filters")
            threshold = filters.find("ThresholdFilter")
            self.assertIsNotNone(threshold, f"{name} has no threshold filter")
            self.assertEqual(threshold.attrib["level"], "WARN")
            self.assertEqual(threshold.attrib["onMatch"], "ACCEPT")
            self.assertEqual(threshold.attrib["onMismatch"], "NEUTRAL")
            regex = filters.find("RegexFilter")
            self.assertIsNotNone(regex, f"{name} has no audit allowlist")
            self.assertEqual(regex.attrib["onMatch"], "ACCEPT")
            self.assertEqual(regex.attrib["onMismatch"], "DENY")
            pattern = regex.attrib["regex"]
            re.compile(pattern)
            for token in (
                "joined the game",
                "left the game",
                "logged in with entity id",
                "issued server command:",
                "banned",
                "kicked",
                "muted",
                "warned",
                "banni",
                "expuls",
            ):
                self.assertIn(token, pattern, f"{name} allowlist drops {token!r}")
            self.assertIsNone(
                re.search(
                    pattern,
                    "[03:10:53] [Server thread/INFO]: Database: jdbc:hsqldb:file:"
                    "/data/plugins/LibertyBans/internal/hypersql/punishments-database;"
                    "sql.enforce_names=true",
                ),
                f"{name} allowlist lets startup chatter through",
            )
            for sample in (
                "vsynthese joined the game",
                "vsynthese left the game",
                "vsynthese issued server command: /help",
                "vsynthese a été banni",
                "Le joueur a été expulsé",
                "Le joueur a été muté",
                "Le joueur a été averti",
                "vsynthese a été puni",
                "Une sanction a été appliquée",
            ):
                self.assertIsNotNone(
                    re.search(pattern, sample), f"{name} allowlist drops {sample!r}"
                )

        root_logger = document.find("Loggers/Root")
        self.assertEqual(root_logger.attrib["level"], "info")
        markers = root_logger.findall("filters/MarkerFilter")
        self.assertEqual(
            [(m.attrib["marker"], m.attrib["onMatch"]) for m in markers],
            [("NETWORK_PACKETS", "DENY")],
        )
        refs = [child.attrib["ref"] for child in root_logger.findall("AppenderRef")]
        self.assertEqual(refs, ["SysOut", "File", "TerminalConsole"])

    def test_config_copy_preserves_world_and_databases_and_is_idempotent(self):
        script = (CHART / "files/config-copy.sh").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "config-template"
            dst = root / "data"
            (src / "plugins/foo").mkdir(parents=True)
            (src / "datapacks/test").mkdir(parents=True)
            (src / "log4j2.xml").write_text("<Configuration/>", encoding="utf-8")
            (src / "plugins/foo/config.yml").write_text("managed: true", encoding="utf-8")
            (src / "datapacks/test/pack.mcmeta").write_text("{}", encoding="utf-8")
            (dst / "world").mkdir(parents=True)
            (dst / "plugins/LibertyBans").mkdir(parents=True)
            (dst / "world/level.dat").write_text("world", encoding="utf-8")
            (dst / "plugins/LibertyBans/libertybans.db").write_text(
                "punishments", encoding="utf-8"
            )
            rewritten = script.replace(
                "src_root=/config-template", f"src_root={src}"
            ).replace("dst_root=/data", f"dst_root={dst}").replace(
                "chown 1000:1000", ":"
            )
            script_path = root / "config-copy.sh"
            script_path.write_text(rewritten, encoding="utf-8")
            for _ in range(2):
                subprocess.run(["sh", str(script_path)], check=True)
                self.assertEqual(
                    (dst / "log4j2.xml").read_text(encoding="utf-8"), "<Configuration/>"
                )
                self.assertEqual(
                    (dst / "plugins/foo/config.yml").read_text(encoding="utf-8"),
                    "managed: true",
                )
                self.assertEqual(
                    (dst / "world/datapacks/test/pack.mcmeta").read_text(encoding="utf-8"),
                    "{}",
                )
                self.assertEqual(
                    (dst / "world/level.dat").read_text(encoding="utf-8"), "world"
                )
                self.assertEqual(
                    (dst / "plugins/LibertyBans/libertybans.db").read_text(encoding="utf-8"),
                    "punishments",
                )

    def test_config_copy_follows_configmap_symlinks_and_skips_hidden_data_dir(self):
        script = (CHART / "files/config-copy.sh").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src = root / "config-template"
            dst = root / "data"
            # kubelet projects a ConfigMap into an atomic timestamped directory,
            # symlinks ..data to it, and makes each top-level item path a
            # symlink through ..data: whole directories link to ..data/<dir>,
            # root files link to ..data/<file>. A find that refuses symlinks
            # copies nothing, and one that keeps symlinked directories out of
            # the directory list tries to cp a directory.
            data_dir = src / "..2026_12_17_01_50_00.000000000"
            (data_dir / "config").mkdir(parents=True)
            (data_dir / "plugins/foo").mkdir(parents=True)
            (data_dir / "datapacks/test").mkdir(parents=True)
            (data_dir / "log4j2.xml").write_text("<Configuration/>", encoding="utf-8")
            (data_dir / "config/paper-global.yml").write_text(
                "managed: true", encoding="utf-8"
            )
            (data_dir / "plugins/foo/config.yml").write_text(
                "managed: true", encoding="utf-8"
            )
            (data_dir / "datapacks/test/pack.mcmeta").write_text(
                "{}", encoding="utf-8"
            )
            src.mkdir(parents=True, exist_ok=True)
            os.symlink(data_dir.name, src / "..data")
            for name in ("config", "plugins", "datapacks"):
                os.symlink(f"..data/{name}", src / name)
            os.symlink("..data/log4j2.xml", src / "log4j2.xml")
            dst.mkdir(parents=True)
            rewritten = script.replace(
                "src_root=/config-template", f"src_root={src}"
            ).replace("dst_root=/data", f"dst_root={dst}").replace(
                "chown 1000:1000", ":"
            )
            script_path = root / "config-copy.sh"
            script_path.write_text(rewritten, encoding="utf-8")
            subprocess.run(["sh", str(script_path)], check=True)
            self.assertEqual(
                (dst / "log4j2.xml").read_text(encoding="utf-8"), "<Configuration/>"
            )
            self.assertEqual(
                (dst / "config/paper-global.yml").read_text(encoding="utf-8"),
                "managed: true",
            )
            self.assertEqual(
                (dst / "plugins/foo/config.yml").read_text(encoding="utf-8"),
                "managed: true",
            )
            self.assertEqual(
                (dst / "world/datapacks/test/pack.mcmeta").read_text(encoding="utf-8"),
                "{}",
            )
            self.assertFalse((dst / "datapacks").exists())
            self.assertFalse((dst / "..data").exists())
            self.assertFalse((dst / "..2026_12_17_01_50_00.000000000").exists())

    def test_no_serviceaccount_token_or_new_secret(self):
        pod = pod_spec()
        self.assertIs(pod["automountServiceAccountToken"], False)
        rendered = render()
        secrets = [d for d in rendered if d["kind"] == "Secret"]
        self.assertEqual(secrets, [])
        service_accounts = [d for d in rendered if d["kind"] == "ServiceAccount"]
        for account in service_accounts:
            self.assertIs(account.get("automountServiceAccountToken"), False)

    def test_rcon_is_enabled_with_secret_ref_never_literal(self):
        items = server_env_items()
        self.assertEqual(items["ENABLE_RCON"].get("value"), "TRUE")
        self.assertEqual(items["RCON_PORT"].get("value"), "25575")
        self.assertEqual(items["BROADCAST_RCON_TO_OPS"].get("value"), "FALSE")
        password = items["RCON_PASSWORD"]
        self.assertNotIn("value", password, "RCON password must never render as a literal")
        self.assertEqual(
            password.get("valueFrom"),
            {
                "secretKeyRef": {
                    "name": "minecraft-rcon",
                    "key": "password",
                }
            },
        )
        self.assertIsNone(env_map().get("RCON_PASSWORD"))
        values = (CHART / "values.yaml").read_text(encoding="utf-8")
        self.assertRegex(values, r"(?m)^rcon:\s*$")
        self.assertNotRegex(
            values,
            r"(?m)^\s*RCON_PASSWORD:\s*\"?[^\s\"]+",
            "the chart values must not carry a literal RCON password",
        )

    def test_rcon_service_is_clusterip_only(self):
        rendered = render()
        services = {d["metadata"]["name"]: d for d in rendered if d["kind"] == "Service"}
        game = services[RELEASE]
        self.assertEqual(game["spec"]["type"], "ClusterIP")
        self.assertEqual(game["spec"]["ports"], [
            {"name": "mc", "port": 25565, "protocol": "TCP", "targetPort": "mc"}
        ])

        rcon_name = f"{RELEASE}-rcon"
        self.assertIn(rcon_name, services)
        rcon = services[rcon_name]
        self.assertEqual(rcon["spec"]["type"], "ClusterIP")
        port = rcon["spec"]["ports"][0]
        self.assertEqual(port["name"], "rcon")
        self.assertEqual(port["port"], 25575)
        self.assertEqual(port["targetPort"], "rcon")
        self.assertEqual(port["protocol"], "TCP")
        self.assertNotIn("nodePort", port, "RCON is cluster-only; no NodePort")

        server = next(c for c in pod_spec()["containers"] if c["name"] == "minecraft-server")
        rcon_port = next(p for p in server["ports"] if p["name"] == "rcon")
        self.assertEqual(rcon_port["containerPort"], 25575)
        self.assertEqual(rcon_port["protocol"], "TCP")

        # RCON is cluster-only: never behind Traefik or an HTTP ingress.
        ingresses = [d for d in rendered if d["kind"] in ("Ingress", "IngressRoute", "IngressRouteTCP")]
        for route in ingresses:
            self.assertNotIn(rcon_name, json.dumps(route), "RCON must not be exposed through Traefik")

    def test_server_motd_is_french(self):
        env = env_map()
        # Verified in the itzg image's files/property-definitions.json:
        # `motd` is mapped from the MOTD environment variable.
        motd = env.get("MOTD")
        self.assertIsNotNone(motd, "MOTD env is missing")
        # server.properties expects § section codes, not '&' codes.
        self.assertIn("§", motd, f"MOTD must use § color codes: {motd!r}")
        self.assertNotRegex(motd, r"&[0-9a-fk-or]", "MOTD must not use '&' codes")
        cleaned = re.sub(r"§[0-9a-fk-or]", "", motd).strip()
        self.assertGreater(len(cleaned), 0)
        self.assertNotEqual(cleaned.lower(), "a minecraft server")
        self.assertNotIn("a minecraft server", cleaned.lower())
        french_tokens = (
            "bienvenue",
            "serveur",
            "survie",
            "bon jeu",
            "joueurs",
            "français",
            "rejoignez",
        )
        self.assertTrue(
            any(token in cleaned.lower() for token in french_tokens),
            f"MOTD does not look French: {motd!r}",
        )
        # The public page URL is shown as text; vanilla MOTD has no click event.
        self.assertIn("https://ashuvidz.com/minecraft/", motd)
        self.assertIn("\\n", motd, "MOTD should keep the itzg literal \\n line break")
        # SERVER_NAME is the itzg mapping for server-name and stays a neutral proper noun.
        self.assertEqual(env.get("SERVER_NAME"), "ashulab")

    def test_beta_whitelist_is_enabled(self):
        env = env_map()
        # Verified against the pinned itzg image documentation: ENABLE_WHITELIST
        # sets white-list=true in server.properties (and its start script also
        # enforces the whitelist), while ONLINE_MODE keeps mojang auth on.
        self.assertEqual(env.get("ENABLE_WHITELIST"), "TRUE")
        self.assertEqual(env.get("ENFORCE_WHITELIST"), "TRUE")
        self.assertEqual(env.get("ONLINE_MODE"), "TRUE")
        for key, value in env.items():
            upper = key.upper()
            if "WHITELIST" in upper or upper == "ONLINE_MODE":
                self.assertNotIn(
                    str(value).strip().upper(),
                    {"FALSE", "0", "OFF", "NO"},
                    f"{key} would open the beta server",
                )
        for forbidden in ("DISABLE_WHITELIST", "OFFLINE_MODE", "PUBLIC"):
            self.assertNotIn(forbidden, env)

    def test_beta_exposure_query_is_off_and_no_proxy_is_installed(self):
        env = env_map()
        # The itzg image maps ENABLE_QUERY to server.properties enable-query.
        self.assertEqual(env.get("ENABLE_QUERY"), "FALSE")
        self.assertNotIn("velocity", " ".join(plugin_urls()).lower())
        rendered = render()
        proxies = [
            d["metadata"]["name"]
            for d in rendered
            if d["kind"] in ("Deployment", "StatefulSet", "Service")
            and "velocity" in d["metadata"]["name"].lower()
        ]
        self.assertEqual(proxies, [], "no Velocity proxy workload is installed")
        # Paper's full default config carries the disabled velocity proxy block.
        paper_global = load_yaml_file(CHART / "config/config/paper-global.yml")
        self.assertFalse(paper_global["proxies"]["velocity"]["enabled"])

        # The direct front door is one TCP route on Traefik's `mc` entry point,
        # with no HTTP route and no RCON port behind it.
        routes = [
            d
            for d in render()
            if d["kind"] in ("Ingress", "IngressRoute", "IngressRouteTCP", "IngressRouteUDP")
        ]
        self.assertEqual(len(routes), 1, "the chart must render exactly one TCP route")
        route = routes[0]
        self.assertEqual(route["kind"], "IngressRouteTCP")
        self.assertEqual(route["apiVersion"], "traefik.io/v1alpha1")
        self.assertEqual(route["spec"]["entryPoints"], ["mc"])
        self.assertEqual(route["spec"]["routes"][0]["match"], "HostSNI(`*`)")
        self.assertEqual(
            route["spec"]["routes"][0]["services"],
            [{"name": RELEASE, "port": "mc"}],
        )


TOWNY_CONFIG = CHART / "config/plugins/Towny/settings/config.yml"
TOWNY_PERMS = CHART / "config/plugins/Towny/settings/townyperms.yml"
TOWNY_WORLDS = CHART / "bootstrap/towny-worlds.txt"
LUCKPERMS = CHART / "bootstrap/luckperms.txt"

BETA_BASE_WORLDS = ("friends", "community", "vip", "farm_s1")
BETA_WORLDS = tuple(
    f"{base}{suffix}"
    for base in BETA_BASE_WORLDS
    for suffix in ("", "_nether", "_the_end")
)
LOBBY_WORLDS = tuple(
    f"{base}{suffix}"
    for base in ("friends", "community", "vip")
    for suffix in ("", "_nether", "_the_end")
)
FARM_WORLDS = tuple(
    f"farm_s1{suffix}" for suffix in ("", "_nether", "_the_end")
)
LUCKPERMS_ROLES = ("viewer", "vip", "friend", "moderator", "admin")


def load_yaml_file(path):
    with path.open(encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    if not isinstance(document, dict):
        raise AssertionError(f"{path} did not parse to a YAML mapping")
    return document


def _guide_page_text(page):
    return "\n".join(
        line if isinstance(line, str) else line["text"] for line in page["lines"]
    )


def luckperms_permissions():
    """Parse `lp group <group> permission set <node> <bool> [world=<w>]`."""
    grants = {}
    pattern = re.compile(
        r"^lp\s+group\s+(\S+)\s+permission\s+set\s+(\S+)\s+(true|false)"
        r"(?:\s+world=(\S+))?\s*$"
    )
    for raw in LUCKPERMS.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = pattern.match(line)
        if not match:
            raise AssertionError(f"unparsed LuckPerms line: {line!r}")
        group, node, value, world = match.groups()
        key = (group, node, world)
        if key in grants:
            raise AssertionError(f"duplicate LuckPerms permission line for {key}")
        grants[key] = value == "true"
    return grants


class MinecraftTownyTests(unittest.TestCase):
    def test_towny_config_pins_version_to_skip_migrations(self):
        # Towny treats a config without version.version as 0.97.5.10 and walks
        # its migration chain, which StackOverflows on Paper 26.2 and leaves the
        # plugin disabled; pin both keys to the plugin version.
        config = load_yaml_file(TOWNY_CONFIG)
        self.assertEqual(str(config["version"]["version"]), "0.103.3.1")
        self.assertEqual(str(config["version"]["last_run_version"]), "0.103.3.1")

    def test_towny_disables_economy_war_and_overclaim(self):
        config = load_yaml_file(TOWNY_CONFIG)
        self.assertIs(config["economy"]["using_economy"], False)
        self.assertEqual(config["new_world_settings"]["pvp"]["war_allowed"], "false")
        self.assertIs(
            config["claiming"]["overclaiming"][
                "being_overclaimed_allows_other_towns_to_steal_land"
            ],
            False,
        )
        worlds = TOWNY_WORLDS.read_text(encoding="utf-8")
        for world in BETA_WORLDS:
            self.assertRegex(
                worlds,
                rf"(?m)^\s*/townyworld\s+{re.escape(world)}\s+toggle\s+warallowed\s+off\s*$",
                f"missing warallowed off for {world}",
            )

    def test_towny_level_table_matches_formulas(self):
        config = load_yaml_file(TOWNY_CONFIG)
        levels = config["levels"]["town_level"]
        self.assertEqual(int(levels[0]["numResidents"]), 0)
        tiers = [level for level in levels if int(level["numResidents"]) > 0]
        residents = [int(level["numResidents"]) for level in tiers]
        caps = [int(level["townBlockLimit"]) for level in tiers]
        outposts = [int(level["townOutpostLimit"]) for level in tiers]
        self.assertEqual(residents, [1, 3, 6, 10, 15, 21, 28])
        self.assertEqual(caps, [12, 20, 34, 54, 82, 119, 169])
        self.assertEqual(outposts, [1, 1, 2, 2, 3, 3, 4])
        for index, level in enumerate(tiers, start=1):
            r = int(level["numResidents"])
            self.assertEqual(
                int(level["townBlockLimit"]),
                8 + 4 * r + (r * r) // 16,
            )
            self.assertEqual(
                int(level["townOutpostLimit"]),
                1 + (index - 1) // 2,
            )

    def test_towny_claim_distance_and_revert_settings(self):
        config = load_yaml_file(TOWNY_CONFIG)
        claiming = config["claiming"]
        self.assertIs(claiming["outposts"]["allow_outposts"], True)
        self.assertIs(
            claiming["outposts"][
                "limit_outposts_using_town_and_nation_levels"
            ],
            True,
        )
        distances = claiming["distance_rules"]
        self.assertEqual(distances["min_plot_distance_from_town_plot"], 5)
        self.assertEqual(distances["min_distance_from_town_homeblock"], 5)
        self.assertEqual(distances["min_distance_for_outpost_from_plot"], 5)
        self.assertEqual(distances["max_distance_for_outpost_from_town_plot"], 32)
        self.assertIs(
            distances["min_distances_ignored_for_towns_in_same_nation"],
            True,
        )

        revert = config["new_world_settings"]["plot_management"]["revert_on_unclaim"]
        self.assertIs(revert["enabled"], True)
        speed = str(revert["speed"]).strip().lower()
        self.assertNotIn(speed, {"instant", "now", "0", "0s"})
        match = re.fullmatch(r"(\d+)(s|m|h|d)", speed)
        self.assertIsNotNone(match, f"unparsed revert speed: {speed!r}")
        seconds = int(match.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[
            match.group(2)
        ]
        self.assertGreaterEqual(seconds, 1)

        ignore = revert.get("block_ignore") or []
        whitelist = revert.get("block_whitelist") or []
        if isinstance(ignore, str):
            ignore = [part.strip() for part in ignore.split(",")]
        if isinstance(whitelist, str):
            whitelist = [part.strip() for part in whitelist.split(",")]
        forbidden = (
            "DIAMOND_BLOCK",
            "CHEST",
            "SPAWNER",
            "NETHERITE_BLOCK",
            "EMERALD_BLOCK",
            "GOLD_BLOCK",
            "SHULKER_BOXES",
            "BEACON",
            "DRAGON_EGG",
            "FURNACE",
        )
        ignore_text = " ".join(str(item).upper() for item in ignore)
        for token in forbidden:
            self.assertNotIn(token, ignore_text)
        natural_only = {
            "STONE",
            "GRANITE",
            "DIORITE",
            "ANDESITE",
            "DIRT",
            "GRASS_BLOCK",
            "SAND",
            "GRAVEL",
            "CLAY",
            "WATER",
            "LAVA",
            "DEEPSLATE",
            "TUFF",
            "BEDROCK",
        }
        if whitelist:
            self.assertTrue(
                {str(item).upper() for item in whitelist} <= natural_only,
                "block_whitelist must name only natural terrain blocks",
            )

    def test_mayor_has_no_resident_plot_or_forced_evict_rights(self):
        perms = load_yaml_file(TOWNY_PERMS)
        towns = perms["towns"]
        mayor = set(towns["mayor"])
        assistant = set(towns["ranks"]["assistant"])
        residents = set(towns["default"])
        forbidden = {
            "towny.claimed.owntown.*",
            "towny.command.plot.unclaim",
            "towny.command.plot.asmayor",
            "towny.command.plot.evict",
            "towny.command.town.delete",
        }
        broad = {
            "towny.command.plot.*",
            "towny.command.town.*",
            "towny.claimed.owntown.*",
        }
        for name, group in (("mayor", mayor), ("assistant", assistant)):
            self.assertEqual(group & forbidden, set(), name)
            self.assertEqual(group & broad, set(), name)
            self.assertFalse(
                any(perm.startswith("towny.claimed.owntown") for perm in group),
                f"{name} must not get resident-plot claims",
            )
        self.assertIn("towny.claimed.townowned.*", mayor)
        self.assertIn("towny.claimed.townowned.*", assistant)
        for forced in (
            "towny.command.plot.evict",
            "towny.command.plot.asmayor",
            "towny.command.town.delete",
        ):
            self.assertNotIn(forced, residents)
        for wildcard in ("towny.command.plot.*", "towny.command.town.*"):
            self.assertNotIn(wildcard, residents)

    def test_towny_server_text_is_french(self):
        config = load_yaml_file(TOWNY_CONFIG)
        language = config["language"]
        selected = str(language["language"]).strip()
        self.assertEqual(selected.lower(), "fr-fr.yml")
        self.assertNotEqual(selected.lower(), "en-us.yml")
        enabled = language.get("enabled_languages", "")
        if isinstance(enabled, str):
            enabled = [part.strip() for part in enabled.split(",") if part.strip()]
        normalized = {str(item).strip().lower().removesuffix(".yml") for item in enabled}
        self.assertIn("fr-fr", normalized, "French must be enabled")
        # No configured server-facing message, town or world alias may be English-only.
        for key in ("town_names", "world_names", "messages"):
            if key in config:
                self.fail(f"unexpected untested translation block {key!r}")

    def test_luckperms_denies_wild_building_in_lobby(self):
        grants = luckperms_permissions()
        self.assertFalse(
            any(
                node == "multiverse.access.*" and value
                for (group, node, world), value in grants.items()
            ),
            "no group may receive the multiverse.access.* wildcard",
        )
        for (group, node, world), value in grants.items():
            if group == "default" and node == "multiverse.access.*" and value:
                self.fail("default group must not receive multiverse.access.*")
        for role in LUCKPERMS_ROLES:
            for world in FARM_WORLDS:
                self.assertIs(
                    grants.get((role, "towny.wild.*", world)),
                    True,
                    f"{role} must build wild in {world}",
                )
            for world in LOBBY_WORLDS:
                self.assertIs(
                    grants.get((role, "towny.wild.*", world)),
                    False,
                    f"{role} must not build wild in {world}",
                )
        for role in LUCKPERMS_ROLES:
            expected = role in ("friend", "moderator", "admin")
            for node, world in (
                ("multiverse.access.friends", None),
                ("multiverse.access.friends_nether", None),
                ("multiverse.access.friends_the_end", None),
            ):
                self.assertIs(
                    grants.get((role, node, world)),
                    expected,
                    f"{role} {node}",
                )
        for (group, node, world), value in grants.items():
            if node.startswith("multiverse.access.friends") and value:
                self.assertIn(group, ("friend", "moderator", "admin"))

    def test_luckperms_mailbox_is_one_way(self):
        grants = luckperms_permissions()
        send = "mailboxgui.player.packagecommandsend"
        open_node = "mailboxgui.player.open"
        for role in LUCKPERMS_ROLES:
            for world in FARM_WORLDS:
                self.assertIs(grants.get((role, send, world)), True, (role, world))
                self.assertIs(grants.get((role, open_node, world)), False, (role, world))
            for world in LOBBY_WORLDS:
                self.assertIs(grants.get((role, send, world)), False, (role, world))
                self.assertIs(grants.get((role, open_node, world)), True, (role, world))


WORLDS_BOOTSTRAP = CHART / "bootstrap/worlds.txt"
INVENTORY_GROUPS = CHART / "config/plugins/Multiverse-Inventories/groups.yml"
MAILBOX_CONFIG = CHART / "config/plugins/MailboxGUI/config.yml"
NETHER_PORTAL_LINKS = CHART / "config/plugins/Multiverse-NetherPortals/links.yml"

BORDER_B0 = 2000
BORDER_BMAX = 6000
FRENCH_ALIASES = {
    "friends": "Amis",
    "community": "Communauté",
    "vip": "VIP",
    "farm_s1": "Ferme",
}


def world_base(world):
    return world.removesuffix("_nether").removesuffix("_the_end")


def world_dimension(world):
    if world.endswith("_nether"):
        return "nether"
    if world.endswith("_the_end"):
        return "end"
    return "normal"


def border_target(p_star, a_star):
    """B_target = min(Bmax, ceil(B0 + 64*sqrt(P*) + 16*sqrt(A*)))."""
    return min(
        BORDER_BMAX,
        math.ceil(BORDER_B0 + 64 * math.sqrt(p_star) + 16 * math.sqrt(a_star)),
    )


def border_new(b_current, b_target, b_manual):
    """B_new = max(B_current, B_target, B_manual): the border never shrinks."""
    return max(b_current, b_target, b_manual)


def nether_radius(radius):
    return math.ceil(radius / 8)


class MinecraftWorldTests(unittest.TestCase):
    def _worlds_text(self):
        return WORLDS_BOOTSTRAP.read_text(encoding="utf-8")

    def test_world_bootstrap_names_lobbies_and_farm(self):
        text = self._worlds_text()
        creates = {}
        for raw in text.splitlines():
            line = raw.strip()
            match = re.match(
                r"^/mv\s+create\s+(\S+)\s+(normal|nether|THE_END)(?:\s|$)", line
            )
            if match:
                creates[match.group(1)] = match.group(2)
        self.assertEqual(set(creates), set(BETA_WORLDS))
        for world, environment in creates.items():
            expected = {
                "normal": "normal",
                "nether": "nether",
                "end": "THE_END",
            }[world_dimension(world)]
            self.assertEqual(environment, expected, world)

        for world in BETA_WORLDS:
            base = world_base(world)
            self.assertRegex(
                text,
                rf"(?m)^\s*/mv\s+modify\s+{re.escape(world)}\s+set\s+respawn-world\s+{re.escape(base)}\s*$",
                f"missing respawn-world {base} for {world}",
            )
        for base in BETA_BASE_WORLDS:
            self.assertRegex(
                text,
                rf"(?m)^\s*/mv\s+modify\s+{re.escape(base)}\s+set\s+respawn-world\s+{re.escape(base)}\s*$",
            )

        links = []
        for raw in text.splitlines():
            line = raw.strip()
            match = re.match(
                r"^/mvnp\s+link\s+(nether|end)\s+(\S+)\s+(\S+)(?:\s+--bidirectional)?\s*$",
                line,
            )
            if match:
                links.append(match.groups())
        self.assertEqual(len(links), len(BETA_BASE_WORLDS) * 2)
        suffixes = {"nether": "_nether", "end": "_the_end"}
        for link_type, source, target in links:
            self.assertEqual(world_base(source), world_base(target))
            self.assertEqual(world_dimension(source), "normal")
            self.assertEqual(target, f"{source}{suffixes[link_type]}")
            self.assertFalse(
                world_base(source) == "farm_s1"
                and world_base(target) in ("friends", "community", "vip")
            )
            if world_base(source) in ("friends", "community", "vip"):
                self.assertNotEqual(world_base(target), "farm_s1")

        # The persisted links file mirrors the bootstrap, with no cross-base link.
        links_doc = load_yaml_file(NETHER_PORTAL_LINKS)
        self.assertIsInstance(links_doc, dict)
        for source, entry in links_doc.items():
            for link_type, target in entry.items():
                self.assertIn(link_type, ("nether", "end"))
                self.assertEqual(world_base(source), world_base(target))
                dimension = world_dimension(source)
                if dimension == "normal":
                    self.assertEqual(target, f"{source}{suffixes[link_type]}")
                else:
                    self.assertEqual(dimension, link_type)
                    self.assertEqual(target, world_base(source))
                reverse = links_doc.get(target, {}).get(link_type)
                self.assertEqual(reverse, source)

    def test_farm_inventory_group_is_separate(self):
        groups = load_yaml_file(INVENTORY_GROUPS)["groups"]
        self.assertIsInstance(groups, dict)
        self.assertGreaterEqual(len(groups), 2)
        for name, group in groups.items():
            self.assertIsInstance(group["worlds"], list, name)
            self.assertIsInstance(group["shares"], list, name)

        lobby_group_names = [
            name
            for name, group in groups.items()
            if set(group["worlds"]) & set(LOBBY_WORLDS)
        ]
        farm_group_names = [
            name
            for name, group in groups.items()
            if set(group["worlds"]) & set(FARM_WORLDS)
        ]
        self.assertEqual(len(lobby_group_names), 1, lobby_group_names)
        self.assertEqual(len(farm_group_names), 1, farm_group_names)
        lobby_name = lobby_group_names[0]
        farm_name = farm_group_names[0]
        self.assertNotEqual(lobby_name, farm_name)

        lobby_worlds = set(groups[lobby_name]["worlds"])
        farm_worlds = set(groups[farm_name]["worlds"])
        self.assertEqual(lobby_worlds, set(LOBBY_WORLDS))
        self.assertEqual(farm_worlds, set(FARM_WORLDS))
        self.assertNotIn("farm_s1", lobby_worlds)
        self.assertTrue(lobby_worlds.isdisjoint(farm_worlds))
        self.assertEqual(set(groups), {lobby_name, farm_name})

        for name in (lobby_name, farm_name):
            shares = set(groups[name]["shares"])
            self.assertIn("inventory_contents", shares, name)
            self.assertIn("ender_chest", shares, name)
            self.assertTrue(
                {"xp", "hit_points"} & shares,
                f"{name} must share stats",
            )
        # Each group has its own ender chest share and the groups share no world,
        # so no ender chest contents can cross the lobby/farm boundary.
        self.assertIn("ender_chest", set(groups[lobby_name]["shares"]))
        self.assertIn("ender_chest", set(groups[farm_name]["shares"]))
        self.assertTrue(
            set(groups[lobby_name]["worlds"]).isdisjoint(
                set(groups[farm_name]["worlds"])
            )
        )

    def test_mailbox_config_keeps_command_access_and_no_forced_resource_pack(self):
        config = load_yaml_file(MAILBOX_CONFIG)
        self.assertIs(config["mailbox"]["command-open"]["enabled"], True)
        self.assertIs(config["package"]["player-command-send"]["enabled"], True)

        open_worlds = config["mailbox"]["command-open"]["worlds"]
        self.assertIs(open_worlds["enabled"], True)
        self.assertEqual(set(open_worlds["whitelist"]), set(LOBBY_WORLDS))
        self.assertTrue(set(open_worlds["whitelist"]).isdisjoint(FARM_WORLDS))

        send_worlds = config["package"]["player-command-send"]["worlds"]
        self.assertIs(send_worlds["enabled"], True)
        self.assertEqual(set(send_worlds["whitelist"]), set(FARM_WORLDS))
        self.assertTrue(set(send_worlds["whitelist"]).isdisjoint(LOBBY_WORLDS))

        self.assertIs(config["money"]["enabled"], False)
        cod = config["package"]["cash-on-demand"]
        self.assertIs(cod["enabled"], False)
        self.assertIs(cod["vault-economy-currency"], False)
        self.assertIs(cod["item-currency"], False)

        locale = config["locale"]
        self.assertEqual(str(locale["default"]).strip().lower(), "fr")
        self.assertEqual(
            str(locale["command-syntax"]["default"]).strip().lower(), "fr"
        )
        self.assertIs(config["gui-customization"]["enabled"], False)

        def walk(node, prefix=""):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield from walk(value, f"{prefix}.{key}" if prefix else str(key))
            elif isinstance(node, list):
                for index, value in enumerate(node):
                    yield from walk(value, f"{prefix}[{index}]")
            else:
                yield prefix, node

        for key, value in walk(config):
            lowered = key.lower()
            if "resource" in lowered and "pack" in lowered:
                self.assertNotIn(value, (True, "true", "on", "yes"), key)
            if ("force" in lowered or "require" in lowered) and "pack" in lowered:
                self.assertNotIn(value, (True, "true", "on", "yes"), key)

    def test_physical_mailbox_access_points_are_disabled(self):
        config = load_yaml_file(MAILBOX_CONFIG)
        # Verified in MailboxGUI 6.1.0: public access mailboxes are guarded by
        # public-mailbox.enabled / public-mailbox.mailboxes.enabled and
        # mailboxgui.player.postoffice.pobox; Post Office NPCs by
        # mailboxgui.player.postoffice.npc. The public access point and starter
        # mailbox kit paths are disabled so no shared/open-access mailbox can be
        # placed or opened in a farm world.
        public = config["public-mailbox"]
        self.assertIs(public["enabled"], False)
        self.assertIs(public["mailboxes"]["enabled"], False)
        self.assertIs(public["mailboxes"]["allow-any-player-open"], False)
        self.assertIs(config["mailbox"]["kit"]["enabled"], False)
        # Player mailboxes are capped to one and commands remain the only
        # one-way path: /mb open lobby-only, /mb send package farm-only.
        self.assertEqual(config["mailbox"]["max-mailboxes-per-player"], 1)
        self.assertIs(config["mailbox"]["command-open"]["enabled"], True)
        self.assertEqual(
            set(config["mailbox"]["command-open"]["worlds"]["whitelist"]),
            set(LOBBY_WORLDS),
        )
        self.assertEqual(
            set(config["package"]["player-command-send"]["worlds"]["whitelist"]),
            set(FARM_WORLDS),
        )

        grants = luckperms_permissions()
        for role in LUCKPERMS_ROLES:
            for node in (
                "mailboxgui.player.postoffice.npc",
                "mailboxgui.player.postoffice.pobox",
            ):
                self.assertIs(
                    grants.get((role, node, None)),
                    False,
                    f"{role} must not open a public mailbox access point: {node}",
                )

    def test_farm_physical_mailbox_registration_blocked(self):
        # MailboxGUI 6.1.0 has no world-aware physical mailbox registration
        # (MailCommand.handlePlayerRegister only checks
        # mailboxgui.player.use), so WorldGuard's blocked-cmds global flag on
        # the farm worlds is the enforcement. CommandFilter normalizes
        # whitespace and strips command namespaces.
        env = env_map()
        plugins = plugin_urls()
        for expected in (
            "https://cdn.modrinth.com/data/1u6JkXh5/versions/YFnqiUlL/worldedit-bukkit-7.4.6.jar",
            "https://cdn.modrinth.com/data/DKY9btbd/versions/TtfwTyi6/worldguard-bukkit-7.0.19.jar",
        ):
            self.assertIn(expected, plugins)
        for url in plugins:
            self.assertNotIn("latest", url.lower(), url)

        text = WORLDS_BOOTSTRAP.read_text(encoding="utf-8")
        blocked = {}
        for raw in text.splitlines():
            line = raw.strip()
            match = re.match(
                r"^/rg\s+flag\s+-w\s+(\S+)\s+__global__\s+blocked-cmds\s+(.+)$",
                line,
            )
            if match:
                world, value = match.groups()
                # WorldEdit CommandContext.getJoinedStrings(2) joins the
                # unquoted remaining args with single spaces; quotes stay
                # literal in the value, so the bootstrap line must be unquoted.
                self.assertNotIn('"', value, f"{world} blocked-cmds must be unquoted")
                self.assertNotIn("'", value, f"{world} blocked-cmds must be unquoted")
                blocked.setdefault(world, set()).update(
                    part.strip().lower() for part in value.split(",") if part.strip()
                )
        self.assertEqual(set(blocked), set(FARM_WORLDS))

        mb_roots = (
            "mailbox",
            "mb",
            "mailboxgui",
            "boîteauxlettres",
            "bal",
        )
        admin_roots = (
            "mba",
            "mailboxadmin",
            "boîteauxlettresadmin",
            "bala",
        )
        expected_blocked = set()
        for root in mb_roots:
            expected_blocked.update(
                f"/{root} {suffix}"
                for suffix in (
                    "register",
                    "inscrire",
                    "admin register",
                    "admin inscrire",
                    "administration register",
                    "administration inscrire",
                )
            )
        for root in admin_roots:
            expected_blocked.update(
                f"/{root} {suffix}" for suffix in ("register", "inscrire")
            )
        self.assertEqual(len(expected_blocked), 38)

        for world in FARM_WORLDS:
            self.assertEqual(
                blocked[world],
                expected_blocked,
                f"{world} blocked-cmds is not the exact register/admin list",
            )
            self.assertNotIn("/mb open", blocked[world])
            self.assertNotIn("/mb send package", blocked[world])

        # Mimic WorldGuard 7.0.19 CommandFilter.apply().
        import re as _re

        def wg_allows(command, denied_entries):
            command = command.lower()
            command = _re.sub(r"^/([^ :]*:)?", "/", command)
            used = command.split()
            for denied in denied_entries:
                parts = denied.lower().split()
                for index, part in enumerate(parts):
                    if index >= len(used) or used[index] != part:
                        break
                    if index + 1 == len(parts):
                        return False
            return True

        farm_denied = blocked["farm_s1"]
        attempts = set(expected_blocked)
        for entry in tuple(expected_blocked):
            attempts.add(entry.replace(" ", "  ", 1))
        for entry in tuple(expected_blocked):
            if entry.startswith("/mb "):
                attempts.add("/mailboxgui:" + entry[1:])
                attempts.add("/mailboxgui:" + entry[1:].replace(" ", "   ", 1))
            elif entry.startswith("/mba "):
                attempts.add("/mailboxgui:" + entry[1:])
        for attempt in sorted(attempts):
            self.assertFalse(
                wg_allows(attempt, farm_denied),
                f"farm bypass not blocked: {attempt}",
            )
        for allowed in (
            "/mb open",
            "/mb send package",
            "/mailbox send package",
            "/mailboxgui:mb send package",
            "/boîteauxlettres envoyer colis",
            "/boîteauxlettres ouvrir",
            "/bal envoyer colis",
        ):
            self.assertTrue(
                wg_allows(allowed, farm_denied),
                f"allowed farm command blocked: {allowed}",
            )
        # Lobby worlds have no blocked-cmds line so lobby physical mailboxes
        # and /mb open still work there.
        for world in LOBBY_WORLDS:
            self.assertNotIn(world, blocked)

        config = load_yaml_file(MAILBOX_CONFIG)
        self.assertIs(config["mailbox"]["command-open"]["enabled"], True)
        self.assertEqual(
            set(config["mailbox"]["command-open"]["worlds"]["whitelist"]),
            set(LOBBY_WORLDS),
        )
        self.assertIs(config["package"]["player-command-send"]["enabled"], True)
        self.assertEqual(
            set(config["package"]["player-command-send"]["worlds"]["whitelist"]),
            set(FARM_WORLDS),
        )

    def test_world_aliases_are_french(self):
        text = self._worlds_text()
        aliases = {}
        for raw in text.splitlines():
            line = raw.strip()
            match = re.match(
                r'^/mv\s+modify\s+(\S+)\s+set\s+alias\s+"([^"]+)"\s*$', line
            )
            if match:
                aliases[match.group(1)] = match.group(2)
        # The non-playable primary world `world` also carries a French alias
        # so a leak shows it is out of play; the playable worlds stay exact.
        self.assertEqual(set(aliases) - {"world"}, set(BETA_WORLDS))
        self.assertIn("world", aliases)
        self.assertIn("hors jeu", aliases["world"].lower())
        french_bases = set(FRENCH_ALIASES.values())
        for world, alias in aliases.items():
            if world != "world":
                base_alias = FRENCH_ALIASES[world_base(world)]
                self.assertIn(base_alias, alias)
                self.assertTrue(
                    any(alias.startswith(name) for name in french_bases),
                    f"{world} alias is not French: {alias!r}",
                )
                self.assertNotEqual(alias, world)
                self.assertNotIn("_", alias)
                self.assertNotIn("_nether", alias)
                self.assertNotIn("_the_end", alias)
        for base, alias in FRENCH_ALIASES.items():
            self.assertEqual(aliases[base], alias)
            self.assertRegex(alias, r"[A-Za-zÀ-ÿ]")
        # Commands still address the internal world IDs, never the aliases.
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith(("/mv ", "/mvnp ")):
                alias_values = set(aliases.values())
                for alias in alias_values:
                    self.assertNotIn(f" {alias} ", line, line)
                    self.assertFalse(line.endswith(f" {alias}"), line)

    def test_border_formula_never_shrinks_and_scales_nether(self):
        self.assertEqual(border_new(2200, 2100, 0), 2200)
        self.assertEqual(border_target(15, 300), 2525)
        self.assertEqual(nether_radius(2525), 316)
        self.assertEqual(nether_radius(2525), math.ceil(2525 / 8))
        self.assertEqual(border_new(2000, border_target(15, 300), 0), 2525)
        self.assertEqual(border_new(2600, border_target(15, 300), 0), 2600)
        self.assertEqual(border_new(2000, 2100, 3000), 3000)
        self.assertEqual(border_target(0, 0), BORDER_B0)
        self.assertEqual(border_target(10**6, 10**6), BORDER_BMAX)

        text = self._worlds_text()
        self.assertIn("B0=2000", text.replace(" ", ""))
        self.assertIn("Bmax=6000", text.replace(" ", ""))
        self.assertRegex(
            text,
            r"B_target\s*=\s*min\(Bmax,\s*ceil\(B0\s*\+\s*64\*sqrt\(P\*\)\s*\+\s*16\*sqrt\(A\*\)\)\)",
        )
        self.assertRegex(
            text, r"B_new\s*=\s*max\(B_current,\s*B_target,\s*B_manual\)"
        )
        self.assertRegex(text, r"ceil\(B/8\)")

        # Verified against Multiverse-Core 5.8.3 WorldBorderCommand:
        # `/mv worldborder set <size> [time] [world]`; the console command
        # names the explicit `0s` time so the world argument is unambiguous.
        sizes = {}
        for raw in text.splitlines():
            line = raw.strip()
            match = re.match(
                r"^/mv\s+worldborder\s+set\s+(\d+)\s+0s\s+(\S+)\s*$", line
            )
            if match:
                sizes[match.group(2)] = int(match.group(1))
        self.assertEqual(set(sizes), set(BETA_WORLDS))
        for world, diameter in sizes.items():
            dimension = world_dimension(world)
            radius = (
                nether_radius(BORDER_B0) if dimension == "nether" else BORDER_B0
            )
            self.assertEqual(diameter, 2 * radius, world)


DATAPACK = CHART / "config/datapacks/lobby-strip"
NOCURE_CONFIG = CHART / "config/plugins/NoCure/config.yml"
HIDDENORE_CONFIG = CHART / "config/plugins/HiddenOre/hiddenore.toml"


def parse_world_creates():
    creates = {}
    for raw in WORLDS_BOOTSTRAP.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.startswith("/mv create "):
            continue
        parts = line.split()
        if len(parts) < 4:
            raise AssertionError(f"unparsed world create: {line!r}")
        name, environment = parts[2], parts[3]
        flags = parts[4:]
        if name in creates:
            raise AssertionError(f"duplicate world create for {name}")
        creates[name] = (environment, flags)
    return creates


def exec_config_copy_script(tmp):
    root = pathlib.Path(tmp)
    src_root = root / "config-template"
    dst_root = root / "data"
    shutil.copytree(CHART / "config", src_root)
    pod = pod_spec()
    init = next(c for c in pod["initContainers"] if c["name"] == "config-copy")
    body = "\n".join(init.get("args", []))
    rendered = body
    rendered = rendered.replace(
        "src_root=/config-template", f"src_root={src_root}"
    )
    rendered = rendered.replace("dst_root=/data", f"dst_root={dst_root}")
    rendered = rendered.replace("chown 1000:1000", ":")
    subprocess.run(
        ["sh", "-ec", rendered],
        check=True,
        capture_output=True,
        text=True,
    )
    return dst_root


class MinecraftLobbyStrippingTests(unittest.TestCase):
    def test_lobby_worlds_created_without_structures(self):
        creates = parse_world_creates()
        self.assertEqual(set(creates), set(BETA_WORLDS))
        no_structures = {
            name
            for name, (_, flags) in creates.items()
            if "--no-structures" in flags
        }
        self.assertEqual(
            no_structures,
            set(LOBBY_WORLDS),
            "every lobby world create must carry --no-structures, none of farm_s1*",
        )
        for world in LOBBY_WORLDS:
            _, flags = creates[world]
            self.assertEqual(
                flags.count("--no-structures"),
                1,
                f"{world} must carry exactly one --no-structures flag",
            )
        for base in BETA_BASE_WORLDS:
            self.assertEqual(creates[base][0], "normal")
            self.assertEqual(creates[f"{base}_nether"][0], "nether")
            self.assertEqual(creates[f"{base}_the_end"][0], "THE_END")
        for world in FARM_WORLDS:
            self.assertNotIn("--no-structures", creates[world][1], world)
        # Verified in pinned Multiverse-Core 5.8.3 CreateCommand: flag name
        # --no-structures (alias -a) sets CreateWorldOptions.generateStructures(false).

    def test_hiddenore_removes_lobby_ores_only(self):
        urls = plugin_urls()
        version, expected_url = PINNED_PLUGINS["HiddenOre"]
        self.assertEqual(version, "1.6.3")
        self.assertIn(expected_url, urls)
        self.assertNotIn("latest", expected_url.lower())
        self.assertFalse(
            any("ore-control" in url.lower() for url in urls),
            "Ore-Control must be gone after the HiddenOre replacement",
        )
        self.assertIn(
            key_for("plugins/HiddenOre/hiddenore.toml"),
            configmap()["data"],
        )

        config = tomllib.loads(HIDDENORE_CONFIG.read_text(encoding="utf-8"))
        self.assertIs(config["ore-removal"]["enabled"], True)
        self.assertIs(config["ore-removal"]["global"]["default"], False)
        exceptions = config["ore-removal"]["exceptions"]
        self.assertEqual(
            set(exceptions),
            {f"minecraft:{world}" for world in LOBBY_WORLDS},
            "only the nine lobby worlds may override the global ore policy",
        )
        for world in LOBBY_WORLDS:
            self.assertEqual(
                exceptions[f"minecraft:{world}"],
                {"default": True},
                world,
            )
        for farm in FARM_WORLDS:
            self.assertNotIn(f"minecraft:{farm}", exceptions)
        # Reward/vein pipeline inert: only unbreakable bedrock is managed and
        # the single drop rule can never fire.
        self.assertEqual(config["blocks"], {"bedrock": {"drop": "bedrock"}})
        self.assertIs(config["veins"]["allow_placed_blocks"], False)
        self.assertIs(config["blast_mining"]["enabled"], False)
        self.assertEqual(len(config["drops"]), 1)
        self.assertEqual(config["drops"][0]["type"], "command")
        self.assertEqual(config["drops"][0]["chance"], 0.0)
        self.assertIs(config["metrics"], False)
        self.assertIs(config["update_notifications"], False)
        self.assertIs(config["auto_pickup_drops"], False)
        self.assertEqual(config["language"], "en_US")

    def test_global_dungeon_datapack_is_minimal_and_copied_each_start(self):
        pack_meta = json.loads(
            (DATAPACK / "pack.mcmeta").read_text(encoding="utf-8")
        )
        pack = pack_meta["pack"]
        # 26.3 data-pack format, as the built-in packs in the 26.3 client jar
        # declare it (version.json data_major 121, data_minor 0).
        self.assertEqual(pack.get("min_format"), [121, 0])
        self.assertEqual(pack.get("max_format"), 121)
        self.assertNotIn("placeholder", pack.get("description", "").lower())

        json_files = sorted(
            path.relative_to(DATAPACK).as_posix()
            for path in DATAPACK.rglob("*.json")
        )
        expected_json = [
            "data/minecraft/worldgen/configured_feature/monster_room.json",
            "data/minecraft/worldgen/placed_feature/monster_room.json",
            "data/minecraft/worldgen/placed_feature/monster_room_deep.json",
        ]
        self.assertEqual(
            json_files,
            expected_json,
            "the global pack must only carry the minimal dungeon overrides",
        )
        for relative in expected_json:
            json.loads((DATAPACK / relative).read_text(encoding="utf-8"))

        configured = json.loads(
            (
                DATAPACK
                / "data/minecraft/worldgen/configured_feature/monster_room.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(configured, {"type": "minecraft:no_op", "config": {}})
        for name in ("monster_room", "monster_room_deep"):
            placed = json.loads(
                (
                    DATAPACK
                    / f"data/minecraft/worldgen/placed_feature/{name}.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(placed["feature"], "minecraft:monster_room")
            self.assertEqual(
                placed["placement"], [{"type": "minecraft:count", "count": 0}]
            )

        for removed in (
            "data/minecraft/worldgen/biome",
            "data/minecraft/worldgen/structure_set",
            "data/lobby_strip",
        ):
            self.assertFalse(
                (DATAPACK / removed).exists(),
                f"{removed} from the old full-tree datapack must be gone",
            )

        pod = pod_spec()
        init = next(c for c in pod["initContainers"] if c["name"] == "config-copy")
        script = "\n".join([*init.get("command", []), *init.get("args", [])])
        self.assertRegex(script, r"world/datapacks/lobby-strip")
        self.assertNotIn("farm_s1", script)
        self.assertNotRegex(script, r"(?m)^\s*for\s+world\s+in\b")

        with tempfile.TemporaryDirectory() as tmp:
            dst_root = exec_config_copy_script(tmp)
            pack_dst = dst_root / "world/datapacks/lobby-strip"
            self.assertEqual(
                (pack_dst / "pack.mcmeta").read_text(encoding="utf-8"),
                (DATAPACK / "pack.mcmeta").read_text(encoding="utf-8"),
            )
            for relative in expected_json:
                self.assertEqual(
                    (pack_dst / relative).read_text(encoding="utf-8"),
                    (DATAPACK / relative).read_text(encoding="utf-8"),
                )
            # The primary world may already exist; only its datapacks subtree
            # is touched, and the pack is copied there on every start
            # (idempotent), globally and only once in the tree.
            copies = sorted(
                path
                for path in dst_root.rglob("pack.mcmeta")
                if path.parent.name == "lobby-strip"
            )
            self.assertEqual(copies, [pack_dst / "pack.mcmeta"])
            for world in BETA_BASE_WORLDS:
                self.assertFalse(
                    (dst_root / world / "datapacks").exists(),
                    f"per-world datapacks folder must not be created for {world}",
                )
            self.assertFalse((dst_root / "datapacks").exists())
            self.assertTrue(
                (dst_root / "plugins/NoCure/config.yml").is_file()
            )
            self.assertTrue(
                (
                    dst_root
                    / "plugins/HiddenOre/hiddenore.toml"
                ).is_file()
            )

    def test_no_villager_shortcut_remains(self):
        # NoCure 1.2.1 is pinned and its config only uses the keys its jar
        # declares (notifications.*); it cancels zombie-villager curing
        # globally, with no world filter or spawn toggle.
        urls = plugin_urls()
        self.assertIn(PINNED_PLUGINS["NoCure"][1], urls)
        config = load_yaml_file(NOCURE_CONFIG)
        self.assertEqual(set(config), {"notifications"})
        notifications = config["notifications"]
        self.assertTrue(
            set(notifications)
            <= {
                "console",
                "operators",
                "discordsrv",
                "discordsrv-channel",
                "cooldown-seconds",
            },
            "NoCure 1.2.1 has no other config keys",
        )
        self.assertIs(notifications["console"], True)
        self.assertIs(notifications["operators"], False)
        self.assertIs(notifications["discordsrv"], False)
        self.assertIsInstance(notifications["cooldown-seconds"], int)

        # Lobby villages are removed by Multiverse --no-structures on all nine
        # lobby worlds; farm worlds keep structures.
        creates = parse_world_creates()
        lobby_without_structures = {
            name
            for name, (_, flags) in creates.items()
            if "--no-structures" in flags
        }
        self.assertEqual(lobby_without_structures, set(LOBBY_WORLDS))
        for world in FARM_WORLDS:
            self.assertIn(world, creates)
            self.assertNotIn("--no-structures", creates[world][1])

        # Documented limitations: NoCure is global (curing also blocked in
        # farm worlds); the dungeon datapack is global (farm loses dungeon
        # spawners/chests); lobby ores are replaced per world by HiddenOre.
        datapack_readme = (DATAPACK / "README.md").read_text(encoding="utf-8")
        for token in (
            "NoCure",
            "farm_s1",
            "--no-structures",
            "HiddenOre",
            "monster_room",
        ):
            self.assertIn(token, datapack_readme, f"datapack README omits {token}")
        chart_readme = (CHART / "README.md").read_text(encoding="utf-8")
        for token in ("NoCure", "HiddenOre", "farm_s1"):
            self.assertIn(token, chart_readme, f"chart README omits {token}")
        self.assertIn("curing", chart_readme.lower())


SPAWN_PROTECTION_CONFIG = CHART / "config/plugins/SpawnProtection/config.yml"
GRAVESX_DIR = CHART / "config/plugins/GravesX/config"
GRAVESX_GRAVE = GRAVESX_DIR / "grave.yml"
GRAVESX_CONFIG = GRAVESX_DIR / "config.yml"
GRAVESX_FR = GRAVESX_DIR / "language/fr-FR.yml"
FARM_SPAWN = CHART / "bootstrap/farm-spawn.txt"
CHART_README = CHART / "README.md"

FRENCH_MARKERS = (
    "votre",
    "vous",
    "votre ",
    "êtes",
    "plus",
    "tombe",
    "protection",
    "terminée",
    "près",
    "poursuis",
    "monstre",
    "monstres",
    "en attente",
    "butin",
    "mort",
    "repos",
    "objets",
    "niveau",
    "point",
    "revenir",
    "téléport",
    "désactivée",
    "aucune",
    "introuvable",
    "créée",
    "sécurisée",
    "tombeau",
    "avis",
    "décès",
    "tué",
    "lieu",
    "date",
    "monde",
    "raison",
    "cause",
    "prochaine",
    "impossible",
    "attendez",
    "déplacé",
    "interdit",
    "autorisé",
    "refusé",
    "propriétaire",
    "attente",
    "réessayer",
    "expirée",
    "abandonnée",
    "joueur",
    "serveur",
    "commande",
    "messages",
)


def flatten(text):
    return re.sub(r"\s+", " ", str(text)).strip().lower()


class MinecraftDeathAndClaimSafetyTests(unittest.TestCase):
    def test_spawn_protection_is_fixed_pvp_only(self):
        config = load_yaml_file(SPAWN_PROTECTION_CONFIG)
        self.assertEqual(
            set(config),
            {
                "protection",
                "mob-protection",
                "tab-list",
                "claim",
                "proximity-detection",
                "death-effects",
                "messages",
            },
        )
        protection = config["protection"]
        seconds = int(protection["default-seconds"])
        self.assertGreaterEqual(seconds, 120, "fixed 120-180 s respawn protection")
        self.assertLessEqual(seconds, 180, "fixed 120-180 s respawn protection")
        self.assertIs(protection["restart-when-dying"], True)
        # PvE/TNT/lava must still damage: the mob-protection system is the
        # plugin's only PvE shield, so it is off entirely and not re-granted on
        # death.
        mob = config["mob-protection"]
        self.assertIs(mob["enabled"], False)
        self.assertIs(mob["on-death"], False)
        # The daily claim would grant a 1800 s protection, outside the fixed
        # 120-180 s window.
        self.assertIs(config["claim"]["enabled"], False)
        self.assertIs(config["tab-list"]["enabled"], True)
        self.assertGreater(int(config["proximity-detection"]["radius"]), 0)
        self.assertGreater(int(config["proximity-detection"]["min-time-seconds"]), 0)
        self.assertIs(config["death-effects"]["enabled"], False)

        # No escalation, kill-count, streak or stacked-progression option may
        # appear anywhere in the file (the plugin 1.5 has none either).
        flat = flatten(
            "\n".join(
                [
                    path
                    for path in re.findall(r"(?m)^\s*([A-Za-z0-9_-]+):", SPAWN_PROTECTION_CONFIG.read_text(encoding="utf-8"))
                ]
            )
        )
        for forbidden in ("escalat", "kill-count", "kill_count", "killcount", "killstreak", "streak", "stack"):
            self.assertNotIn(forbidden, flat)

        # Every configurable message is present and French.
        messages = config["messages"]
        self.assertGreaterEqual(len(messages), 5)
        for key, value in messages.items():
            text = flatten(value)
            self.assertTrue(text, f"empty SpawnProtection message {key}")
            self.assertTrue(
                any(marker in text for marker in FRENCH_MARKERS),
                f"SpawnProtection message {key} is not French: {value!r}",
            )

        plugins = " ".join(plugin_urls())
        self.assertNotIn("PvPManager", plugins)
        self.assertNotIn("pvpmanager", plugins.lower())
        # SpawnProtection 1.5 has no world filter, so lobby worlds cannot be
        # excluded. Lobby PvP is disabled through Towny world settings instead;
        # the global scope is recorded in the chart README.
        readme = CHART_README.read_text(encoding="utf-8")
        self.assertIn("SpawnProtection", readme)
        self.assertIn("no world filter", readme)

    def test_grave_config_is_owner_private_and_no_teleport(self):
        config = load_yaml_file(GRAVESX_GRAVE)
        grave_root = config["settings"]["default"]["default"]
        self.assertEqual(
            set(grave_root["world"]),
            set(FARM_WORLDS),
            "graves must exist only in farm worlds; lobby keep_inventory also skips them",
        )
        self.assertNotIn("ALL", grave_root["world"])

        grave = grave_root["grave"]
        self.assertEqual(grave["time"], -1, "graves never expire")
        self.assertIs(grave["explode"], False)
        self.assertIs(grave["break"], False, "players cannot break graves")
        drop = grave_root["drop"]
        self.assertIs(drop["piston-extend"], False, "pistons cannot move a grave")
        self.assertIs(drop["auto-loot"]["enabled"], False)
        self.assertIs(drop["auto-loot"]["break"], False)
        self.assertIs(drop["explode"], False, "destroyed graves lose contents, no loot drop")
        self.assertIs(drop["break"], False, "broken graves lose contents, no loot drop")
        self.assertIs(drop["projectile"]["enabled"], False)

        protection = grave_root["protection"]
        self.assertIs(protection["enabled"], True)
        self.assertEqual(protection["time"], -1, "protection never unlocks")
        self.assertIs(protection["open"]["owner"], True)
        self.assertIs(protection["open"]["killer"], False)
        self.assertIs(protection["open"]["other"], False)
        self.assertIs(protection["open"]["missing"]["owner"], True)
        self.assertIs(protection["open"]["missing"]["other"], False)

        self.assertIs(grave_root["teleport"]["enabled"], False)
        placement = grave_root["placement"]
        self.assertIs(placement["safe-location"], True)
        self.assertIs(placement["void"], True)
        self.assertIs(placement["lava-top"], True)
        self.assertIs(placement["lava-smart"], True)

        experience = grave_root["experience"]
        self.assertIs(experience["store-in-grave"], True)
        self.assertEqual(float(experience["store"]), 0.5)

        config_doc = load_yaml_file(GRAVESX_CONFIG)
        self.assertEqual(
            str(config_doc["settings"]["language"]["default"]).strip().upper(),
            "FR-FR",
        )
        french = load_yaml_file(GRAVESX_FR)
        messages = french["message"]
        for key in (
            "looted",
            "experience",
            "empty",
            "death",
            "block",
            "timeout",
            "protection",
            "teleport-disabled",
        ):
            self.assertIn(key, messages)
            self.assertTrue(
                any(marker in flatten(messages[key]) for marker in FRENCH_MARKERS),
                f"GravesX fr-FR message {key} is not French: {messages[key]!r}",
            )

        # Visible in-world grave text is French too.
        hologram = " ".join(grave_root["hologram"]["line"])
        self.assertTrue(
            any(marker in flatten(hologram) for marker in FRENCH_MARKERS),
            f"grave hologram is not French: {hologram!r}",
        )
        compass = str(grave_root["compass"]["name"])
        self.assertTrue(
            any(marker in flatten(compass) for marker in FRENCH_MARKERS),
            f"compass name is not French: {compass!r}",
        )
        obituary = " ".join(
            [str(grave_root["obituary"]["title"])]
            + list(grave_root["obituary"]["line"])
        )
        self.assertTrue(
            any(marker in flatten(obituary) for marker in FRENCH_MARKERS),
            f"obituary is not French: {obituary!r}",
        )

        # No teleport command: teleport.enabled is false above and the
        # `/graves teleport` permission is explicitly denied in LuckPerms.
        grants = luckperms_permissions()
        for role in LUCKPERMS_ROLES:
            self.assertIs(
                grants.get((role, "graves.teleport.command", None)),
                False,
                f"{role} must not use /grave teleport",
            )
            self.assertIs(
                grants.get((role, "graves.teleport.command.others", None)),
                False,
                f"{role} must not teleport to another player's grave",
            )

    def test_lobby_keeps_inventory_and_farm_does_not(self):
        worlds = WORLDS_BOOTSTRAP.read_text(encoding="utf-8")
        keep_true = set()
        keep_false = set()
        for raw in worlds.splitlines():
            line = raw.strip()
            match = re.match(
                r"^/mv\s+gamerule\s+set\s+keep_inventory\s+(true|false)\s+(\S+)\s*$",
                line,
            )
            if not match:
                continue
            value, world = match.groups()
            self.assertNotIn(world, keep_true | keep_false, f"duplicate keep_inventory for {world}")
            (keep_true if value == "true" else keep_false).add(world)
        # The non-playable primary world `world` also gets keep_inventory as
        # defense in depth; all nine playable lobby worlds and the farm keep
        # their exact rules.
        self.assertIn("world", keep_true)
        self.assertEqual(keep_true - {"world"}, set(LOBBY_WORLDS))
        self.assertEqual(keep_false, set(FARM_WORLDS))

        config = load_yaml_file(TOWNY_CONFIG)
        def flag(value):
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() == "true"

        flags = config["default_perm_flags"]
        town_defaults = flags["town"]["default"]
        self.assertFalse(flag(town_defaults["pvp"]))
        self.assertFalse(flag(town_defaults["fire"]))
        self.assertFalse(flag(town_defaults["explosion"]))
        self.assertTrue(flag(town_defaults["mobs"]), "farm towns/plots allow mobs/spawners")

        # Owner-only build/destroy/use: no outsider/ally/nation level gets
        # build, destroy, item_use or switch; resident plots deny other town
        # residents too (the owner and explicit plot-trusted players remain).
        for section in ("resident", "town"):
            block = flags[section]
            for level in ("nation", "ally", "outsider"):
                if level not in block:
                    continue
                for action in ("build", "destroy", "item_use", "switch"):
                    self.assertFalse(
                        flag(block[level][action]),
                        f"default_perm_flags.{section}.{level}.{action} must be false",
                    )
        self.assertFalse(flag(flags["resident"]["town"]["build"]))
        self.assertFalse(flag(flags["resident"]["town"]["destroy"]))
        self.assertFalse(flag(flags["resident"]["town"]["item_use"]))
        self.assertFalse(flag(flags["resident"]["town"]["switch"]))
        self.assertTrue(flag(flags["town"]["resident"]["build"]))
        self.assertTrue(flag(flags["town"]["resident"]["destroy"]))
        self.assertTrue(flag(flags["town"]["resident"]["item_use"]))
        self.assertTrue(flag(flags["town"]["resident"]["switch"]))

        # The owner may toggle PvP on their own farm plot; the same command is
        # denied in every lobby world through LuckPerms contexts.
        grants = luckperms_permissions()
        toggle = "towny.command.plot.toggle.pvp"
        for role in LUCKPERMS_ROLES:
            for world in FARM_WORLDS:
                self.assertIs(
                    grants.get((role, toggle, world)),
                    True,
                    f"{role} must toggle plot PvP in {world}",
                )
            for world in LOBBY_WORLDS:
                self.assertIs(
                    grants.get((role, toggle, world)),
                    False,
                    f"{role} must not toggle plot PvP in lobby world {world}",
                )

    def test_farm_spawn_is_admin_claim(self):
        text = FARM_SPAWN.read_text(encoding="utf-8")
        self.assertIn("never auto-executed", text.lower())
        self.assertIn("in-game", text.lower())
        self.assertIn("admin", text.lower())
        # Run from an in-game admin standing at farm_s1 spawn. Verified
        # TownyAdminCommand.parseAdminNewTownCommand creates the NPC resident
        # only when the sender is a Player and the mayor argument is `npc`.
        self.assertRegex(
            text,
            r"(?m)^\s*/townyadmin\s+town\s+new\s+spawn_ferme\s+npc\s*$",
        )
        # Verified TownyAdminCommand.adminSetPlot claims the chunk selection
        # around the player for the town (town-owned plots, no resident owner).
        self.assertRegex(
            text,
            r"(?m)^\s*/townyadmin\s+set\s+plot\s+spawn_ferme\s+rect\s+\d+\s*$",
        )
        # Spawn plot flags: PvP, fire and explosion off; mobs stay allowed in
        # line with the farm plot defaults.
        for flag in ("pvp", "fire", "explosion"):
            self.assertRegex(
                text,
                rf"(?m)^\s*/plot\s+toggle\s+{flag}\s+off\s*$",
                f"missing spawn plot {flag} off",
            )
        # Outsider build/destroy/use/switch are explicitly denied, while mobs
        # remain on. Towny accepts `itemuse`/`item_use` for /plot set perm.
        for level in ("outsider",):
            for action in ("build", "destroy", "item_use", "switch"):
                self.assertRegex(
                    text,
                    rf"(?m)^\s*/plot\s+set\s+perm\s+{level}\s+{action}\s+off\s*$",
                    f"missing {level} {action} off",
                )
        self.assertRegex(
            text,
            r"(?m)^\s*/plot\s+toggle\s+mobs\s+on\s*$",
        )
        # Verification commands are present for the beta operator.
        self.assertIn("/plot perm", text)
        self.assertIn("/town spawn_ferme", text)
        # SpawnProtection has no world filter: record that global validation
        # instead of inventing a per-world setting.
        self.assertIn("SpawnProtection", text)
        self.assertIn("no world filter", text)

    def test_death_messages_and_config_text_are_french(self):
        spawn = load_yaml_file(SPAWN_PROTECTION_CONFIG)
        for key, value in spawn["messages"].items():
            self.assertTrue(
                any(marker in flatten(value) for marker in FRENCH_MARKERS),
                f"SpawnProtection message {key} is not French: {value!r}",
            )
        french = load_yaml_file(GRAVESX_FR)["message"]
        self.assertTrue(
            any(
                marker in flatten(french["death"])
                for marker in FRENCH_MARKERS
            )
        )
        self.assertTrue(
            any(marker in flatten(french["looted"]) for marker in FRENCH_MARKERS)
        )

        grave_root = load_yaml_file(GRAVESX_GRAVE)["settings"]["default"]["default"]
        infinite = flatten(grave_root["time"]["infinite"])
        self.assertIn("toujours", infinite)
        self.assertNotIn("forever", infinite)
        empty = flatten(grave_root["gui"]["menu"]["list"]["empty"])
        self.assertIn("aucune tombe", empty)
        self.assertNotIn("you don't", empty)
        # Reject English leftovers across player-facing grave config sections.
        english_leftovers = (
            "forever",
            "you don't",
            "you do not",
            "any graves",
            "grave list",
            "obituary",
            "killed by",
            "example item",
            "example lore",
            "return back",
            "toggle protection",
            "open your grave",
            "teleport to this",
        )

        def leaf_strings(node):
            if isinstance(node, dict):
                for value in node.values():
                    yield from leaf_strings(value)
            elif isinstance(node, list):
                for value in node:
                    yield from leaf_strings(value)
            elif isinstance(node, str):
                yield node

        for section in (
            "time",
            "gui",
            "hologram",
            "compass",
            "obituary",
            "head",
            "zombie",
        ):
            for value in leaf_strings(grave_root[section]):
                lowered = flatten(value)
                for banned in english_leftovers:
                    self.assertNotIn(
                        banned,
                        lowered,
                        f"English leftover {banned!r} in grave.yml {section}: {value!r}",
                    )

        # Hardcoded English-only strings must be documented gaps, not ignored.
        readme = CHART_README.read_text(encoding="utf-8")
        lowered = readme.lower()
        self.assertIn("fr-fr", lowered)
        self.assertIn("spawnprotection", lowered)
        self.assertIn("gravesx", lowered)
        self.assertIn("hardcoded", lowered)
        self.assertIn("english", lowered)
        self.assertIn("nocure", lowered)
        # Both plugins' untranslatable gaps are named for Task 7 / beta review.
        self.assertIn("task 7", lowered)
        self.assertRegex(lowered, r"(?s)spawnprotection.{0,4000}hardcoded|hardcoded.{0,4000}spawnprotection")


MINECRAFT_DOCS_PAGE = ROOT / "docs/how-it-works/minecraft.md"
PRIMARY_WORLD_CONFIG = CHART / "config/plugins/Multiverse-Core/config.yml"
DATAPACK_README = DATAPACK / "README.md"


class MinecraftPrimaryWorldTests(unittest.TestCase):
    def test_primary_world_is_not_playable(self):
        # Verified from Multiverse-Core 5.8.3 CoreConfigNodes/CoreConfig:
        # `world.enforce-access` defaults to false, `spawn.first-spawn-override`
        # defaults to false and `spawn.first-spawn-location` defaults to empty.
        # The first-spawn destination accepts a bare world name (WorldDestination
        # is the default destination id `w`).
        config = load_yaml_file(PRIMARY_WORLD_CONFIG)
        self.assertIs(
            config["world"]["enforce-access"],
            True,
            "world.enforce-access must be true or all players can enter any world",
        )
        spawn = config["spawn"]
        self.assertIs(
            spawn["first-spawn-override"],
            True,
            "spawn.first-spawn-override must be true or first join lands in world",
        )
        location = str(spawn["first-spawn-location"]).strip()
        self.assertEqual(location, "community")
        self.assertNotIn("world", location.split(":"))
        self.assertNotEqual(location.removeprefix("w:"), "world")

        grants = luckperms_permissions()
        for role in (*LUCKPERMS_ROLES, "default"):
            self.assertIs(
                grants.get((role, "multiverse.access.world", None)),
                False,
                f"{role} must be explicitly denied multiverse.access.world",
            )
        for (group, node, world), value in grants.items():
            if value and node in ("multiverse.access.world", "multiverse.access.*"):
                self.fail(f"{group} must not be granted {node}")

        # The bootstrap re-asserts the Multiverse config and adds
        # defense-in-depth settings to the non-playable primary world.
        lines = {
            line.strip()
            for line in WORLDS_BOOTSTRAP.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for command in (
            "/mv config enforce-access true",
            "/mv config first-spawn-override true",
            "/mv config first-spawn-location community",
            "/mv modify world set pvp false",
            "/mv modify world set hunger false",
            "/mv modify world set respawn-world community",
            "/mv gamerule set keep_inventory true world",
        ):
            self.assertIn(command, lines, f"worlds.txt lacks {command}")

        for path in (CHART_README, MINECRAFT_DOCS_PAGE):
            lower = flatten(path.read_text(encoding="utf-8"))
            self.assertRegex(
                lower,
                r"non-playable|not playable|datapack host only",
                f"{path.name} must say the primary world is not playable",
            )
            self.assertIn("multiverse.access.world", lower, path.name)
            self.assertRegex(
                lower,
                r"never grant|never .{0,40}grant .{0,40}access|never .{0,60}teleport",
                f"{path.name} must warn the operator never to grant access/teleport there",
            )
            self.assertRegex(
                lower,
                r"worlds\.txt.{0,240}before.{0,80}(whitelist|join)|before.{0,80}(whitelist|join).{0,240}worlds\.txt",
                f"{path.name} must document running worlds.txt before whitelist/join",
            )


class MinecraftChatAndPartyTests(unittest.TestCase):
    PLUGINS_DIR = CHART / "config/plugins"

    def _yaml(self, relative):
        return load_yaml_file(self.PLUGINS_DIR / relative)

    def test_chat_configs_are_in_configmap_and_no_voice_or_client_mod(self):
        data = configmap()["data"]
        paths = (
            "plugins/DonutTeams/config.yml",
            "plugins/DonutTeams/messages.yml",
            "plugins/DonutTeams/menus.yml",
            "plugins/Strings/config.yml",
            "plugins/Strings/messages.yml",
            "plugins/Strings/channels.yml",
            "plugins/Strings/moderation.yml",
            "plugins/Strings/death-messages.yml",
            "plugins/Strings/emojis/emoji-config.yml",
            "plugins/Towny/settings/Channels.yml",
            "plugins/Towny/settings/ChatConfig.yml",
        )
        for path in paths:
            self.assertIn(key_for(path), data, f"ConfigMap lacks {path}")
        plugins = " ".join(plugin_urls()).lower()
        self.assertNotIn("voicechat", plugins)
        self.assertNotIn("simplevoice", plugins)
        channels = self._yaml("Strings/channels.yml")
        for channel in channels["channels"].values():
            self.assertNotIn("resource-pack", json.dumps(channel).lower())
        emoji = self._yaml("Strings/emojis/emoji-config.yml")
        self.assertIs(emoji["resource-pack"], False)
        readme = CHART_README.read_text(encoding="utf-8").lower()
        self.assertIn("no client mod", readme)
        self.assertIn("voice", readme)

    def test_donut_team_is_stripped_to_party_basics(self):
        config = self._yaml("DonutTeams/config.yml")
        self.assertEqual(config["config-version"], 2)
        self.assertIs(config["levels"]["enabled"], False)
        self.assertIs(config["bank"]["enabled"], False)
        self.assertIs(config["chest"]["enabled"], False)
        self.assertIs(config["relations"]["allies"], False)
        self.assertIs(config["relations"]["enemies"], False)
        self.assertIs(config["stats"]["enabled"], False)
        self.assertIs(config["chat"]["enabled"], True)
        self.assertIs(config["chat"]["ally-chat"], False)
        self.assertIs(config["update-check"]["enabled"], False)
        self.assertIs(config["metrics"]["enabled"], False)
        self.assertIs(config["notifications"]["member-online"], False)
        self.assertIs(config["notifications"]["motd-on-join"], False)
        for role in ("officer", "member"):
            perms = config["roles"][role]["permissions"]
            self.assertNotIn("HOME", perms)
            self.assertNotIn("SETHOME", perms)
            self.assertNotIn("BANK_DEPOSIT", perms)
            self.assertNotIn("CHEST", perms)
            self.assertNotIn("RELATIONS", perms)
        self.assertIn("SPEAK", config["roles"]["member"]["permissions"])
        for value in config["sounds"].values():
            self.assertEqual(value, "")
        for path in ("config.yml", "messages.yml", "menus.yml"):
            self.assertIn(
                "plugins/DonutTeams/" + path,
                sorted(
                    str(p.relative_to(CHART / "config")).replace("\\", "/")
                    for p in (CHART / "config").rglob("*")
                    if p.is_file()
                ),
            )

    def test_strings_proximity_default_world_channels_and_moderation(self):
        channels = self._yaml("Strings/channels.yml")
        self.assertIs(channels["mini-message"], True)
        entries = channels["channels"]
        proximity = entries["proximite"]
        self.assertEqual(proximity["type"], "proximity")
        self.assertEqual(proximity["membership"], "default")
        self.assertGreater(int(proximity["distance"]), 0)
        self.assertEqual(set(proximity["worlds"]), set(BETA_WORLDS))
        for flag in ("cooldown", "block-urls", "filter-profanity"):
            self.assertIs(proximity[flag], True)
        for world in BETA_WORLDS:
            world_channel = entries[f"monde_{world}"]
            self.assertEqual(world_channel["type"], "world")
            self.assertEqual(world_channel["worlds"], [world])
            self.assertLess(world_channel["priority"], proximity["priority"])
            for flag in ("cooldown", "block-urls", "filter-profanity"):
                self.assertIs(world_channel[flag], True)
        self.assertEqual(entries["global"]["type"], "stringchannel")
        self.assertLess(entries["global"]["priority"], proximity["priority"])

        moderation = self._yaml("Strings/moderation.yml")
        self.assertRegex(str(moderation["cooldown-time"]), r"^\d+[sm]$")
        self.assertIs(moderation["forbid-repetition"], True)
        self.assertTrue(moderation["url-whitelist"])
        self.assertTrue(moderation["banned-words"])

        config = self._yaml("Strings/config.yml")
        self.assertIn("a rejoint", config["join-message"])
        self.assertIn("a quitté", config["leave-message"])
        self.assertIn("Annonce", config["broadcast-format"])
        self.assertIn("mentionné", config["mention-format"])
        self.assertIs(config["custom-join-leave-message"], True)
        messages = self._yaml("Strings/messages.yml")
        self.assertIn("permission", messages["no-perms"])
        self.assertIn("liens", messages["links-prohibited"])
        self.assertIn("mot interdit", messages["banned-word"])
        self.assertIn("canal", messages["no-perms-channel"])
        self.assertIs(self._yaml("Strings/death-messages.yml")["custom"], False)
        emoji = self._yaml("Strings/emojis/emoji-config.yml")
        self.assertIs(emoji["resource-pack"], False)
        self.assertIn("Menu des émojis", emoji["command-header"])

    def test_townychat_remaps_town_and_nation_chat_without_collisions(self):
        channels = self._yaml("Towny/settings/Channels.yml")["Channels"]
        self.assertEqual(set(channels), {"general", "town", "nation"})

        town = channels["town"]
        nation = channels["nation"]
        self.assertEqual(town["type"], "TOWN")
        self.assertEqual(town["commands"], ["vchat"])
        self.assertEqual(town["permission"], "towny.chat.town")
        self.assertIs(town["focusable"], False)
        self.assertEqual(float(town["range"]), -1)
        self.assertIn("Ville", town["channeltag"])
        self.assertFalse(town.get("default", False))

        self.assertEqual(nation["type"], "NATION")
        self.assertEqual(nation["commands"], ["nchat"])
        self.assertEqual(nation["permission"], "towny.chat.nation")
        self.assertIs(nation["focusable"], False)
        self.assertEqual(float(nation["range"]), -1)
        self.assertIn("Nation", nation["channeltag"])

        # Normal chat must stay in Strings: the one default TownyChat channel
        # is a permission-denied placeholder so login never focuses a player.
        general = channels["general"]
        self.assertIs(general["default"], True)
        self.assertEqual(general["permission"], "towny.chat.general")
        self.assertIs(general["focusable"], False)

        # /tc and /tchat belong to Donut Teams; /ac is its ally-chat alias;
        # /channel and /c belong to Strings and /ch to TownyChat. None of
        # those names may be claimed by a TownyChat channel command.
        commands = {
            str(command).strip().lower()
            for channel in channels.values()
            for command in channel["commands"]
        }
        self.assertTrue(commands.isdisjoint({"tc", "tchat", "ac", "achat", "channel", "ch", "c"}))

        config = self._yaml("Towny/settings/ChatConfig.yml")
        self.assertIs(config["modify_chat"]["enable"], False)
        self.assertIs(config["modify_chat"]["alone_message"], False)
        self.assertIs(config["display_channel_join_message_on_joining_the_server"], False)
        self.assertIs(config["allow_exclamation_point_to_shout"], False)
        self.assertIn("{channelTag}", config["channel_formats"]["town"])
        self.assertIn("{msgcolour}", config["channel_formats"]["town"])
        self.assertIn("{channelTag}", config["channel_formats"]["nation"])

        perms = (CHART / "bootstrap/luckperms.txt").read_text(encoding="utf-8")
        for role in LUCKPERMS_ROLES:
            self.assertIn(f"lp group {role} permission set towny.chat.town true", perms)
            self.assertIn(f"lp group {role} permission set towny.chat.nation true", perms)
            self.assertIn(f"lp group {role} permission set towny.chat.general false", perms)
        self.assertIn("lp group default permission set towny.chat.general false", perms)

        guide = load_yaml_file(CHART / "automation/guide.yml")
        commands_page = next(page for page in guide["pages"] if page["id"] == "commandes")
        lines = _guide_page_text(commands_page)
        self.assertIn("/vchat <message>", lines)
        self.assertIn("/nchat <message>", lines)
        self.assertIn("/c list", lines)
        self.assertNotIn("/channel", lines)

        for path in (CHART_README, MINECRAFT_DOCS_PAGE):
            text = path.read_text(encoding="utf-8")
            lower = text.lower()
            self.assertIn("townychat", lower, path.name)
            self.assertIn("/vchat", text, path.name)
            self.assertIn("/nchat", text, path.name)
            self.assertNotRegex(
                lower,
                r"townychat.{0,120}not installed",
                f"{path.name} must not record TownyChat as uninstalled",
            )

    def test_donut_messages_and_menus_are_french(self):
        messages = self._yaml("DonutTeams/messages.yml")
        self.assertIn("Équipes", messages["prefix"])
        self.assertIn("Accepter", messages["buttons"]["accept-invite"]["label"])
        self.assertIn("équipe", messages["error"]["not-in-team"])
        self.assertIn("Bienvenue", messages["join"]["welcome"])
        self.assertIn("Chat d'équipe", messages["chat"]["enabled"])
        menus = self._yaml("DonutTeams/menus.yml")
        self.assertIn("Équipe", menus["main"]["title"])
        self.assertIn("Membres", menus["main"]["items"]["members"]["name"])
        self.assertIn("Quitter", menus["main"]["items"]["leave"]["name"])
        # Voice proximity requires a client mod and stays out of the stack.
        readme = CHART_README.read_text(encoding="utf-8")
        self.assertIn("Simple Voice Chat", readme)
        self.assertIn("not installed", readme)


class MinecraftDocsTests(unittest.TestCase):
    def test_mailbox_denial_probes_are_load_bearing_beta_gate(self):
        for path in (CHART_README, MINECRAFT_DOCS_PAGE):
            lower = flatten(path.read_text(encoding="utf-8"))
            self.assertIn("load-bearing", lower, path.name)
            self.assertIn("beta gate", lower, path.name)
            self.assertIn("mailboxgui.player.use", lower, path.name)
            self.assertIn("shared", lower, path.name)
            self.assertIn("/mb send package", lower, path.name)
            self.assertIn("/mb open", lower, path.name)
            self.assertIn("/mb register", lower, path.name)
            self.assertIn("blocked-cmds", lower, path.name)

    def test_lobby_strip_copy_is_idempotent_and_probes_are_documented(self):
        for path in (CHART_README, MINECRAFT_DOCS_PAGE, DATAPACK_README):
            text = path.read_text(encoding="utf-8")
            lower = text.lower()
            self.assertNotRegex(lower, r"copied once|copy once|copié une seule fois")
            self.assertRegex(
                lower,
                r"every (?:pod )?start|chaque démarrage|à chaque démarrage",
                f"{path.name} must say the pack is copied on every start",
            )
            self.assertRegex(lower, r"idempotent|idempotente", path.name)

        readme = CHART_README.read_text(encoding="utf-8")
        lower = readme.lower()
        self.assertIn("/datapack list", readme)
        self.assertIn("lobby-strip", readme)
        self.assertIn("HiddenOre", readme)
        self.assertRegex(lower, r"nether.{0,120}end|end.{0,120}nether")

    def test_chart_readme_records_configmap_measurement(self):
        readme = CHART_README.read_text(encoding="utf-8")
        self.assertRegex(
            readme,
            r"(?is)configmap.{0,300}\d+\s+keys.{0,300}\d[\d,]*\s+bytes"
            r"|configmap.{0,300}\d[\d,]*\s+bytes.{0,300}\d+\s+keys",
            "README known facts must record measured ConfigMap key count and bytes",
        )
    def test_access_runbook_matches_role_groups_and_records_staff_rules(self):
        runbook = ROOT / "docs/runbooks/minecraft-access.md"
        self.assertTrue(runbook.is_file(), "docs/runbooks/minecraft-access.md is missing")
        nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
        self.assertIn("runbooks/minecraft-access.md", nav)
        shelf = (ROOT / "docs/runbooks/README.md").read_text(encoding="utf-8")
        self.assertIn("minecraft-access.md", shelf)
        quick = (ROOT / "docs/running-it/README.md").read_text(encoding="utf-8")
        self.assertIn("../runbooks/minecraft-access.md", quick)

        text = runbook.read_text(encoding="utf-8")
        flat = " ".join(text.split())
        map_data = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        roles = map_data["roles"]
        self.assertIn("moderator", roles)
        for role in roles:
            self.assertIn(f"| `{role}` |", text)
        self.assertNotIn("no separate `moderator` group", flat)
        for token in (
            "whitelist add",
            "whitelist remove",
            "parent set",
            "parent remove",
            "two-factor authentication",
            "shared or borrowed account",
            "`OPS`",
            "`env.OPS`",
            "`vsynthese`",
            "kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575",
            "the moderation runbook",
        ):
            self.assertIn(token, flat)
        for path in (CHART_README, MINECRAFT_DOCS_PAGE):
            page = path.read_text(encoding="utf-8")
            self.assertIn("runbooks/minecraft-access.md", page, path.name)

    def test_baseline_page_exists_and_is_in_nav(self):
        self.assertTrue(
            MINECRAFT_DOCS_PAGE.is_file(),
            "docs/how-it-works/minecraft.md is missing",
        )
        nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
        self.assertIn("how-it-works/minecraft.md", nav)

    def test_player_onboarding_page_and_guide_page_state_access_facts(self):
        onboarding = ROOT / "docs/how-it-works/minecraft-onboarding.md"
        self.assertTrue(onboarding.is_file(), "French onboarding page is missing")
        nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
        self.assertIn("how-it-works/minecraft-onboarding.md", nav)
        text = onboarding.read_text(encoding="utf-8")
        for fact in (
            "Minecraft Java 26.3",
            "minecraft.ashuvidz.com",
            "25565",
            "Discord Ashulab",
            "whitelist",
            "Aucun mod n'est requis",
        ):
            self.assertIn(fact, text)

        guide = yaml.safe_load((CHART / "automation/guide.yml").read_text(encoding="utf-8"))
        page = next(page for page in guide["pages"] if page["id"] == "connexion")
        lines = _guide_page_text(page)
        self.assertIn("minecraft.ashuvidz.com", lines)
        self.assertIn("25565", lines)
        self.assertIn("26.3", lines)
        self.assertIn("whitelist", lines)
        self.assertIn("Aucun mod client n'est requis", lines)
        self.assertIn("Discord Ashulab", lines)

    def test_prism_modpack_pack_and_onboarding_buttons(self):
        pack = ROOT / "docs/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack"
        self.assertTrue(pack.is_file(), "Prism modpack archive is missing")
        with zipfile.ZipFile(pack) as archive:
            index = json.loads(archive.read("modrinth.index.json"))
            self.assertEqual(index["formatVersion"], 1)
            self.assertEqual(index["game"], "minecraft")
            self.assertEqual(
                index["dependencies"],
                {"minecraft": "26.3", "fabric-loader": "0.20.1"},
            )
            self.assertEqual(len(index["files"]), 29)
            for entry in index["files"]:
                self.assertTrue(entry["path"].startswith("mods/"))
                self.assertTrue(entry["path"].endswith(".jar"))
                self.assertTrue(entry["downloads"][0].startswith("https://cdn.modrinth.com/"))
                self.assertRegex(entry["hashes"]["sha1"], r"^[0-9a-f]{40}$")
                self.assertRegex(entry["hashes"]["sha512"], r"^[0-9a-f]{128}$")
            names = set(archive.namelist())
            self.assertIn("overrides/servers.dat", names)
            self.assertIn("overrides/config/iris.properties", names)
            self.assertIn(
                "overrides/shaderpacks/ComplementaryReimagined_r5.10.1.zip", names
            )
            options = archive.read("overrides/options.txt").decode("utf-8")
            for setting in (
                "lang:fr_fr",
                "fullscreen:true",
                "overrideWidth:2560",
                "overrideHeight:1440",
            ):
                self.assertIn(setting, options)
            servers = gzip.decompress(archive.read("overrides/servers.dat"))
            self.assertIn(b"minecraft.ashuvidz.com", servers)

        text = (
            ROOT / "docs/how-it-works/minecraft-onboarding.md"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "prismlauncher://import?url=https%3A%2F%2Fdocs.kub.internal%2Fhomelab%2Fdevelop"
            "%2Fassets%2Fminecraft%2Fashulab-26.3-fabric-1.0.0.mrpack",
            text,
        )
        self.assertIn(
            "[Télécharger le modpack (.mrpack)]"
            "(../assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack)",
            text,
        )

    def test_chart_readme_states_beta_gate_no_latest_and_backup_row_order(self):
        readme = CHART_README.read_text(encoding="utf-8")
        lower = readme.lower()
        self.assertRegex(lower, r"replicacount`:?\s*0|replicacount:\s*0")
        self.assertIn("beta gate", lower)
        self.assertRegex(lower, r"no\s+`?latest`?")
        self.assertRegex(
            lower,
            r"(?s)`?minecraft-server-data`? row.{0,400}after first boot.{0,200}claim binds",
            "README must place the backup row after first boot, once the claim binds",
        )
        self.assertIn("router\nforwards `25565/tcp`".replace("\n", " "), lower)
        self.assertIn("direct beta front door", lower)
        self.assertIn("no velocity", lower)
        self.assertIn("minecraft-exposure.md", readme)

    def test_backup_matrix_has_minecraft_row(self):
        backup = yaml.safe_load(
            (ROOT / "cluster/helm/backup/values.yaml").read_text(encoding="utf-8")
        )
        rows = backup["nodes"]["streaming"]["claims"]
        minecraft = [r for r in rows if r["claim"] == "minecraft-server-data"]
        self.assertEqual(len(minecraft), 1)
        row = minecraft[0]
        self.assertEqual(row["namespace"], "minecraft")
        self.assertEqual(row["kind"], "sqlite")
        self.assertEqual(
            row["db"],
            [
                "plugins/DonutTeams/teams.db",
                "plugins/GrimAC/data/history.v1.db",
                "plugins/MailboxGUI/data/data.db",
                "plugins/WorldGuard/cache/profiles.sqlite",
                "plugins/prism/prism.db",
            ],
        )
        backups_doc = (ROOT / "docs/how-it-works/backups.md").read_text(encoding="utf-8")
        self.assertNotIn("| `minecraft-server-data` | `streaming` |", backups_doc)

    def test_exposure_runbook_records_direct_front_door_controls_and_checks(self):
        runbook = ROOT / "docs/runbooks/minecraft-exposure.md"
        self.assertTrue(runbook.is_file(), "exposure runbook is missing")
        nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
        self.assertIn("runbooks/minecraft-exposure.md", nav)
        shelf = (ROOT / "docs/runbooks/README.md").read_text(encoding="utf-8")
        self.assertIn("minecraft-exposure.md", shelf)

        text = runbook.read_text(encoding="utf-8")
        for fact in (
            "25565/TCP",
            "192.168.1.46",
            "Firewall/getPortForwarding",
            "Firewall/getDMZ",
            "ONLINE_MODE",
            "ENABLE_WHITELIST",
            "ENFORCE_WHITELIST",
            "ENABLE_QUERY",
            "enable-query",
            "packet-limiter",
            "Velocity",
            "30575",
            "25575",
            "minecraft.ashuvidz.com",
            "26.3",
            "flood",
            "pending",
        ):
            self.assertIn(fact.replace("query-enable", "enable-query"), text)
        for path in (CHART_README, MINECRAFT_DOCS_PAGE):
            page = path.read_text(encoding="utf-8")
            self.assertIn("minecraft-exposure.md", page)
            lower = page.lower()
            self.assertIn("direct", lower)
            self.assertIn("no velocity", lower)
            self.assertIn("packet-limiter", lower)
            self.assertNotIn("closure rule is not applied", lower)
            self.assertNotIn("rule is not applied", lower)


MODERATION_CONFIG = CHART / "config/plugins/LibertyBans/config.yml"
COMMANDS_CONFIG = CHART / "config/commands.yml"
MODERATION_RUNBOOK = ROOT / "docs/runbooks/minecraft-moderation.md"


class MinecraftHardeningTests(unittest.TestCase):
    def test_paper_global_config_hardens_packets_metadata_and_unsupported_settings(self):
        config = load_yaml_file(CHART / "config/config/paper-global.yml")
        self.assertEqual(config["_version"], 31)
        self.assertIn(key_for("config/paper-global.yml"), configmap()["data"])

        limiter = config["packet-limiter"]
        self.assertEqual(limiter["all-packets"]["action"], "KICK")
        self.assertEqual(limiter["all-packets"]["interval"], 7.0)
        self.assertEqual(limiter["all-packets"]["max-packet-rate"], 500.0)
        overrides = limiter["overrides"]
        self.assertEqual(overrides["minecraft:place_recipe"]["action"], "DROP")
        for packet in ("minecraft:ping_request", "minecraft:status_request"):
            self.assertIn(packet, overrides, f"server-list {packet} has no packet-limiter override")
            limit = overrides[packet]
            self.assertEqual(limit["action"], "DROP")
            self.assertEqual(limit["interval"], 7.0)
            self.assertLessEqual(limit["max-packet-rate"], 5.0)

        proxies = config["proxies"]
        self.assertFalse(proxies["proxy-protocol"])
        self.assertFalse(proxies["velocity"]["enabled"])
        self.assertTrue(proxies["bungee-cord"]["online-mode"])

        unsupported = config["unsupported-settings"]
        for key in (
            "allow-headless-pistons",
            "allow-permanent-block-break-exploits",
            "allow-piston-duplication",
            "allow-unsafe-end-portal-teleportation",
            "skip-tripwire-hook-placement-validation",
            "skip-vanilla-damage-tick-when-shield-blocked",
        ):
            self.assertFalse(unsupported[key], f"unsafe unsupported setting {key} is enabled")
        self.assertTrue(unsupported["perform-username-validation"])
        self.assertTrue(unsupported["update-equipment-on-player-actions"])
        self.assertEqual(unsupported["oversized-item-component-sanitizer"]["dont-sanitize"], [])

        env = env_map()
        self.assertEqual(env["ENABLE_QUERY"], "FALSE")
        self.assertEqual(env["ENABLE_STATUS"], "TRUE")
        self.assertEqual(env["HIDE_ONLINE_PLAYERS"], "TRUE")
        self.assertEqual(env["ENFORCE_SECURE_PROFILE"], "TRUE")
        self.assertEqual(env["ONLINE_MODE"], "TRUE")
        self.assertEqual(env["OPS"], "vsynthese")

    def test_performance_baseline_values_and_watchdog(self):
        values = load_yaml_file(CHART / "values.yaml")
        env = values["env"]
        self.assertEqual(env["VIEW_DISTANCE"], "10")
        self.assertEqual(env["SIMULATION_DISTANCE"], "10")
        self.assertEqual(env["MAX_TICK_TIME"], "60000")

        config = load_yaml_file(CHART / "config/config/paper-world-defaults.yml")
        self.assertEqual(config["collisions"]["max-entity-collisions"], 8)
        spawning = config["entities"]["spawning"]
        self.assertFalse(spawning["alt-item-despawn-rate"]["enabled"])
        self.assertEqual(spawning["spawn-limits"]["monster"], -1)

        readme = CHART_README.read_text(encoding="utf-8")
        self.assertIn("Performance baseline", readme)
        self.assertIn("chunky world", readme)
        self.assertIn("MAX_TICK_TIME: \"60000\"", readme.replace("`", ""))

    def test_paper_world_defaults_enable_anti_xray_and_safe_unsupported_settings(self):
        config = load_yaml_file(CHART / "config/config/paper-world-defaults.yml")
        self.assertEqual(config["_version"], 31)
        self.assertIn(key_for("config/paper-world-defaults.yml"), configmap()["data"])

        anti_xray = config["anticheat"]["anti-xray"]
        self.assertTrue(anti_xray["enabled"])
        self.assertEqual(anti_xray["engine-mode"], 2)
        self.assertEqual(anti_xray["max-block-height"], 64)
        self.assertEqual(anti_xray["update-radius"], 2)
        self.assertFalse(anti_xray["lava-obscures"])
        self.assertFalse(anti_xray["use-permission"])
        hidden = set(anti_xray["hidden-blocks"])
        for block in (
            "air",
            "coal_ore", "deepslate_coal_ore",
            "copper_ore", "deepslate_copper_ore", "raw_copper_block",
            "diamond_ore", "deepslate_diamond_ore",
            "emerald_ore", "deepslate_emerald_ore",
            "gold_ore", "deepslate_gold_ore", "raw_gold_block",
            "iron_ore", "deepslate_iron_ore", "raw_iron_block",
            "lapis_ore", "deepslate_lapis_ore",
            "redstone_ore", "deepslate_redstone_ore",
            "ancient_debris", "nether_gold_ore", "nether_quartz_ore",
        ):
            self.assertIn(block, hidden, f"anti-xray hidden-blocks lacks {block}")
        replacement = set(anti_xray["replacement-blocks"])
        for block in (
            "chest", "trapped_chest", "ender_chest", "barrel",
            "spawner", "trial_spawner", "vault",
            "stone", "deepslate", "oak_planks",
            "amethyst_block", "budding_amethyst", "calcite",
            "smooth_basalt", "tuff", "andesite", "diorite", "granite", "dirt", "gravel",
        ):
            self.assertIn(block, replacement, f"anti-xray replacement-blocks lacks {block}")

        unsupported = config["unsupported-settings"]
        self.assertFalse(unsupported["disable-world-ticking-when-empty"])
        self.assertTrue(unsupported["fix-invulnerable-end-crystal-exploit"])
        self.assertTrue(unsupported["ticking"]["chunks"])
        self.assertTrue(unsupported["ticking"]["block-entities"])

    def test_grimac_is_pinned_with_its_release_and_default_catches_are_documented(self):
        urls = plugin_urls()
        self.assertIn(PINNED_PLUGINS["GrimAC"][1], urls)
        readme = CHART_README.read_text(encoding="utf-8")
        self.assertIn("GrimAC", readme)
        self.assertIn("2.3.75-a5e8a5d", readme)
        self.assertIn("alerts.print-to-console: true", readme)
        self.assertIn("punishments.yml", readme)
        self.assertIn("`[alert]`", readme)
        self.assertIn("`[log]`", readme)
        self.assertIn("without auto-punishing", readme)
        self.assertIn("reach/freecam", readme)

    def test_player_roles_cannot_list_plugins_version_or_hold_op(self):
        grants = luckperms_permissions()
        for role in (*LUCKPERMS_ROLES, "default"):
            for node in ("*", "op", "minecraft.command.op", "luckperms.*"):
                self.assertFalse(
                    grants.get((role, node, None)),
                    f"{role} must not hold {node}",
                )
            for (role_key, node, _context), value in grants.items():
                if role_key == role and value and node.endswith("*"):
                    self.assertIn(
                        node,
                        {"libertybans.*", "prism.*", "towny.wild.*"},
                        f"{role} must not hold wildcard {node}",
                    )
        for role in ("viewer", "vip", "friend", "moderator"):
            for node in (
                "bukkit.command.plugins",
                "bukkit.command.version",
                "bukkit.command.paper",
            ):
                self.assertIs(
                    grants.get((role, node, None)),
                    False,
                    f"{role} must not run /{node.rsplit('.', 1)[-1]}",
                )
        for node in ("bukkit.command.plugins", "bukkit.command.version", "bukkit.command.paper"):
            self.assertIs(grants.get(("default", node, None)), False)

    def test_rcon_exposure_check_is_recorded_and_never_routed(self):
        rendered = render()
        services = {d["metadata"]["name"]: d for d in rendered if d["kind"] == "Service"}
        rcon = services[f"{RELEASE}-rcon"]
        self.assertEqual(rcon["spec"]["type"], "ClusterIP")
        self.assertEqual(rcon["spec"]["ports"][0]["port"], 25575)
        self.assertNotIn("nodePort", rcon["spec"]["ports"][0])
        for doc in rendered:
            if doc["kind"] in ("Ingress", "IngressRoute", "IngressRouteTCP", "IngressRouteUDP"):
                self.assertNotIn(f"{RELEASE}-rcon", json.dumps(doc))
        readme = CHART_README.read_text(encoding="utf-8")
        self.assertIn("getPortForwarding", readme)
        self.assertIn("port-forward svc/minecraft-server-rcon", readme)
        self.assertRegex(readme, r"(?i)no `?30575`? or `?25575`?\s+forward")
        explanation = MINECRAFT_DOCS_PAGE.read_text(encoding="utf-8")
        self.assertIn("30575", explanation)
        self.assertIn("port-forward", explanation)


class MinecraftModerationTests(unittest.TestCase):
    def test_libertybans_config_is_french_and_punishments_use_it(self):
        config = load_yaml_file(MODERATION_CONFIG)
        self.assertEqual(config["lang-file"], "fr")
        self.assertEqual(config["date-formatting"]["timezone"], "Europe/Paris")
        aliases = load_yaml_file(COMMANDS_CONFIG)["aliases"]
        for command in (
            "ban",
            "unban",
            "mute",
            "unmute",
            "warn",
            "unwarn",
            "kick",
            "banlist",
            "mutelist",
            "history",
            "warns",
            "blame",
        ):
            self.assertEqual(
                aliases.get(command),
                [f"libertybans {command} $1-"],
                f"/{command} must route to LibertyBans, not the conflicting vanilla command",
            )
        data = configmap()["data"]
        self.assertIn(key_for("plugins/LibertyBans/config.yml"), data)
        self.assertIn(key_for("commands.yml"), data)

    def test_moderator_is_non_op_and_scoped_to_moderation_and_prism(self):
        grants = luckperms_permissions()
        # Supporting staff must never turn into full server operators.
        self.assertEqual(env_map()["OPS"], "vsynthese")
        self.assertNotIn("moderator", env_map()["OPS"])
        self.assertNotIn("admin", env_map()["OPS"])

        # Regular players cannot punish or change blocks through Prism.
        for role in ("viewer", "vip", "friend"):
            self.assertIs(
                grants.get((role, "libertybans.commands", None)),
                False,
                f"{role} must not use LibertyBans",
            )
            self.assertIs(grants.get((role, "prism.lookup", None)), False)
            self.assertIs(grants.get((role, "prism.modify", None)), False)

        # Moderator: UUID-targeted bans/mutes/warns/kicks, undo, lists, and
        # Prism lookup/rollback, with no IP targeting, silent mode, reload or admin.
        allowed = (
            "libertybans.commands",
            "libertybans.ban.do.target.uuid",
            "libertybans.ban.undo.target.uuid",
            "libertybans.mute.do.target.uuid",
            "libertybans.mute.undo.target.uuid",
            "libertybans.warn.do.target.uuid",
            "libertybans.warn.undo.target.uuid",
            "libertybans.kick.do.target.uuid",
            "libertybans.list.banlist",
            "libertybans.list.mutelist",
            "libertybans.list.history",
            "libertybans.list.warns",
            "libertybans.list.blame",
            "prism.lookup",
            "prism.modify",
        )
        for node in allowed:
            self.assertIs(
                grants.get(("moderator", node, None)),
                True,
                f"moderator lacks {node}",
            )
        for node in (
            "libertybans.*",
            "libertybans.ban.do.target.ip",
            "libertybans.ban.do.target.both",
            "libertybans.ban.do.silent",
            "libertybans.mute.do.target.ip",
            "libertybans.kick.do.target.ip",
            "libertybans.admin.reload",
            "libertybans.admin.restart",
            "libertybans.admin.viewips",
            "prism.*",
            "prism.admin",
        ):
            self.assertFalse(
                grants.get(("moderator", node, None)),
                f"moderator must not receive {node}",
            )
        self.assertIs(grants.get(("admin", "libertybans.*", None)), True)
        self.assertIs(grants.get(("admin", "prism.*", None)), True)

        # The moderator role reaches every playable world but not primary world.
        for world in BETA_WORLDS:
            self.assertIs(
                grants.get(("moderator", f"multiverse.access.{world}", None)),
                True,
                f"moderator must access {world}",
            )
        self.assertIs(
            grants.get(("moderator", "multiverse.access.world", None)),
            False,
        )

    def test_moderation_runbook_is_linked_and_lists_the_workflow(self):
        self.assertTrue(MODERATION_RUNBOOK.is_file(), "moderation runbook is missing")
        text = MODERATION_RUNBOOK.read_text(encoding="utf-8")
        lower = text.lower()
        for token in (
            "libertybans",
            "/helpop",
            "/mute",
            "/ban",
            "appeal",
            "prism",
            "loki",
            "retention",
            "moderator",
            "stringsmoderation",
            "townychat",
            "#signalements-minecraft",
            "pending",
        ):
            self.assertIn(token, lower, f"moderation runbook omits {token}")
        nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
        self.assertIn("runbooks/minecraft-moderation.md", nav)
        explanation = MINECRAFT_DOCS_PAGE.read_text(encoding="utf-8")
        self.assertIn("minecraft-moderation.md", explanation)
        chart_readme = CHART_README.read_text(encoding="utf-8")
        self.assertIn("LibertyBans", chart_readme)
        self.assertIn("minecraft-moderation.md", chart_readme)
        shelf = (ROOT / "docs/runbooks/README.md").read_text(encoding="utf-8")
        self.assertIn("minecraft-moderation.md", shelf)


class MinecraftPrismTests(unittest.TestCase):
    def test_prism_uses_sqlite_on_the_world_claim_and_30_day_retention(self):
        storage = (CHART / "config/plugins/prism/storage.conf").read_text(
            encoding="utf-8"
        )
        self.assertRegex(storage, r"(?m)^primary-storage-type=SQLITE\s*$")
        sqlite_block = storage.split("sqlite {", 1)[1].split("}", 1)[0]
        self.assertRegex(sqlite_block, r'(?m)^\s*path="\."\s*$')
        self.assertRegex(sqlite_block, r"(?m)^\s*database=prism\s*$")

        prism = (CHART / "config/plugins/prism/prism.conf").read_text(
            encoding="utf-8"
        )
        self.assertIn('command="prism purge start before:30d --nodefaults"', prism)
        purge_block = prism.split("purges {", 1)[1].split("\n}", 1)[0]
        self.assertIn("enabled=true", purge_block)
        self.assertNotIn("before:6w", prism)
        for action in (
            "block-break=true",
            "block-place=true",
            "item-insert=true",
            "item-remove=true",
        ):
            self.assertRegex(prism, rf"(?m)^\s*{re.escape(action)}\s*$")

    def test_nbt_api_dependency_is_pinned_for_prism(self):
        self.assertIn("NBTAPI", PINNED_PLUGINS)
        self.assertIn(PINNED_PLUGINS["NBTAPI"][1], plugin_urls())


class MinecraftTickScopeTests(unittest.TestCase):
    def test_tickscope_config_binds_the_pod_network_on_the_scrape_port(self):
        config = load_yaml_file(CHART / "config/plugins/TickScope/config.yml")
        self.assertEqual(config["server-id"], "minecraft-server")
        self.assertEqual(config["bind-address"], "0.0.0.0")
        self.assertEqual(config["port"], 9101)
        self.assertEqual(config["path"], "/metrics")
        # auth-token is empty only while the endpoint has no Service/route and
        # the NetworkPolicy admits the Prometheus server pod alone on 9101.
        self.assertEqual(config["auth-token"], "")
        self.assertFalse(config["per-world"], "no panel reads the per-world series")
        self.assertFalse(
            config["entity-types"]["enabled"],
            "the entity-type breakdown is cardinality no panel reads",
        )

        server = next(
            c for c in pod_spec()["containers"] if c["name"] == "minecraft-server"
        )
        port = next(p for p in server["ports"] if p["name"] == "tickscope")
        self.assertEqual(port["containerPort"], 9101)
        self.assertEqual(port["protocol"], "TCP")

        # The endpoint is pod-only: no Service and no Traefik route carries it.
        for document in render():
            if document["kind"] == "Service":
                ports = [
                    value
                    for p in document["spec"]["ports"]
                    for value in (p.get("port"), p.get("targetPort"))
                ]
                self.assertNotIn(
                    9101,
                    ports,
                    "TickScope is scraped on the pod IP, never through a Service",
                )
            if document["kind"] == "IngressRouteTCP":
                self.assertNotIn("9101", json.dumps(document))

    def test_tickscope_decision_and_metrics_are_documented(self):
        readme = CHART_README.read_text(encoding="utf-8")
        for needle in (
            "TickScope",
            "2.1.1",
            "GPL-3.0-or-later",
            "minecraft-tickscope",
            "mc_tps",
            "mc_tick_duration_seconds",
            "mc_tick_time_seconds_bucket",
            "mc_jvm_memory_used_bytes",
            "9101",
        ):
            self.assertIn(needle, readme, f"README omits {needle}")

        spec = (
            ROOT
            / "docs/superpowers/specs/2026-12-16-minecraft-server-baseline-design.md"
        ).read_text(encoding="utf-8")
        self.assertIn("TickScope", spec)
        self.assertIn("mc_tps", spec)

        conventions = (
            ROOT / "docs/observability-conventions.md"
        ).read_text(encoding="utf-8")
        self.assertIn("minecraft-tickscope", conventions)
        self.assertIn("9101", conventions)



if __name__ == "__main__":
    unittest.main()
