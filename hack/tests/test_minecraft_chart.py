"""The Minecraft chart's rendered contract.

The chart is held at `replicaCount: 0` until the beta gate passes, but the
config delivery layer and every plugin URL are real: a wrong pin or a key that
never reaches the Deployment only shows up on a first boot that costs a world.
These tests render the chart with `helm template`, so a broken template fails
here rather than at ArgoCD sync time.
"""

import pathlib
import re
import subprocess
import unittest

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
}

# Managed paths under the chart's config/ tree that this task must deliver. A
# ConfigMap data key cannot contain `/` (Kubernetes restricts keys to
# alphanumerics, `-`, `_` and `.`), so the template writes each path with `/`
# replaced by `-` and the volume's `items` list restores the directory tree.
MANAGED_PATHS = (
    "plugins/Towny/settings/config.yml",
    "plugins/Towny/settings/townyperms.yml",
    "plugins/SpawnProtection/config.yml",
    "plugins/MailboxGUI/config.yml",
    "plugins/Multiverse-Inventories/groups.yml",
    "plugins/GravesX/config/grave.yml",
    "datapacks/lobby-strip/pack.mcmeta",
    "datapacks/lobby-strip/README.md",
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


def env_map():
    server = next(c for c in pod_spec()["containers"] if c["name"] == "minecraft-server")
    return {item["name"]: item.get("value") for item in server.get("env", [])}


def configmap():
    return next(
        d
        for d in render()
        if d["kind"] == "ConfigMap" and d["metadata"]["name"] == CONFIGMAP_NAME
    )


def key_for(path):
    return path.replace("/", "-")


class MinecraftChartTests(unittest.TestCase):
    def test_default_replicas_stay_zero_until_beta_gate(self):
        self.assertEqual(deployment()["spec"]["replicas"], 0)

    def test_plugins_are_pinned_and_named(self):
        plugins = env_map()["PLUGINS"]
        urls = [url.strip() for url in plugins.split(",") if url.strip()]
        self.assertGreater(len(urls), 0)
        self.assertEqual(len(urls), len(set(urls)), "duplicate plugin URL")

        for url in urls:
            self.assertNotIn("latest", url.lower(), url)
            self.assertTrue(url.startswith("https://"), url)
            self.assertTrue(url.endswith(".jar"), url)

        basenames = {url.rsplit("/", 1)[-1]: url for url in urls}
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

    def test_checksum_rolls_the_pod(self):
        annotations = deployment()["spec"]["template"]["metadata"]["annotations"]
        self.assertRegex(annotations["checksum/config"], r"^[0-9a-f]{64}$")

    def test_no_serviceaccount_token_or_new_secret(self):
        pod = pod_spec()
        self.assertIs(pod["automountServiceAccountToken"], False)
        rendered = render()
        secrets = [d for d in rendered if d["kind"] == "Secret"]
        self.assertEqual(secrets, [])
        service_accounts = [d for d in rendered if d["kind"] == "ServiceAccount"]
        for account in service_accounts:
            self.assertIs(account.get("automountServiceAccountToken"), False)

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
LUCKPERMS_ROLES = ("viewer", "vip", "friend", "admin")


def load_yaml_file(path):
    with path.open(encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    if not isinstance(document, dict):
        raise AssertionError(f"{path} did not parse to a YAML mapping")
    return document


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
            expected = role in ("friend", "admin")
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
                self.assertIn(group, ("friend", "admin"))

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


if __name__ == "__main__":
    unittest.main()
