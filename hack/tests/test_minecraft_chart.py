"""The Minecraft chart's rendered contract.

The chart is held at `replicaCount: 0` until the beta gate passes, but the
config delivery layer and every plugin URL are real: a wrong pin or a key that
never reaches the Deployment only shows up on a first boot that costs a world.
These tests render the chart with `helm template`, so a broken template fails
here rather than at ArgoCD sync time.
"""

import json
import math
import pathlib
import re
import shutil
import subprocess
import tempfile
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
    "WorldEdit": (
        "7.4.6",
        "https://cdn.modrinth.com/data/1u6JkXh5/versions/YFnqiUlL/worldedit-bukkit-7.4.6.jar",
    ),
    "WorldGuard": (
        "7.0.19",
        "https://cdn.modrinth.com/data/DKY9btbd/versions/TtfwTyi6/worldguard-bukkit-7.0.19.jar",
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
    "plugins/Multiverse-NetherPortals/links.yml",
    "plugins/GravesX/config/grave.yml",
    "plugins/NoCure/config.yml",
    "datapacks/lobby-strip/pack.mcmeta",
    "datapacks/lobby-strip/README.md",
    "datapacks/lobby-strip/data/lobby_strip/worldgen/configured_feature/no_op.json",
    "datapacks/lobby-strip/data/minecraft/worldgen/structure_set/villages.json",
    "datapacks/lobby-strip/data/minecraft/worldgen/placed_feature/ore_diamond.json",
    "datapacks/lobby-strip/data/minecraft/worldgen/biome/plains.json",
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
                r"^/mv\s+create\s+(\S+)\s+(normal|nether|end)(?:\s|$)", line
            )
            if match:
                creates[match.group(1)] = match.group(2)
        self.assertEqual(set(creates), set(BETA_WORLDS))
        for world, environment in creates.items():
            expected = {
                "normal": "normal",
                "nether": "nether",
                "end": "end",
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
        plugins = [url.strip() for url in env["PLUGINS"].split(",") if url.strip()]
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
        self.assertEqual(set(aliases), set(BETA_WORLDS))
        french_bases = set(FRENCH_ALIASES.values())
        for world, alias in aliases.items():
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

VANILLA_STRUCTURE_SETS = {
    "ancient_cities",
    "buried_treasures",
    "desert_pyramids",
    "end_cities",
    "igloos",
    "jungle_temples",
    "mineshafts",
    "nether_complexes",
    "nether_fossils",
    "ocean_monuments",
    "ocean_ruins",
    "pillager_outposts",
    "ruined_portals",
    "shipwrecks",
    "strongholds",
    "swamp_huts",
    "trail_ruins",
    "trial_chambers",
    "villages",
    "woodland_mansions",
}

# Tokens from the brief's forbidden list, plus the actual 26.2 IDs they name
# (monster_room is the dungeon feature; monument/mansion are the structures
# inside ocean_monuments/woodland_mansions; zombie_villager is the spawner).
FORBIDDEN_TOKENS = (
    "dungeon",
    "monster_room",
    "village",
    "trial_chambers",
    "mineshaft",
    "stronghold",
    "fortress",
    "bastion",
    "end_city",
    "buried_treasure",
    "shipwreck",
    "ruined_portal",
    "desert_pyramid",
    "jungle_pyramid",
    "swamp_hut",
    "igloo",
    "ocean_monument",
    "monument",
    "woodland_mansion",
    "mansion",
    "ancient_city",
    "pillager_outpost",
    "trail_ruin",
    "ocean_ruin",
    "nether_fossil",
    "zombie_villager",
)

# Natural stone/dirt/clay/gravel/nether-ground terrain generators kept on
# purpose in lobby worlds; everything else in the vanilla 26.2 ore_* set is a
# progression resource and must be neutralised.
NATURAL_TERRAIN_ALLOWLIST = {
    "ore_andesite_lower",
    "ore_andesite_upper",
    "ore_diorite_lower",
    "ore_diorite_upper",
    "ore_granite_lower",
    "ore_granite_upper",
    "ore_dirt",
    "ore_gravel",
    "ore_clay",
    "ore_tuff",
    "ore_blackstone",
    "ore_gravel_nether",
    "ore_magma",
    "ore_soul_sand",
}

VANILLA_ORE_PLACED_FEATURES = NATURAL_TERRAIN_ALLOWLIST | {
    "ore_ancient_debris_large",
    "ore_coal_lower",
    "ore_coal_upper",
    "ore_copper",
    "ore_copper_large",
    "ore_debris_small",
    "ore_diamond",
    "ore_diamond_buried",
    "ore_diamond_large",
    "ore_diamond_medium",
    "ore_emerald",
    "ore_gold",
    "ore_gold_deltas",
    "ore_gold_extra",
    "ore_gold_lower",
    "ore_gold_nether",
    "ore_infested",
    "ore_iron_middle",
    "ore_iron_small",
    "ore_iron_upper",
    "ore_lapis",
    "ore_lapis_buried",
    "ore_quartz_deltas",
    "ore_quartz_nether",
    "ore_redstone",
    "ore_redstone_lower",
}

# Verified from the 26.2 client jar: biomes whose spawners list includes
# minecraft:zombie_villager.
ZOMBIE_VILLAGER_BIOMES = {
    "badlands",
    "bamboo_jungle",
    "beach",
    "birch_forest",
    "cherry_grove",
    "cold_ocean",
    "dark_forest",
    "deep_cold_ocean",
    "deep_frozen_ocean",
    "deep_lukewarm_ocean",
    "deep_ocean",
    "desert",
    "dripstone_caves",
    "eroded_badlands",
    "flower_forest",
    "forest",
    "frozen_ocean",
    "frozen_peaks",
    "frozen_river",
    "grove",
    "ice_spikes",
    "jagged_peaks",
    "jungle",
    "lukewarm_ocean",
    "lush_caves",
    "mangrove_swamp",
    "meadow",
    "ocean",
    "old_growth_birch_forest",
    "old_growth_pine_taiga",
    "old_growth_spruce_taiga",
    "pale_garden",
    "plains",
    "river",
    "savanna",
    "savanna_plateau",
    "snowy_beach",
    "snowy_plains",
    "snowy_slopes",
    "snowy_taiga",
    "sparse_jungle",
    "stony_peaks",
    "stony_shore",
    "sulfur_caves",
    "sunflower_plains",
    "swamp",
    "taiga",
    "warm_ocean",
    "windswept_forest",
    "windswept_gravelly_hills",
    "windswept_hills",
    "windswept_savanna",
    "wooded_badlands",
}


def json_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from json_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from json_strings(value)


class MinecraftLobbyDatapackTests(unittest.TestCase):
    def test_lobby_datapack_is_valid_json_and_has_no_loot_structures(self):
        pack_meta = json.loads(
            (DATAPACK / "pack.mcmeta").read_text(encoding="utf-8")
        )
        pack = pack_meta["pack"]
        # 26.2 data-pack format, as the built-in packs in the 26.2 client jar
        # declare it (version.json data_major 107, data_minor 1).
        self.assertEqual(pack.get("min_format"), [107, 1])
        self.assertEqual(pack.get("max_format"), 107)
        self.assertNotIn("placeholder", pack.get("description", "").lower())

        json_files = sorted(DATAPACK.rglob("*.json"))
        self.assertGreater(len(json_files), 0)
        for path in json_files:
            with self.subTest(path=str(path.relative_to(DATAPACK))):
                data = json.loads(path.read_text(encoding="utf-8"))
                for value in json_strings(data):
                    lowered = value.lower()
                    for token in FORBIDDEN_TOKENS:
                        self.assertNotIn(
                            token,
                            lowered,
                            f"{path} references forbidden {token!r} via {value!r}",
                        )

        structure_sets = sorted(
            (DATAPACK / "data/minecraft/worldgen/structure_set").glob("*.json")
        )
        self.assertEqual(
            {path.stem for path in structure_sets}, VANILLA_STRUCTURE_SETS
        )
        for path in structure_sets:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["structures"], [], path.name)
            self.assertIn("placement", data, path.name)
        # Every village structure set is emptied; the only one in 26.2 is
        # villages, covering all five village biomes.
        villages = json.loads(
            (
                DATAPACK
                / "data/minecraft/worldgen/structure_set/villages.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(villages["structures"], [])

    def test_lobby_datapack_is_copied_to_each_lobby_world(self):
        pod = pod_spec()
        init = next(c for c in pod["initContainers"] if c["name"] == "config-copy")
        script = "\n".join([*init.get("command", []), *init.get("args", [])])
        body = "\n".join(init.get("args", []))
        self.assertRegex(
            script,
            r"(?m)^\s*for\s+world\s+in\s+friends\s+community\s+vip\s*;?\s*do\b",
        )
        self.assertNotIn("farm_s1", script)
        self.assertRegex(script, r"\$world/datapacks/lobby-strip")
        self.assertRegex(script, r"\$world.*datapacks")

        # Execute the rendered init script against throwaway directories with
        # roots redirected and chown stubbed out; it must deliver the datapack
        # to the three lobby worlds only and leave existing world data alone.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            src_root = root / "config-template"
            dst_root = root / "data"
            shutil.copytree(CHART / "config", src_root)
            (dst_root / "farm_s1").mkdir(parents=True)
            sentinel = dst_root / "farm_s1/level.dat"
            sentinel.write_text("existing-world", encoding="utf-8")
            (dst_root / "friends").mkdir(parents=True)
            (dst_root / "friends/level.dat").write_text(
                "existing-friends", encoding="utf-8"
            )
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

            for world in ("friends", "community", "vip"):
                pack_dst = dst_root / world / "datapacks/lobby-strip"
                self.assertEqual(
                    (pack_dst / "pack.mcmeta").read_text(encoding="utf-8"),
                    (DATAPACK / "pack.mcmeta").read_text(encoding="utf-8"),
                )
                self.assertEqual(
                    (
                        pack_dst
                        / "data/minecraft/worldgen/structure_set/villages.json"
                    ).read_text(encoding="utf-8"),
                    (
                        DATAPACK
                        / "data/minecraft/worldgen/structure_set/villages.json"
                    ).read_text(encoding="utf-8"),
                )
            self.assertFalse((dst_root / "farm_s1/datapacks").exists())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing-world")
            self.assertEqual(
                (dst_root / "friends/level.dat").read_text(encoding="utf-8"),
                "existing-friends",
            )
            self.assertFalse(
                (dst_root / "datapacks").exists(),
                "datapack must not be copied to a global /data/datapacks",
            )
            self.assertTrue((dst_root / "plugins/NoCure/config.yml").is_file())

    def test_no_ore_features_remain(self):
        placed_dir = (
            DATAPACK / "data/minecraft/worldgen/placed_feature"
        )
        overrides = {path.stem: path for path in placed_dir.glob("*.json")}
        expected_stripped = VANILLA_ORE_PLACED_FEATURES - NATURAL_TERRAIN_ALLOWLIST
        for name in sorted(expected_stripped):
            with self.subTest(feature=name):
                self.assertIn(name, overrides, f"missing override for {name}")
                data = json.loads(overrides[name].read_text(encoding="utf-8"))
                self.assertEqual(data["feature"], "lobby_strip:no_op")
                self.assertEqual(
                    data["placement"],
                    [{"type": "minecraft:count", "count": 0}],
                )
        for name in sorted(NATURAL_TERRAIN_ALLOWLIST):
            self.assertNotIn(
                name, overrides, f"natural terrain feature must stay: {name}"
            )
        self.assertTrue(
            NATURAL_TERRAIN_ALLOWLIST <= VANILLA_ORE_PLACED_FEATURES
        )

        # No placed/configured feature file in the datapack may reference a
        # vanilla ore feature ID any more.
        for path in sorted(placed_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            for value in json_strings(data):
                self.assertNotRegex(
                    value, r"^minecraft:ore_", f"{path.name} references {value}"
                )
        for path in sorted((DATAPACK / "data").rglob("*.json")):
            if "configured_feature" not in path.parts:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if path.parts[-4] != "lobby_strip":
                self.fail(f"unexpected configured_feature override: {path}")
            for value in json_strings(data):
                self.assertNotRegex(value, r"^minecraft:ore_")
        no_op = json.loads(
            (
                DATAPACK
                / "data/lobby_strip/worldgen/configured_feature/no_op.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            no_op, {"type": "minecraft:no_op", "config": {}}
        )

        # Every natural allowlist entry is documented in the README.
        readme = (DATAPACK / "README.md").read_text(encoding="utf-8").lower()
        for name in sorted(NATURAL_TERRAIN_ALLOWLIST):
            self.assertIn(name, readme, f"README omits allowlist item {name}")

    def test_no_villager_shortcut_remains(self):
        # The pinned villager-block plugin is installed on the server.
        urls = [
            url.strip()
            for url in env_map()["PLUGINS"].split(",")
            if url.strip()
        ]
        self.assertIn(PINNED_PLUGINS["NoCure"][1], urls)

        # NoCure 1.2.1 is global-only and its jar declares exactly these keys:
        # the config must not invent a world filter or spawn toggle. Its cure
        # cancellation is unconditional in every world (curing is blocked in
        # lobby worlds, farm impact documented in the datapack README).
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
        # 1.2.1 hardcodes an English notification line; keep it out of player
        # chat, console logging stays on.
        self.assertIs(notifications["operators"], False)
        self.assertIs(notifications["discordsrv"], False)
        self.assertIsInstance(notifications["cooldown-seconds"], int)

        # Datapack removes the zombie-villager spawn path in every biome that
        # spawns it in vanilla 26.2.
        biomes = sorted(
            (DATAPACK / "data/minecraft/worldgen/biome").glob("*.json")
        )
        overridden = {path.stem for path in biomes}
        self.assertTrue(
            ZOMBIE_VILLAGER_BIOMES <= overridden,
            "missing biome overrides: "
            + repr(sorted(ZOMBIE_VILLAGER_BIOMES - overridden)),
        )
        for path in biomes:
            data = json.loads(path.read_text(encoding="utf-8"))
            for category, entries in data.get("spawners", {}).items():
                self.assertIsInstance(entries, list, path.name)
                for entry in entries:
                    self.assertNotEqual(
                        entry.get("type"),
                        "minecraft:zombie_villager",
                        f"{path.name} still spawns zombie_villager in {category}",
                    )

        # The datapack removes every village structure set (all structure sets
        # are emptied in test_lobby_datapack_is_valid_json... and checked here
        # for the villager path explicitly).
        structure_sets = {
            path.stem: json.loads(path.read_text(encoding="utf-8"))
            for path in (
                DATAPACK / "data/minecraft/worldgen/structure_set"
            ).glob("*.json")
        }
        self.assertIn("villages", structure_sets)
        for name, data in structure_sets.items():
            self.assertEqual(data["structures"], [], name)

        # Global-only NoCure and its farm impact are recorded in the README.
        readme = (DATAPACK / "README.md").read_text(encoding="utf-8")
        for token in ("NoCure", "farm_s1", "guérison", "zombie_villager"):
            self.assertIn(token, readme)


if __name__ == "__main__":
    unittest.main()
