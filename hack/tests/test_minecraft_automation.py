"""Agent automation contract for the Minecraft server.

These tests cover the pieces an agent drives live: the RCON protocol client,
the command/bootstrap CLI, and the generated map and in-game guide files. They
use a local fake RCON socket and never touch the cluster.
"""

import json
import os
import pathlib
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
            "config/plugins/Multiverse-Inventories/groups.yml",
            "config/plugins/Multiverse-NetherPortals/links.yml",
            "config/plugins/MailboxGUI/config.yml",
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
            self.assertIn(json.dumps(expected, ensure_ascii=False), command)
        for line in command.split("},{")[:1]:
            self.assertIn('"text"', line)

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
        self.assertIn(
            "/execute in minecraft:community run fill -16 60 -16 16 70 16 minecraft:stone",
            blueprint,
        )
        self.assertIn(
            "/execute in minecraft:community run fill 10 72 0 11 74 0 minecraft:nether_portal",
            blueprint,
        )
        self.assertIn(
            "/execute in minecraft:community run fill -12 71 -1 -10 71 1 minecraft:end_portal",
            blueprint,
        )
        self.assertIn("/mv setspawn community:0.5,72,0.5,0,0", blueprint)
        self.assertFalse(
            any(line.startswith("/setblock ") for line in blueprint.splitlines())
        )
        commands = list(ops.spawn_commands(CHART))
        self.assertTrue(commands[0].startswith("execute in minecraft:community run forceload add "))
        self.assertIn("save-all flush", commands)
        self.assertTrue(commands[-1].startswith("execute in minecraft:community run forceload remove "))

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
