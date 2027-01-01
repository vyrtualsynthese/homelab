"""Agent automation contract for the Minecraft server.

These tests cover the pieces an agent drives live: the RCON protocol client,
the command/bootstrap CLI, and the generated map and in-game guide files. They
use a local fake RCON socket and never touch the cluster.
"""

import json
import os
import pathlib
import re
import socket
import struct
import subprocess
import sys
import threading
import tomllib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
HACK = ROOT / "hack"
CHART = ROOT / "cluster/helm/minecraft/minecraft-server"
if str(HACK) not in sys.path:
    sys.path.insert(0, str(HACK))

import minecraft_automation as automation  # noqa: E402
import minecraft_ops as ops  # noqa: E402
import minecraft_rcon as rcon  # noqa: E402


def pack_packet(request_id, packet_type, body):
    payload = struct.pack("<ii", request_id, packet_type) + body.encode("utf-8") + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


def read_packet(conn):
    raw_len = conn.recv(4)
    if not raw_len:
        return None
    while len(raw_len) < 4:
        raw_len += conn.recv(4 - len(raw_len))
    length = struct.unpack("<i", raw_len)[0]
    data = b""
    while len(data) < length:
        chunk = conn.recv(length - len(data))
        if not chunk:
            break
        data += chunk
    request_id, packet_type = struct.unpack("<ii", data[:8])
    body = data[8:-2].decode("utf-8")
    return request_id, packet_type, body


class FakeRconServer:
    """Minimal RCON server that speaks the same packet shape as Paper."""

    def __init__(
        self,
        password,
        responses,
        auth_fail=False,
        max_connections=1,
        drop_commands=None,
    ):
        self.password = password
        self.responses = responses
        self.auth_fail = auth_fail
        self.max_connections = max_connections
        self.drop_commands = dict(drop_commands or {})
        self.commands = []
        self.attempts = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(max_connections)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.error = None

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.sock.close()
        self.thread.join(timeout=5)
        if self.error:
            raise self.error

    def serve(self):
        try:
            for _ in range(self.max_connections):
                try:
                    conn, _ = self.sock.accept()
                except OSError:
                    break
                with conn:
                    auth = read_packet(conn)
                    if auth is None:
                        continue
                    request_id, packet_type, body = auth
                    if (
                        packet_type != 3
                        or self.auth_fail
                        or body != self.password
                    ):
                        conn.sendall(pack_packet(-1, 2, ""))
                        continue
                    conn.sendall(pack_packet(request_id, 2, ""))
                    request = read_packet(conn)
                    sentinel = read_packet(conn)
                    if request is None or sentinel is None:
                        continue
                    command_id, command_type, command = request
                    sentinel_id, sentinel_type, _ = sentinel
                    if command_type != 2 or sentinel_type != 0:
                        continue
                    self.attempts.append(command)
                    if self.drop_commands.get(command, 0) > 0:
                        # Close without a response, as Paper does after
                        # certain commands (notably `/mv create`).
                        self.drop_commands[command] -= 1
                        continue
                    self.commands.append(command)
                    for chunk in self.responses.get(command, [""]):
                        conn.sendall(pack_packet(command_id, 0, chunk))
                    conn.sendall(pack_packet(sentinel_id, 0, ""))
        except Exception as exc:  # pragma: no cover - surfaced by __exit__
            self.error = exc


class MinecraftRconTests(unittest.TestCase):
    def test_rcon_auth_and_multipacket_command(self):
        responses = {"list": ["Bon", "jour"]}
        with FakeRconServer("secret", responses) as server:
            with rcon.RconClient("127.0.0.1", server.port, "secret", timeout=3) as client:
                result = client.command("list")
            self.assertEqual(result, "Bonjour")
            self.assertEqual(server.commands, ["list"])

    def test_rcon_wrong_password_is_rejected(self):
        with FakeRconServer("secret", {}, auth_fail=True) as server:
            with self.assertRaises(rcon.RconError):
                rcon.RconClient("127.0.0.1", server.port, "wrong", timeout=3).connect()

    def test_rcon_cli_reads_env_and_strips_leading_slash(self):
        with FakeRconServer("secret", {"/say salut": ["ok"], "say salut": ["ok"]}) as server:
            env = dict(os.environ)
            env.update(
                {
                    "MINECRAFT_RCON_HOST": "127.0.0.1",
                    "MINECRAFT_RCON_PORT": str(server.port),
                    "MINECRAFT_RCON_PASSWORD": "secret",
                }
            )
            result = subprocess.run(
                [sys.executable, str(HACK / "minecraft_ops.py"), "rcon", "/say salut"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("ok", result.stdout)
            self.assertIn("say salut", server.commands)

    def test_rcon_cli_requires_password_from_env(self):
        env = {k: v for k, v in os.environ.items() if k != "MINECRAFT_RCON_PASSWORD"}
        result = subprocess.run(
            [sys.executable, str(HACK / "minecraft_ops.py"), "rcon", "list"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MINECRAFT_RCON_PASSWORD", result.stderr)

    def test_bootstrap_uses_a_fresh_connection_per_command(self):
        lines = []
        with FakeRconServer(
            "secret",
            {"say un": ["ok"], "say deux": ["ok"]},
            max_connections=2,
        ) as server:
            sent = ops.run_bootstrap(
                ["say un", "say deux"],
                "127.0.0.1",
                server.port,
                "secret",
                output=lines.append,
            )
            self.assertEqual(sent, 2)
            self.assertEqual(server.commands, ["say un", "say deux"])
        self.assertFalse(any("retrying" in line for line in lines), lines)

    def test_bootstrap_retries_a_closed_connection_once_and_names_it(self):
        lines = []
        with FakeRconServer(
            "secret",
            {"say un": ["ok"], "list": ["ok"]},
            max_connections=3,
            drop_commands={"list": 1},
        ) as server:
            sent = ops.run_bootstrap(
                ["say un", "list"],
                "127.0.0.1",
                server.port,
                "secret",
                output=lines.append,
            )
            self.assertEqual(sent, 2)
            self.assertEqual(server.attempts, ["say un", "list", "list"])
            self.assertEqual(server.commands, ["say un", "list"])
        self.assertTrue(
            any("retrying list" in line and "RCON" in line for line in lines),
            lines,
        )

    def test_bootstrap_cli_survives_one_connection_per_command(self):
        commands = list(ops.bootstrap_commands(CHART))
        with FakeRconServer(
            "secret",
            {},
            max_connections=len(commands),
        ) as server:
            env = dict(os.environ)
            env.update(
                {
                    "MINECRAFT_RCON_HOST": "127.0.0.1",
                    "MINECRAFT_RCON_PORT": str(server.port),
                    "MINECRAFT_RCON_PASSWORD": "secret",
                }
            )
            result = subprocess.run(
                [sys.executable, str(HACK / "minecraft_ops.py"), "bootstrap"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"sent {len(commands)} bootstrap commands", result.stdout)
            self.assertEqual(server.commands, [ops.strip_slash(c) for c in commands])


class MinecraftAutomationRenderTests(unittest.TestCase):
    def test_generated_files_match_render_check(self):
        result = subprocess.run(
            [sys.executable, str(HACK / "minecraft_automation.py"), "check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_season_bump_updates_every_generated_world_config(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        map_doc["season"] = 2
        files = automation.expected_files(map_doc=map_doc)
        joined = "\n".join(files.values())
        self.assertIn("farm_s2", joined)
        self.assertNotIn("farm_s1", joined)
        for path in (
            "bootstrap/worlds.txt",
            "bootstrap/towny-worlds.txt",
            "bootstrap/luckperms.txt",
            "bootstrap/farm-spawn.txt",
            "bootstrap/world-spawns.txt",
            "config/plugins/Multiverse-Inventories/groups.yml",
            "config/plugins/Multiverse-NetherPortals/links.yml",
            "config/plugins/MailboxGUI/config.yml",
            "config/plugins/Multiverse-Portals/portals.yml",
            "config/plugins/GravesX/config/grave.yml",
        ):
            self.assertIn(path, files)
            self.assertIn("farm_s2", files[path], path)
        # HiddenOre still strips ores in the nine lobby worlds only; the new
        # farm season is covered by the global default = false, never listed.
        hidden = tomllib.loads(files["config/plugins/HiddenOre/hiddenore.toml"])
        self.assertEqual(
            set(hidden["ore-removal"]["exceptions"]),
            {
                f"minecraft:{base}{suffix}"
                for base in ("friends", "community", "vip")
                for suffix in ("", "_nether", "_the_end")
            },
        )
        self.assertNotIn("farm_s2", files["config/plugins/HiddenOre/hiddenore.toml"])

    def test_guide_datapack_has_chat_pages_and_trigger(self):
        files = automation.expected_files()
        meta_path = "config/datapacks/guide/pack.mcmeta"
        self.assertIn(meta_path, files)
        pack = json.loads(files[meta_path])["pack"]
        self.assertEqual(pack["min_format"], [121, 0])
        self.assertEqual(pack["max_format"], 121)

        load_tag = json.loads(files["config/datapacks/guide/data/minecraft/tags/function/load.json"])
        tick_tag = json.loads(files["config/datapacks/guide/data/minecraft/tags/function/tick.json"])
        self.assertEqual(load_tag["values"], ["ashulab:load"])
        self.assertEqual(tick_tag["values"], ["ashulab:tick"])

        load = files["config/datapacks/guide/data/ashulab/function/load.mcfunction"]
        tick = files["config/datapacks/guide/data/ashulab/function/tick.mcfunction"]
        menu = files["config/datapacks/guide/data/ashulab/function/menu.mcfunction"]
        self.assertIn("scoreboard objectives add aide trigger", load)
        self.assertIn("scoreboard players enable @a aide", tick)
        self.assertIn("ashulab:join", tick)
        self.assertIn("ashulab:menu", tick)
        self.assertIn("tellraw @s", menu)
        self.assertIn(
            '"click_event":{"action":"run_command","command":"/trigger aide set 2"}',
            menu,
        )
        self.assertIn(
            '"hover_event":{"action":"show_text","value":"Ouvrir cette page"}',
            menu,
        )
        self.assertIn("/trigger aide set", menu)
        self.assertIn("Règles", menu)
        for marker in ("Bienvenue", "Aide"):
            self.assertRegex(menu + files["config/datapacks/guide/data/ashulab/function/join.mcfunction"], marker)
        for path, content in files.items():
            if path.startswith("config/datapacks/guide/") and path.endswith(".mcfunction"):
                for old_key in ("clickEvent", "hoverEvent", "contents"):
                    self.assertNotIn(old_key, content, path)

    def test_guide_premiers_pas_and_player_commands(self):
        files = automation.expected_files()
        fn_root = "config/datapacks/guide/data/ashulab/function"
        self.assertIn(f"{fn_root}/page_premiers_pas.mcfunction", files)
        menu = files[f"{fn_root}/menu.mcfunction"]
        self.assertLess(menu.index("Premiers pas"), menu.index("Connexion"))
        pages = "\n".join(
            content
            for path, content in files.items()
            if path.startswith(fn_root + "/page_") and path.endswith(".mcfunction")
        )
        for command in (
            "/trigger aide",
            "/mvtp farm_s1",
            "/mvtp community",
            "/town new",
            "/plot claim",
            "/mb send package",
            "/mb open",
            "/helpop",
        ):
            self.assertIn(command, pages, command)
        join = files[f"{fn_root}/join.mcfunction"]
        self.assertIn("Premiers pas", join)
        self.assertIn("/trigger aide", join)
        premiers = files[f"{fn_root}/page_premiers_pas.mcfunction"]
        self.assertIn('"action":"suggest_command"', premiers)
        self.assertNotIn("clickEvent", premiers)

    def test_guide_command_line_suggests_a_command_instead_of_running_it(self):
        guide_doc = {
            "welcome": "Bienvenue !",
            "pages": [
                {"id": "menu", "title": "Aide"},
                {
                    "id": "voyage",
                    "title": "Voyage",
                    "lines": [
                        {"text": "Aller à la ferme : /mvtp farm_s1", "command": "/mvtp farm_s1"}
                    ],
                },
            ],
        }
        files = automation.expected_files(
            map_doc=yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8")),
            guide_doc=guide_doc,
        )
        page = files["config/datapacks/guide/data/ashulab/function/page_voyage.mcfunction"]
        line = next(row for row in page.splitlines() if "Aller à la ferme" in row)
        self.assertIn('"action":"suggest_command"', line)
        self.assertIn('"command":"/mvtp farm_s1"', line)
        self.assertNotIn("run_command", line)

    def test_guide_signs_are_generated_from_configured_positions(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        guide_doc = yaml.safe_load((CHART / "automation/guide.yml").read_text(encoding="utf-8"))
        guide_doc["signs"] = [
            {
                "world": "community",
                "x": 12,
                "y": 64,
                "z": -3,
                "rotation": 4,
                "lines": ["Ashulab", "Aide en jeu", "/trigger aide", ""],
            }
        ]
        files = automation.expected_files(map_doc=map_doc, guide_doc=guide_doc)
        signs = files["bootstrap/docs-signs.txt"]
        command = next(line for line in signs.splitlines() if " oak_sign[" in line)
        self.assertTrue(
            command.startswith(
                "/execute in minecraft:community run setblock 12 64 -3 "
                "oak_sign[rotation=4]{front_text:{messages:["
            ),
            command,
        )
        for expected in ("Ashulab", "Aide en jeu", "/trigger aide"):
            self.assertIn("{text:" + repr(expected).replace('"', "'") + "}", command, command)
        self.assertIn(
            "messages:[{text:'Ashulab'},{text:'Aide en jeu'},{text:'/trigger aide'},{text:''}]",
            command,
        )
        self.assertNotIn('"text"', command)

        # The checked-in guide ships RCON-safe signs and lectern books.
        checked_in = automation.expected_files()["bootstrap/docs-signs.txt"]
        self.assertTrue(
            any("run setblock" in line and "oak_sign[" in line for line in checked_in.splitlines())
        )
        self.assertTrue(
            any("run setblock" in line and "minecraft:lectern[" in line for line in checked_in.splitlines())
        )
        self.assertFalse(
            any(line.startswith("/setblock ") for line in checked_in.splitlines())
        )
        self.assertIn(
            'data modify block -2 72 4 Book.components."minecraft:written_book_content".pages append value',
            checked_in,
        )

    def test_spawn_hub_and_portals_are_generated_and_rcon_safe(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        spawn = map_doc["spawn"]
        self.assertEqual(spawn["world"], "community")
        files = automation.expected_files()
        blueprint = files["bootstrap/spawn.txt"]
        self.assertGreaterEqual(spawn["radius"], 24)
        # The hub is an organically shaped headland: solid ground below, grass
        # terraces and a sand shore above the water, with no square slab left.
        self.assertNotIn(
            "/execute in minecraft:community run fill -16 60 -16 16 70 16 minecraft:stone",
            blueprint,
        )
        for material in (
            "minecraft:stone",
            "minecraft:dirt",
            "minecraft:grass_block",
            "minecraft:sand",
        ):
            self.assertIn(material, blueprint)
        # The community Nether and End portals remain, and the three
        # Multiverse-Portals destinations have physical frames in the court.
        self.assertIn("minecraft:nether_portal", blueprint)
        self.assertIn("minecraft:end_portal", blueprint)
        for portal in spawn["portals"]:
            x1, y1, z1, x2, y2, z2 = (
                int(portal[key]) for key in ("x1", "y1", "z1", "x2", "y2", "z2")
            )
            self.assertEqual(z1, z2, portal)
            outer = (
                f"/execute in minecraft:community run fill "
                f"{x1 - 1} {y1 - 1} {z1} {x2 + 1} {y2 + 1} {z2} "
                f"{portal.get('frame', 'minecraft:obsidian')}"
            )
            inner = (
                f"/execute in minecraft:community run fill "
                f"{x1} {y1} {z1} {x2} {y2} {z2} "
                f"{portal.get('portal', 'minecraft:nether_portal')}[axis=x]"
            )
            self.assertIn(outer, blueprint)
            self.assertIn(inner, blueprint)
        self.assertIn("/mv setspawn community:0.5,72,0.5,0,0", blueprint)
        for line in blueprint.splitlines():
            if not line or line.startswith("#") or line.startswith("/mv setspawn "):
                continue
            self.assertTrue(
                line.startswith("/execute in minecraft:community run "), line
            )
        commands = list(ops.spawn_commands(CHART))
        self.assertTrue(commands[0].startswith("execute in minecraft:community run forceload add "))
        self.assertIn("save-all flush", commands)
        self.assertTrue(
            any(
                c.startswith("execute in minecraft:community run forceload remove ")
                for c in commands
            )
        )
        for world in ("friends", "vip", "farm_s1"):
            self.assertTrue(
                any(c.startswith(f"execute in minecraft:{world} run forceload add ") for c in commands),
                world,
            )
            self.assertTrue(
                any(c.startswith(f"execute in minecraft:{world} run forceload remove ") for c in commands),
                world,
            )

    def test_spawn_terrain_has_no_step_over_one_block_and_no_portal_walls(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        spawn = map_doc["spawn"]
        self.assertIn("shore_edge_heights", spawn)
        self.assertNotIn("wall_z", spawn["portal_court"])
        self.assertNotIn("wall_top", spawn["portal_court"])
        files = automation.expected_files()
        terrain_blocks = {
            "minecraft:stone",
            "minecraft:dirt",
            "minecraft:grass_block",
            "minecraft:sand",
            "minecraft:gravel",
            "minecraft:stone_bricks",
            "minecraft:red_sand",
            "minecraft:terracotta",
        }
        pattern = re.compile(
            r"^/execute in minecraft:([a-z0-9_]+) run fill "
            r"(-?\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+) "
            r"(minecraft:[a-z0-9_]+)(?:\[[^\]]*\])?$"
        )
        heights = {}
        for name in ("bootstrap/spawn.txt", "bootstrap/world-spawns.txt"):
            for line in files[name].splitlines():
                match = pattern.match(line.strip())
                if not match:
                    continue
                world, x1, y1, z1, x2, y2, z2, block = match.groups()
                if block not in terrain_blocks:
                    continue
                x1, x2 = sorted((int(x1), int(x2)))
                y1, y2 = sorted((int(y1), int(y2)))
                z1, z2 = sorted((int(z1), int(z2)))
                columns = heights.setdefault(world, {})
                for wx in range(x1, x2 + 1):
                    for wz in range(z1, z2 + 1):
                        columns[(wx, wz)] = max(columns.get((wx, wz), -999), y2)
        self.assertEqual(
            set(heights), {"community", "friends", "vip", "farm_s1"}
        )
        for world, columns in heights.items():
            for (wx, wz), top in columns.items():
                for dx, dz in ((1, 0), (0, 1), (1, 1), (1, -1)):
                    neighbour = columns.get((wx + dx, wz + dz))
                    if neighbour is not None:
                        self.assertLessEqual(
                            abs(top - neighbour),
                            1,
                            f"{world} ({wx},{wz}) {top} -> ({wx + dx},{wz + dz}) {neighbour}",
                        )
        # No back wall behind the three community portals or the hub return portals.
        blueprint = files["bootstrap/spawn.txt"]
        self.assertNotIn("fill -15 71 -16 15 76 -16", blueprint)
        hubs_blueprint = files["bootstrap/world-spawns.txt"]
        for key, hub in map_doc["world_spawns"].items():
            world = "farm_s1" if key == "farm" else key
            x, y, z = int(hub["x"]), int(hub["y"]), int(hub["z"])
            self.assertNotIn(
                f"/execute in minecraft:{world} run fill {x - 5} {y} {z + 9} "
                f"{x + 5} {y + 5} {z + 9} minecraft:stone_bricks",
                hubs_blueprint,
            )

    def _expected_portals(self, map_doc):
        spawn = map_doc["spawn"]
        portals = []
        for portal in spawn["portals"]:
            portals.append(
                {
                    **portal,
                    "world": spawn["world"],
                    "destination": "farm_s1"
                    if portal["target"] == "farm"
                    else portal["target"],
                }
            )
        for key, hub in map_doc["world_spawns"].items():
            world = "farm_s1" if key == "farm" else key
            x, y, z = int(hub["x"]), int(hub["y"]), int(hub["z"])
            target = hub["return_portal"]["target"]
            portals.append(
                {
                    "id": hub["return_portal"]["id"],
                    "target": target,
                    "destination": "farm_s1" if target == "farm" else target,
                    "world": world,
                    "x1": x - 1,
                    "y1": y + 1,
                    "z1": z + 8,
                    "x2": x + 1,
                    "y2": y + 3,
                    "z2": z + 8,
                }
            )
        return portals

    def test_world_spawns_are_generated_for_every_playable_overworld(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        hubs = map_doc["world_spawns"]
        self.assertEqual(set(hubs), {"friends", "vip", "farm"})
        files = automation.expected_files()
        blueprint = files["bootstrap/world-spawns.txt"]
        expected_worlds = set()
        for key, hub in hubs.items():
            world = "farm_s1" if key == "farm" else key
            expected_worlds.add(world)
            x, y, z = int(hub["x"]), int(hub["y"]), int(hub["z"])
            self.assertIn(
                f"/mv setspawn {world}:{x + 0.5:g},{y + 1},{z + 0.5:g},0,0",
                blueprint,
            )
            portal = {
                "x1": x - 1,
                "y1": y + 1,
                "z1": z + 8,
                "x2": x + 1,
                "y2": y + 3,
                "z2": z + 8,
                "frame": "minecraft:obsidian",
                "portal": "minecraft:nether_portal",
            }
            for line in (
                f"/execute in minecraft:{world} run fill {x - 2} {y} {z + 8} "
                f"{x + 2} {y + 4} {z + 8} minecraft:obsidian",
                f"/execute in minecraft:{world} run fill {x - 1} {y + 1} {z + 8} "
                f"{x + 1} {y + 3} {z + 8} minecraft:nether_portal[axis=x]",
            ):
                self.assertIn(line, blueprint)
        for line in blueprint.splitlines():
            if not line or line.startswith("#") or line.startswith("/mv setspawn "):
                continue
            self.assertRegex(line, r"^/execute in minecraft:(friends|vip|farm_s1) run ")
        worlds_in_commands = {
            line.split(" minecraft:", 1)[1].split(" ", 1)[0]
            for line in blueprint.splitlines()
            if line.startswith("/execute in minecraft:")
        }
        self.assertEqual(worlds_in_commands, expected_worlds)

    def test_multiverse_portals_are_generated_from_every_spawn_hub(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        spawn = map_doc["spawn"]
        files = automation.expected_files()
        portal_path = "config/plugins/Multiverse-Portals/portals.yml"
        self.assertIn(portal_path, files)
        config = yaml.safe_load(files[portal_path])
        portals = config["portals"]
        expected_portals = self._expected_portals(map_doc)
        self.assertEqual(list(portals), [portal["id"] for portal in expected_portals])
        roles = list(map_doc["roles"])
        lobby_access = {
            lobby["id"]: set(lobby["access"]) for lobby in map_doc["lobbies"]
        }
        commands = set(ops.bootstrap_commands(CHART))

        def access_for(world):
            base = world.removesuffix("_nether").removesuffix("_the_end")
            if base.startswith("farm_"):
                return set(roles)
            return set(lobby_access.get(base, set()))

        for portal in expected_portals:
            entry = portals[portal["id"]]
            x1, y1, z1, x2, y2, z2 = (
                int(portal[key]) for key in ("x1", "y1", "z1", "x2", "y2", "z2")
            )
            self.assertEqual(entry["action"]["type"], "multiverse-destination")
            self.assertEqual(entry["action"]["value"], f"w:{portal['destination']}")
            self.assertEqual(
                entry["location"],
                f"{portal['world']}:{x1}.0,{y1}.0,{z1}.0:{x2}.0,{y2}.0,{z2}.0",
            )
            self.assertTrue(entry["check-destination-safety"])
            self.assertEqual(entry["entry-fee"]["price"], 0.0)
            node = f"multiverse.portal.access.{portal['id']}"
            allowed = access_for(portal["world"]) & access_for(portal["destination"])
            for role in roles:
                expected = "true" if role in allowed else "false"
                self.assertIn(
                    f"lp group {role} permission set {node} {expected}", commands
                )
            self.assertIn(f"lp group default permission set {node} false", commands)
        self.assertFalse(any("multiverse.portal.access.*" in c for c in commands))

    def test_spawn_region_is_protected_for_every_spawn_world(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        spawn = map_doc["spawn"]
        files = automation.expected_files()
        hubs = map_doc["world_spawns"]
        expected = [
            (
                spawn["world"],
                int(spawn["x"]),
                int(spawn["z"]),
                int(spawn["protection_radius"]),
            )
        ]
        for key, hub in hubs.items():
            world = "farm_s1" if key == "farm" else key
            expected.append(
                (
                    world,
                    int(hub["x"]),
                    int(hub["z"]),
                    int(hub["protection_radius"]),
                )
            )
        for world, cx, cz, radius in expected:
            path = f"config/plugins/WorldGuard/worlds/{world}/regions.yml"
            self.assertIn(path, files, path)
            data = yaml.safe_load(files[path])
            region = data["regions"]["spawn"]
            self.assertGreaterEqual(radius, int(spawn["radius"]) if world == spawn["world"] else 16)
            self.assertEqual(region["type"], "cuboid")
            self.assertEqual(
                region["min"], {"x": cx - radius, "y": -64, "z": cz - radius}
            )
            self.assertEqual(
                region["max"], {"x": cx + radius, "y": 320, "z": cz + radius}
            )
            flags = region["flags"]
            for key, value in {
                "build": "deny",
                "block-break": "deny",
                "block-place": "deny",
                "use": "allow",
                "chest-access": "deny",
                "pvp": "deny",
                "invincible": "allow",
                "mob-spawning": "deny",
                "tnt": "deny",
                "creeper-explosion": "deny",
                "other-explosion": "deny",
                "fire-spread": "deny",
                "lava-fire": "deny",
                "pistons": "deny",
            }.items():
                self.assertEqual(flags.get(key), value, f"{world}:{key}")
            self.assertFalse(region.get("owners"))
            self.assertFalse(region.get("members"))
            if world == "farm_s1":
                self.assertIn("__global__", data["regions"], "farm mailbox filter")
                self.assertEqual(
                    set(data["regions"]["__global__"]["flags"]["blocked-cmds"]),
                    set(automation.BLOCKED_MAILBOX_COMMANDS.split(",")),
                )

    def test_guide_links_must_use_https(self):
        map_doc = yaml.safe_load((CHART / "automation/map.yml").read_text(encoding="utf-8"))
        guide_doc = yaml.safe_load((CHART / "automation/guide.yml").read_text(encoding="utf-8"))
        guide_doc["pages"][1]["lines"].append(
            {"text": "Lien non sécurisé", "url": "http://example.com/minecraft/"}
        )
        with self.assertRaises(ValueError):
            automation.expected_files(map_doc=map_doc, guide_doc=guide_doc)

    def test_spawn_command_failure_still_releases_the_force_load(self):
        commands = list(ops.spawn_commands(CHART))
        failing = ops.strip_slash(commands[3])
        cleanup_save = ops.strip_slash(commands[-2])
        cleanup_unload = ops.strip_slash(commands[-1])
        with FakeRconServer(
            "secret",
            {},
            max_connections=len(commands) + 10,
            drop_commands={failing: 2},
        ) as server:
            env = dict(os.environ)
            env.update(
                {
                    "MINECRAFT_RCON_HOST": "127.0.0.1",
                    "MINECRAFT_RCON_PORT": str(server.port),
                    "MINECRAFT_RCON_PASSWORD": "secret",
                }
            )
            result = subprocess.run(
                [sys.executable, str(HACK / "minecraft_ops.py"), "spawn"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(cleanup_save, server.commands)
            self.assertIn(cleanup_unload, server.commands)

    def test_bootstrap_plan_creates_groups_before_permissions_and_skips_player_town(self):
        commands = list(ops.bootstrap_commands(CHART))
        self.assertGreater(len(commands), 100)
        first_create_group = commands.index("lp creategroup viewer")
        first_permission = next(
            index
            for index, command in enumerate(commands)
            if command.startswith("lp group viewer permission set")
        )
        self.assertLess(first_create_group, first_permission)
        self.assertIn("/mv create community normal --no-structures", commands)
        # Multiverse-Core 5.8.3 rejects `end`; its environment token is THE_END.
        self.assertIn("/mv create friends_the_end THE_END --no-structures", commands)
        self.assertIn("/mv create farm_s1_the_end THE_END", commands)
        self.assertFalse(any(command.endswith(" end --no-structures") for command in commands))
        self.assertFalse(any("townyadmin" in command for command in commands))
        self.assertEqual(commands[0], "/mv config enforce-access true")
        # A fresh server creates community first; setting the first-spawn
        # destination before the create makes the first pass report that the
        # world does not exist.
        community_create = commands.index("/mv create community normal --no-structures")
        first_spawn = commands.index("/mv config first-spawn-location community")
        self.assertGreater(first_spawn, community_create)

    def test_bootstrap_playable_roles_can_travel_between_lobby_and_farm(self):
        commands = list(ops.bootstrap_commands(CHART))
        for group in ("viewer", "vip", "friend", "moderator", "admin"):
            for node in (
                "multiverse.teleport.self.w",
                "multiverse.teleport.self.w.community",
                "multiverse.teleport.self.w.farm_s1",
            ):
                self.assertIn(
                    f"lp group {group} permission set {node} true",
                    commands,
                    group,
                )
            self.assertIn(
                f"lp group {group} permission set multiverse.access.world false",
                commands,
                group,
            )
        for command in commands:
            self.assertNotIn("multiverse.access.world true", command)
            self.assertNotIn("multiverse.teleport.self.w.world true", command)
            self.assertNotRegex(command, r"multiverse\.[^\s]*\*")

    def test_bootstrap_dry_run_needs_no_credentials(self):
        env = {k: v for k, v in os.environ.items() if k != "MINECRAFT_RCON_PASSWORD"}
        result = subprocess.run(
            [sys.executable, str(HACK / "minecraft_ops.py"), "bootstrap", "--dry-run"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lp creategroup viewer", result.stdout)
        self.assertIn("/mv create friends normal --no-structures", result.stdout)


if __name__ == "__main__":
    unittest.main()
