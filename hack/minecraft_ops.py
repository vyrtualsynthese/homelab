"""Operator and agent CLI for the Minecraft server.

Usage:
  python3 hack/minecraft_ops.py rcon "say bonjour"
  python3 hack/minecraft_ops.py bootstrap [--dry-run]
  python3 hack/minecraft_ops.py spawn [--dry-run]

Connection settings come from the environment, never from arguments:
  MINECRAFT_RCON_HOST      default 127.0.0.1 (a kubectl port-forward)
  MINECRAFT_RCON_PORT      default 25575 (the cluster-only RCON Service)
  MINECRAFT_RCON_PASSWORD  required; matches Secret minecraft-rcon key password

Start the port-forward in an admin session first:
  kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575

`bootstrap` applies the generated RCON-safe lists (worlds, Towny worlds,
LuckPerms groups and permissions). `spawn` builds the community spawn hub from
`bootstrap/spawn.txt` and `bootstrap/docs-signs.txt` after force-loading the
area, saves, and releases the force-load. `bootstrap/farm-spawn.txt` stays
player-run because Towny's NPC-mayor town needs a player sender.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from collections.abc import Iterator, Mapping

import yaml

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from minecraft_rcon import RconClient, RconError  # noqa: E402

ROOT = HERE.parent
CHART = ROOT / "cluster/helm/minecraft/minecraft-server"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 25575


def strip_slash(command: str) -> str:
    command = command.strip()
    return command[1:] if command.startswith("/") else command


def command_lines(path: pathlib.Path) -> Iterator[str]:
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        yield line


def roles_from_map(chart: pathlib.Path = CHART) -> list[str]:
    data = yaml.safe_load((chart / "automation/map.yml").read_text(encoding="utf-8"))
    return [str(role) for role in (data.get("roles") or [])]


def bootstrap_commands(chart: pathlib.Path = CHART) -> Iterator[str]:
    """The RCON-safe bootstrap in order; the player-run list is excluded."""
    yield from command_lines(chart / "bootstrap/worlds.txt")
    yield from command_lines(chart / "bootstrap/towny-worlds.txt")
    for role in roles_from_map(chart):
        yield f"lp creategroup {role}"
    yield from command_lines(chart / "bootstrap/luckperms.txt")


def spawn_areas(chart: pathlib.Path = CHART) -> list[tuple[str, int, int, int]]:
    """Every force-loaded spawn area: community plus each return-spawn hub."""
    data = yaml.safe_load((chart / "automation/map.yml").read_text(encoding="utf-8"))
    spawn = data["spawn"]
    season = int(data.get("season", 1))
    farm_base = f"farm_s{season}"
    areas = [
        (
            str(spawn["world"]),
            int(spawn["x"]),
            int(spawn["z"]),
            int(spawn["radius"]),
        )
    ]
    for key, hub in (data.get("world_spawns") or {}).items():
        world = farm_base if str(key) == "farm" else str(key)
        areas.append(
            (
                world,
                int(hub["x"]),
                int(hub["z"]),
                int(hub["radius"]),
            )
        )
    return areas


def spawn_commands(chart: pathlib.Path = CHART) -> Iterator[str]:
    """Build every spawn hub, signs/lecterns, save, then stop force-loading."""
    areas = spawn_areas(chart)
    for world, x, z, radius in areas:
        prefix = f"execute in minecraft:{world} run "
        x1, x2, z1, z2 = x - radius, x + radius, z - radius, z + radius
        yield f"{prefix}forceload add {x1} {z1} {x2} {z2}"
    yield from command_lines(chart / "bootstrap/spawn.txt")
    yield from command_lines(chart / "bootstrap/world-spawns.txt")
    yield from command_lines(chart / "bootstrap/docs-signs.txt")
    yield "save-all flush"
    for world, x, z, radius in areas:
        prefix = f"execute in minecraft:{world} run "
        x1, x2, z1, z2 = x - radius, x + radius, z - radius, z + radius
        yield f"{prefix}forceload remove {x1} {z1} {x2} {z2}"


def connection_settings(env: Mapping[str, str]) -> tuple[str, int, str]:
    password = env.get("MINECRAFT_RCON_PASSWORD", "")
    if not password:
        raise RconError(
            "MINECRAFT_RCON_PASSWORD is not set; export it from the secret store first"
        )
    host = env.get("MINECRAFT_RCON_HOST", DEFAULT_HOST) or DEFAULT_HOST
    raw_port = env.get("MINECRAFT_RCON_PORT", str(DEFAULT_PORT)) or str(DEFAULT_PORT)
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise RconError(f"MINECRAFT_RCON_PORT is not a number: {raw_port!r}") from exc
    if not 1 <= port <= 65535:
        raise RconError(f"MINECRAFT_RCON_PORT is out of range: {port}")
    return host, port, password


def run_bootstrap(
    commands: list[str],
    host: str,
    port: int,
    password: str,
    output=print,
) -> int:
    """Send bootstrap commands, one fresh RCON connection per command.

    Paper closes the connection after some commands (notably `/mv create`).
    A failed command is retried once on a new connection and the retry names
    the command.
    """
    sent = 0
    for command in commands:
        payload = strip_slash(command)
        response = ""
        for attempt in (1, 2):
            try:
                with RconClient(host, port, password) as client:
                    response = client.command(payload)
                break
            except RconError as exc:
                if attempt == 2:
                    raise
                output(f"retrying {command} after RCON error: {exc}")
        output(f"> {command}")
        if response:
            output(response)
        sent += 1
    return sent


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    if env is None:
        env = os.environ
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    rcon_parser = sub.add_parser("rcon", help="send one console command over RCON")
    rcon_parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="command text (leading slash is optional)",
    )

    bootstrap_parser = sub.add_parser(
        "bootstrap", help="apply the generated world/Towny/LuckPerms command lists"
    )
    bootstrap_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the command sequence without connecting",
    )
    spawn_parser = sub.add_parser(
        "spawn", help="build the spawn hub, signs and lecterns from bootstrap/spawn.txt"
    )
    spawn_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the command sequence without connecting",
    )

    args = parser.parse_args(argv)
    if args.action == "rcon":
        command = " ".join(args.command).strip()
        if not command:
            parser.error("rcon needs a command")
        try:
            host, port, password = connection_settings(env)
            with RconClient(host, port, password) as client:
                response = client.command(strip_slash(command))
        except RconError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if response:
            print(response)
        return 0

    if args.action == "spawn":
        commands = list(spawn_commands(CHART))
        if args.dry_run:
            for command in commands:
                print(command)
            return 0
        try:
            host, port, password = connection_settings(env)
            try:
                sent = run_bootstrap(commands, host, port, password)
            except RconError:
                # A mid-run failure must not leave any spawn area force-loaded.
                cleanup = [
                    command
                    for command in commands
                    if command == "save-all flush" or "forceload remove" in command
                ]
                for cleanup_command in cleanup:
                    try:
                        run_bootstrap(
                            [cleanup_command],
                            host,
                            port,
                            password,
                            output=lambda *_: None,
                        )
                    except RconError:
                        pass
                raise
        except RconError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"sent {sent} spawn commands")
        return 0

    commands = list(bootstrap_commands(CHART))
    if args.dry_run:
        for command in commands:
            print(command)
        print(
            "# player-run list is not sent over RCON: bootstrap/farm-spawn.txt",
            file=sys.stderr,
        )
        return 0
    try:
        host, port, password = connection_settings(env)
        sent = run_bootstrap(commands, host, port, password)
    except RconError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"sent {sent} bootstrap commands")
    return 0


if __name__ == "__main__":
    sys.exit(main())
