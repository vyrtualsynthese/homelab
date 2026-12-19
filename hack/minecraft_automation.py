"""Render the Minecraft map topology and in-game guide from one source.

`automation/map.yml` owns the world set, season, aliases and borders.
`automation/guide.yml` owns the French chat guide and optional sign locations.
Running `render` rewrites the generated bootstrap lists, per-world plugin
configs, the HiddenOre ore-removal config and `config/datapacks/guide`; `check` fails when
any generated file differs from the source. The chart's ConfigMap/init copy
delivers the generated config tree to `/data`.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import shutil
import sys
from typing import Any
from urllib.parse import urlparse

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHART = ROOT / "cluster/helm/minecraft/minecraft-server"
TEMPLATES = CHART / "automation/templates"
GUIDE_ROOT = "config/datapacks/guide"
HIDDENORE_CONFIG = "config/plugins/HiddenOre/hiddenore.toml"

DIMENSIONS = (
    ("", "normal", ""),
    ("_nether", "nether", " - Nether"),
    ("_the_end", "end", " - End"),
)

# Multiverse-Core 5.8.3 `/mv create` takes THE_END, not `end`; its parser
# rejects `end` with "Please specify one of (NORMAL, NETHER, THE_END, CUSTOM)".
MULTIVERSE_ENVIRONMENTS = {
    "normal": "normal",
    "nether": "nether",
    "end": "THE_END",
}

BLOCKED_MAILBOX_COMMANDS = (
    "/mailbox register,/mailbox inscrire,/mailbox admin register,/mailbox admin inscrire,"
    "/mailbox administration register,/mailbox administration inscrire,/mb register,"
    "/mb inscrire,/mb admin register,/mb admin inscrire,/mb administration register,"
    "/mb administration inscrire,/mailboxgui register,/mailboxgui inscrire,"
    "/mailboxgui admin register,/mailboxgui admin inscrire,/mailboxgui administration register,"
    "/mailboxgui administration inscrire,/boîteauxlettres register,/boîteauxlettres inscrire,"
    "/boîteauxlettres admin register,/boîteauxlettres admin inscrire,"
    "/boîteauxlettres administration register,/boîteauxlettres administration inscrire,"
    "/bal register,/bal inscrire,/bal admin register,/bal admin inscrire,"
    "/bal administration register,/bal administration inscrire,/mba register,/mba inscrire,"
    "/mailboxadmin register,/mailboxadmin inscrire,/boîteauxlettresadmin register,"
    "/boîteauxlettresadmin inscrire,/bala register,/bala inscrire"
)

GENERATED_TOP_LEVEL = (
    "bootstrap/worlds.txt",
    "bootstrap/towny-worlds.txt",
    "bootstrap/luckperms.txt",
    "bootstrap/farm-spawn.txt",
    "bootstrap/spawn.txt",
    "bootstrap/world-spawns.txt",
    "bootstrap/docs-signs.txt",
    "config/plugins/Multiverse-Inventories/groups.yml",
    "config/plugins/Multiverse-NetherPortals/links.yml",
    "config/plugins/Multiverse-Portals/portals.yml",
    "config/plugins/WorldGuard/worlds/community/regions.yml",
    "config/plugins/MailboxGUI/config.yml",
    "config/plugins/GravesX/config/grave.yml",
    "config/plugins/Strings/channels.yml",
    HIDDENORE_CONFIG,
)
GENERATED_TREES = (GUIDE_ROOT,)


def _load_yaml(path: pathlib.Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a YAML mapping")
    return data


def _world_rows(map_doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand lobbies and the current farm season into every dimension."""
    rows: list[dict[str, Any]] = []
    lobbies = map_doc.get("lobbies") or []
    if not lobbies:
        raise ValueError("map.yml needs at least one lobby")
    season = map_doc.get("season")
    if not isinstance(season, int) or season < 1:
        raise ValueError("map.yml season must be a positive integer")
    roles = list(map_doc.get("roles") or [])
    for role in roles:
        if not re.fullmatch(r"[a-z0-9_]+", str(role)):
            raise ValueError(f"invalid role id {role!r}")
    seen: set[str] = set()
    for lobby in lobbies:
        base = str(lobby["id"])
        if base in ("world", "farm") or base.startswith("farm_"):
            raise ValueError(f"reserved lobby id {base!r}")
        access = list(lobby.get("access") or [])
        for role in access:
            if role not in roles:
                raise ValueError(f"lobby {base} grants unknown role {role!r}")
        for suffix, dimension, alias_suffix in DIMENSIONS:
            world_id = f"{base}{suffix}"
            if world_id in seen:
                raise ValueError(f"duplicate world {world_id}")
            seen.add(world_id)
            rows.append(
                {
                    "id": world_id,
                    "base": base,
                    "kind": "lobby",
                    "dimension": dimension,
                    "alias": f"{lobby['alias']}{alias_suffix}",
                    "pvp": "off",
                    "access": access,
                }
            )
    farm = map_doc.get("farm") or {}
    farm_base = f"farm_s{season}"
    for suffix, dimension, alias_suffix in DIMENSIONS:
        world_id = f"{farm_base}{suffix}"
        rows.append(
            {
                "id": world_id,
                "base": farm_base,
                "kind": "farm",
                "dimension": dimension,
                "alias": f"{farm['alias']}{alias_suffix}",
                "pvp": "on",
                "access": roles,
            }
        )
    return rows


def _lobby_worlds(rows):
    return [row["id"] for row in rows if row["kind"] == "lobby"]


def _farm_worlds(rows):
    return [row["id"] for row in rows if row["kind"] == "farm"]


def _base_worlds(rows):
    return [row["base"] for row in rows if row["dimension"] == "normal"]


def _farm_base(rows):
    return next(row["base"] for row in rows if row["kind"] == "farm")


def _spawn_portals(
    map_doc: dict[str, Any], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Validate the Multiverse-Portals entries declared in the spawn block."""
    spawn = map_doc.get("spawn") or {}
    world = str(spawn.get("world", ""))
    lobby_bases = {
        row["base"]
        for row in rows
        if row["kind"] == "lobby" and row["dimension"] == "normal"
    }
    farm_base = _farm_base(rows)
    sx, sy, sz = (int(spawn[key]) for key in ("x", "y", "z"))
    sr = int(spawn["radius"])
    foundation = int(spawn.get("foundation", sy - 10))
    ceiling = int(spawn["ceiling"])
    portals: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(spawn.get("portals") or []):
        portal_id = str(entry.get("id", ""))
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", portal_id):
            raise ValueError(f"portal {index} has an invalid id {portal_id!r}")
        if portal_id in seen:
            raise ValueError(f"duplicate portal id {portal_id!r}")
        seen.add(portal_id)
        target = str(entry.get("target", ""))
        if target == "farm":
            destination = farm_base
        elif target in lobby_bases:
            destination = target
        else:
            raise ValueError(
                f"portal {portal_id} names unknown target {target!r}"
            )
        x1, y1, z1, x2, y2, z2 = (
            int(entry[key]) for key in ("x1", "y1", "z1", "x2", "y2", "z2")
        )
        if z1 != z2 or x1 > x2 or y1 > y2:
            raise ValueError(
                f"portal {portal_id} must be a vertical plane on one z coordinate"
            )
        if x2 - x1 + 1 < 2 or y2 - y1 + 1 < 3:
            raise ValueError(
                f"portal {portal_id} must be at least 2 wide and 3 tall"
            )
        if not (
            sx - sr <= x1 - 1
            and x2 + 1 <= sx + sr
            and sz - sr <= z1 <= sz + sr
            and foundation <= y1 - 1
            and y2 + 1 <= ceiling
        ):
            raise ValueError(
                f"portal {portal_id} lies outside the force-loaded spawn area"
            )
        portals.append(
            {
                **entry,
                "id": portal_id,
                "target": target,
                "destination": destination,
                "world": world,
                "x1": x1,
                "y1": y1,
                "z1": z1,
                "x2": x2,
                "y2": y2,
                "z2": z2,
            }
        )
    return portals


def _world_spawn_hubs(
    map_doc: dict[str, Any], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Validate the organized return-spawn hubs for the other playable worlds."""
    spawns = map_doc.get("world_spawns") or {}
    if not isinstance(spawns, dict):
        raise ValueError("map.yml world_spawns must be a mapping")
    lobby_bases = {
        row["base"]
        for row in rows
        if row["kind"] == "lobby" and row["dimension"] == "normal"
    }
    farm_base = _farm_base(rows)
    hubs: list[dict[str, Any]] = []
    seen_worlds: set[str] = set()
    seen_portals: set[str] = set()
    for raw_key, raw in spawns.items():
        key = str(raw_key)
        if key == "farm":
            world = farm_base
        elif key in lobby_bases:
            world = key
        else:
            raise ValueError(f"world_spawns names unknown world {key!r}")
        if world in seen_worlds:
            raise ValueError(f"duplicate world_spawns world {world!r}")
        seen_worlds.add(world)
        if not isinstance(raw, dict):
            raise ValueError(f"world_spawns.{key} must be a mapping")
        x, y, z = (int(raw[axis]) for axis in ("x", "y", "z"))
        radius = int(raw["radius"])
        protection_radius = int(raw.get("protection_radius", radius + 1))
        foundation = int(raw.get("foundation", y - 10))
        ceiling = int(raw["ceiling"])
        plateau_radius = int(raw.get("plateau_radius", 9))
        shore_min = float(raw.get("shore_min_radius", 13))
        shore_variation = float(raw.get("shore_variation", 2))
        land_rise = int(raw.get("land_rise", 0))
        plaza_radius = int(raw.get("plaza_radius", 4))
        path_half = int(raw.get("path_half_width", 1))
        if (
            radius < 16
            or protection_radius < radius
            or foundation >= y - 2
            or ceiling <= y + land_rise + 4
            or not 1 <= path_half < plaza_radius < plateau_radius < shore_min - 1
            or shore_min + shore_variation > radius - 1
            or land_rise < 0
        ):
            raise ValueError(f"world_spawns.{key} geometry is out of range")
        portal_cfg = raw.get("return_portal") or {}
        portal_id = str(portal_cfg.get("id", ""))
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", portal_id):
            raise ValueError(
                f"world_spawns.{key} portal has invalid id {portal_id!r}"
            )
        if portal_id in seen_portals:
            raise ValueError(f"duplicate portal id {portal_id!r}")
        seen_portals.add(portal_id)
        target = str(portal_cfg.get("target", ""))
        if target == "farm":
            destination = farm_base
        elif target in lobby_bases:
            destination = target
        else:
            raise ValueError(
                f"world_spawns.{key} return portal names unknown target {target!r}"
            )
        portal = {
            "id": portal_id,
            "target": target,
            "destination": destination,
            "world": world,
            "x1": x - 1,
            "y1": y + 1,
            "z1": z + 8,
            "x2": x + 1,
            "y2": y + 3,
            "z2": z + 8,
            "frame": str(portal_cfg.get("frame", "minecraft:obsidian")),
            "portal": str(portal_cfg.get("portal", "minecraft:nether_portal")),
        }
        if not (
            x - radius <= portal["x1"] - 1
            and portal["x2"] + 1 <= x + radius
            and z - radius <= portal["z2"] + 1 <= z + radius
            and foundation <= y
            and y + 5 <= ceiling
        ):
            raise ValueError(
                f"world_spawns.{key} return portal lies outside its force-loaded area"
            )
        hubs.append(
            {
                **raw,
                "key": key,
                "world": world,
                "x": x,
                "y": y,
                "z": z,
                "radius": radius,
                "protection_radius": protection_radius,
                "foundation": foundation,
                "ceiling": ceiling,
                "plateau_radius": plateau_radius,
                "shore_min_radius": shore_min,
                "shore_variation": shore_variation,
                "land_rise": land_rise,
                "plaza_radius": plaza_radius,
                "plaza_material": str(raw.get("plaza_material", "minecraft:stone_bricks")),
                "path_material": str(raw.get("path_material", "minecraft:stone_bricks")),
                "path_half_width": path_half,
                "surface_material": str(raw.get("surface_material", "minecraft:grass_block")),
                "sub_material": str(raw.get("sub_material", "minecraft:dirt")),
                "foundation_material": str(raw.get("foundation_material", "minecraft:stone")),
                "portal": portal,
            }
        )
    return hubs


def _all_portals(
    map_doc: dict[str, Any], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    portals = _spawn_portals(map_doc, rows) + [
        hub["portal"] for hub in _world_spawn_hubs(map_doc, rows)
    ]
    seen: set[str] = set()
    for portal in portals:
        if portal["id"] in seen:
            raise ValueError(f"duplicate portal id {portal['id']!r}")
        seen.add(portal["id"])
    return portals


def _render_worlds(map_doc: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    borders = map_doc.get("borders") or {}
    base = int(borders.get("base_radius", 2000))
    bmax = int(borders.get("max_radius", 6000))
    farm_base = rows[-1]["base"]
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from",
        "# automation/map.yml. Do not edit by hand; edit the source and re-render.",
        "#",
        "# Multiverse world bootstrap. Run it over RCON with",
        "# `python3 hack/minecraft_ops.py bootstrap` or feed the command lines to the",
        "# server console after the pinned plugins have generated their configs.",
        "# Internal world IDs stay English; display aliases are French. Re-running a",
        "# `/mv create` on an existing world reports an error and changes nothing; the",
        "# other commands converge.",
        "#",
        "# OPERATOR ORDER: run this file BEFORE adding any account to the whitelist or",
        "# letting any player join. `community` only exists after the `/mv create",
        "# community` line below; until then a first join cannot leave `world`.",
        "",
        "# --- Primary world `world`: non-playable datapack host only ---",
        "/mv config enforce-access true",
        "/mv config first-spawn-override true",
        '/mv modify world set alias "Monde technique (hors jeu)"',
        "/mv modify world set pvp false",
        "/mv modify world set hunger false",
        "/mv modify world set respawn-world community",
        "/mv gamerule set keep_inventory true world",
        "",
        "# --- Playable worlds: lobbies without structures, farm keeps vanilla ---",
    ]
    for row in rows:
        flag = " --no-structures" if row["kind"] == "lobby" else ""
        environment = MULTIVERSE_ENVIRONMENTS[row["dimension"]]
        lines.append(f"/mv create {row['id']} {environment}{flag}")
    lines.extend(
        [
            "",
            "# --- First-spawn destination: community exists after the creates above ---",
            "/mv config first-spawn-location community",
            "",
            "# --- French display aliases ---",
        ]
    )
    for row in rows:
        lines.append(f'/mv modify {row["id"]} set alias "{row["alias"]}"')
    lines.extend(["", "# --- Respawn worlds: every dimension returns to its own overworld base ---"])
    for row in rows:
        lines.append(f"/mv modify {row['id']} set respawn-world {row['base']}")
    lines.extend(["", "# --- Nether and End portal links: one triplet per base, no cross-links ---"])
    for row in rows:
        if row["dimension"] == "normal":
            lines.append(f"/mvnp link nether {row['base']} {row['base']}_nether --bidirectional")
            lines.append(f"/mvnp link end {row['base']} {row['base']}_the_end --bidirectional")
    lines.extend(
        [
            "",
            "# --- World borders ---",
            f"# Lobby world border base radius B0={base}, cap Bmax={bmax}.",
            "# Target radius from active player count P* and active area A*:",
            "#   B_target = min(Bmax, ceil(B0 + 64*sqrt(P*) + 16*sqrt(A*)))",
            "# A border update never shrinks an existing border; manual floor B_manual:",
            "#   B_new = max(B_current, B_target, B_manual)",
            "# Nether radius is ceil(B/8) and End radius is B. Set the width (diameter)",
            "# with `/mv worldborder set <size> [time] [world]`; never lower an existing size.",
        ]
    )
    for row in rows:
        radius = (base + 7) // 8 if row["dimension"] == "nether" else base
        lines.append(f"/mv worldborder set {2 * radius} 0s {row['id']}")
    lines.extend(
        [
            "",
            "# --- Farm physical mailbox enforcement ---",
            "# WorldGuard global blocked-cmds on each farm world blocks every",
            "# MailboxGUI register/admin form, English and French, including",
            "# `/mb register` and `/boîteauxlettres inscrire`; lobby worlds stay",
            "# unrestricted so physical mailboxes remain lobby-only.",
        ]
    )
    for world in _farm_worlds(rows):
        lines.append(f"/rg flag -w {world} __global__ blocked-cmds {BLOCKED_MAILBOX_COMMANDS}")
    lines.extend(
        [
            "",
            "# --- keep_inventory per world ---",
            "# Lobby worlds keep inventory and XP on death; farm worlds drop into the",
            "# owner-only GravesX grave and lose half XP.",
        ]
    )
    for row in rows:
        value = "true" if row["kind"] == "lobby" else "false"
        lines.append(f"/mv gamerule set keep_inventory {value} {row['id']}")
    return "\n".join(lines) + "\n"


def _render_towny_worlds(rows: list[dict[str, Any]]) -> str:
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from",
        "# automation/map.yml. Do not edit by hand.",
        "# Towny world toggles; lobby PvP is off, farm PvP is on, war is always off.",
    ]
    for row in rows:
        lines.extend(
            [
                f"/townyworld {row['id']} toggle usingtowny on",
                f"/townyworld {row['id']} toggle claimable on",
                f"/townyworld {row['id']} toggle warallowed off",
                f"/townyworld {row['id']} toggle revertunclaim on",
                f"/townyworld {row['id']} toggle pvp {row['pvp']}",
            ]
        )
    return "\n".join(lines) + "\n"


def _render_luckperms(map_doc: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    roles = list(map_doc.get("roles") or [])
    lobbies = [row for row in rows if row["kind"] == "lobby"]
    farm = [row for row in rows if row["kind"] == "farm"]
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from",
        "# automation/map.yml. Do not edit by hand.",
        "#",
        "# Run the group creates first (bootstrap does this automatically):",
    ]
    for role in roles:
        lines.append(f"#   lp creategroup {role}")
    lines.extend(
        [
            "# Assign each whitelisted player exactly one group; never leave them in",
            "# default. Contexts cover every world including Nether and End.",
            "",
            "# towny.wild.*: build/break wilderness only in farm worlds.",
        ]
    )
    for role in roles:
        for row in farm:
            lines.append(f"lp group {role} permission set towny.wild.* true world={row['id']}")
        for row in lobbies:
            lines.append(f"lp group {role} permission set towny.wild.* false world={row['id']}")
    lines.extend(
        [
            "",
            "# MailboxGUI: farm players send packages but cannot open; lobby players",
            "# open mailboxes but cannot send.",
        ]
    )
    for role in roles:
        for row in farm:
            lines.append(
                f"lp group {role} permission set mailboxgui.player.packagecommandsend true world={row['id']}"
            )
            lines.append(
                f"lp group {role} permission set mailboxgui.player.open false world={row['id']}"
            )
        for row in lobbies:
            lines.append(
                f"lp group {role} permission set mailboxgui.player.packagecommandsend false world={row['id']}"
            )
            lines.append(
                f"lp group {role} permission set mailboxgui.player.open true world={row['id']}"
            )
    lines.extend(
        [
            "",
            "# Primary world `world`: non-playable datapack host only; deny access for",
            "# every role and default. Never grant multiverse.access.world or a wildcard.",
        ]
    )
    for role in roles:
        lines.append(f"lp group {role} permission set multiverse.access.world false")
    lines.append("lp group default permission set multiverse.access.world false")
    lines.extend(
        [
            "",
            "# Multiverse world access: explicit per-world nodes only, never a wildcard.",
        ]
    )
    for role in roles:
        for row in rows:
            value = "true" if role in row["access"] else "false"
            lines.append(
                f"lp group {role} permission set multiverse.access.{row['id']} {value}"
            )
    portals = _all_portals(map_doc, rows)
    if portals:
        lobby_access = {
            lobby["id"]: set(lobby.get("access") or [])
            for lobby in map_doc.get("lobbies") or []
        }
        farm_base_world = next(
            row["base"] for row in rows if row["kind"] == "farm"
        )

        def world_access(world: str) -> set[str]:
            if world == farm_base_world:
                return set(roles)
            return lobby_access.get(world, set())

        lines.extend(
            [
                "",
                "# Multiverse-Portals: physical spawn and return portals. Explicit",
                "# per-portal nodes only; no wildcard. A role allowed in both the",
                "# source and destination worlds may use the portal; others are denied.",
            ]
        )
        for portal in portals:
            node = f"multiverse.portal.access.{portal['id']}"
            allowed = world_access(portal["world"]) & world_access(portal["destination"])
            for role in roles:
                value = "true" if role in allowed else "false"
                lines.append(f"lp group {role} permission set {node} {value}")
            lines.append(f"lp group default permission set {node} false")
    farm_base = _farm_base(rows)
    travel_targets = ["community", farm_base]
    lines.extend(
        [
            "",
            "# Multiverse travel: /mvtp between the community lobby and the current",
            "# farm season for every playable role. The primary world `world` stays",
            "# denied above and is never given a teleport node or wildcard.",
        ]
    )
    for role in roles:
        lines.append(f"lp group {role} permission set multiverse.teleport.self.w true")
        for world in travel_targets:
            lines.append(
                f"lp group {role} permission set multiverse.teleport.self.w.{world} true"
            )
    lines.extend(
        [
            "",
            "# No public mailbox access points or Post Office NPCs in any world.",
        ]
    )
    for role in roles:
        for node in ("mailboxgui.player.postoffice.npc", "mailboxgui.player.postoffice.pobox"):
            lines.append(f"lp group {role} permission set {node} false")
    lines.extend(
        [
            "",
            "# Towny plot PvP toggle is farm-only.",
        ]
    )
    for role in roles:
        for row in farm:
            lines.append(
                f"lp group {role} permission set towny.command.plot.toggle.pvp true world={row['id']}"
            )
        for row in lobbies:
            lines.append(
                f"lp group {role} permission set towny.command.plot.toggle.pvp false world={row['id']}"
            )
    lines.extend(
        [
            "",
            "# GravesX teleport commands are denied for every role (teleport.enabled is",
            "# also false in GravesX config; no /grave tp is available).",
        ]
    )
    for role in roles:
        lines.append(f"lp group {role} permission set graves.teleport.command false")
        lines.append(f"lp group {role} permission set graves.teleport.command.others false")
    lines.extend(
        [
            "",
            "# Donut Team party/chat is minimal and has no homes for regular players.",
        ]
    )
    for role in roles:
        if role != "admin":
            lines.append(f"lp group {role} permission set donutteams.home false")
    lines.extend(
        [
            "",
            "# TownyChat town/nation chat: every role may speak in its own town",
            "# (/vchat) and nation (/nchat); TownyChat itself cancels when the",
            "# player has no town or nation. The placeholder default channel",
            "# permission is denied so login keeps players in Strings proximity chat.",
        ]
    )
    for role in roles:
        lines.append(f"lp group {role} permission set towny.chat.town true")
        lines.append(f"lp group {role} permission set towny.chat.nation true")
        lines.append(f"lp group {role} permission set towny.chat.general false")
    lines.append("lp group default permission set towny.chat.general false")
    lines.extend(
        [
            "",
            "# Server metadata: /plugins, /version and /paper reveal the plugin and",
            "# server versions, which players do not need. Deny them to player roles",
            "# and default; the admin group keeps them for maintenance.",
        ]
    )
    for role in roles:
        if role != "admin":
            for node in ("bukkit.command.plugins", "bukkit.command.version", "bukkit.command.paper"):
                lines.append(f"lp group {role} permission set {node} false")
    for node in ("bukkit.command.plugins", "bukkit.command.version", "bukkit.command.paper"):
        lines.append(f"lp group default permission set {node} false")
    lines.extend(
        [
            "",
            "# Moderation: LibertyBans records bans, mutes, warns and kicks in",
            "# plugins/LibertyBans; Prism lookup and rollback read the block log.",
            "# Only moderator and admin may use them. Moderator cannot target IPs,",
            "# silence punishments, change configs or read IP records; admin gets",
            "# the whole tree. Regular players are explicitly denied the command",
            "# nodes and never receive op (OPS stays the named operator only).",
        ]
    )
    moderator_nodes = (
        "libertybans.commands",
        "libertybans.ban.do.target.uuid",
        "libertybans.ban.do.notify",
        "libertybans.ban.undo.target.uuid",
        "libertybans.mute.do.target.uuid",
        "libertybans.mute.do.notify",
        "libertybans.mute.undo.target.uuid",
        "libertybans.warn.do.target.uuid",
        "libertybans.warn.do.notify",
        "libertybans.warn.undo.target.uuid",
        "libertybans.kick.do.target.uuid",
        "libertybans.kick.do.notify",
        "libertybans.list.banlist",
        "libertybans.list.mutelist",
        "libertybans.list.history",
        "libertybans.list.warns",
        "libertybans.list.blame",
        "prism.command.help",
        "prism.lookup",
        "prism.modify",
    )
    for role in roles:
        if role == "admin":
            lines.append("lp group admin permission set libertybans.* true")
            lines.append("lp group admin permission set prism.* true")
        elif role == "moderator":
            for node in moderator_nodes:
                lines.append(f"lp group moderator permission set {node} true")
        else:
            lines.append(f"lp group {role} permission set libertybans.commands false")
            lines.append(f"lp group {role} permission set prism.lookup false")
            lines.append(f"lp group {role} permission set prism.modify false")
    return "\n".join(lines) + "\n"


def _render_inventory_groups(rows: list[dict[str, Any]]) -> str:
    shares = [
        "inventory_contents", "armor_contents", "ender_chest", "off_hand", "xp",
        "total_xp", "lvl", "hit_points", "max_hit_points", "food_level", "saturation",
        "exhaustion", "remaining_air", "maximum_air", "fall_distance", "fire_ticks",
        "potion_effects", "game_statistics", "advancements", "recipes", "bed_spawn",
    ]
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.",
        "# Lobby play and farm play never share inventories, ender chests or stats.",
        "groups:",
        "  lobby:",
        "    worlds:",
    ]
    for world in _lobby_worlds(rows):
        lines.append(f"      - {world}")
    lines.append("    shares:")
    for share in shares:
        lines.append(f"      - {share}")
    lines.extend(["  farm:", "    worlds:"])
    for world in _farm_worlds(rows):
        lines.append(f"      - {world}")
    lines.append("    shares:")
    for share in shares:
        lines.append(f"      - {share}")
    return "\n".join(lines) + "\n"


def _render_portal_links(rows: list[dict[str, Any]]) -> str:
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.",
        "# Every overworld links to its own Nether/End and each dimension links back.",
    ]
    for row in rows:
        if row["dimension"] == "normal":
            lines.extend(
                [
                    f"{row['base']}:",
                    f"  nether: {row['base']}_nether",
                    f"  end: {row['base']}_the_end",
                ]
            )
    for row in rows:
        if row["dimension"] == "nether":
            lines.extend([f"{row['id']}:", f"  nether: {row['base']}"])
        elif row["dimension"] == "end":
            lines.extend([f"{row['id']}:", f"  end: {row['base']}"])
    return "\n".join(lines) + "\n"


def _render_mailbox_config(rows: list[dict[str, Any]]) -> str:
    template = (TEMPLATES / "MailboxGUI/config.yml").read_text(encoding="utf-8")
    farm = rows[-1]["base"]
    lobby_lines = "".join(f"        - {world}\n" for world in _lobby_worlds(rows))
    farm_lines = "".join(f"        - {world}\n" for world in _farm_worlds(rows))
    text = template.replace("@@LOBBY_WORLDS@@\n", lobby_lines)
    text = text.replace("@@FARM_WORLDS@@\n", farm_lines)
    text = text.replace("@@FARM_WORLD_NETHER@@", f"{farm}_nether")
    text = text.replace("@@FARM_WORLD_END@@", f"{farm}_the_end")
    text = text.replace("@@FARM_WORLD@@", farm)
    if "@@" in text:
        raise ValueError("unreplaced placeholder in MailboxGUI template")
    return text


def _render_grave_config(rows: list[dict[str, Any]]) -> str:
    template = (TEMPLATES / "GravesX/grave.yml").read_text(encoding="utf-8")
    listing = "".join(f"        - {world}\n" for world in _farm_worlds(rows))
    text = template.replace("@@FARM_WORLD_LIST@@\n", listing)
    if "@@" in text:
        raise ValueError("unreplaced placeholder in GravesX grave template")
    return text


def _render_hiddenore_config(rows: list[dict[str, Any]]) -> str:
    template = (TEMPLATES / "HiddenOre/hiddenore.toml").read_text(encoding="utf-8")
    blocks = "".join(
        f'[ore-removal.exceptions."minecraft:{world}"]\ndefault = true\n\n'
        for world in _lobby_worlds(rows)
    )
    text = template.replace("@@LOBBY_EXCEPTIONS@@\n", blocks)
    if "@@" in text:
        raise ValueError("unreplaced placeholder in HiddenOre template")
    return text


def _render_strings_channels(rows: list[dict[str, Any]]) -> str:
    worlds = [row["id"] for row in rows]
    common = {
        "call-event": True,
        "filter-profanity": True,
        "block-urls": True,
        "cooldown": True,
        "membership": "default",
        "message-deletion": False,
        "symbol": "",
    }
    channels: dict[str, Any] = {
        "global": {
            "format": "<dark_gray>[<aqua>Global</aqua>]</dark_gray> <white>{prefix}{displayname}{suffix} <gray>» <white>{message}",
            **{**common, "priority": 1},
            "type": "stringchannel",
            "broadcast-format": "<dark_gray>[<dark_green>Global</dark_green>]</dark_gray> <white>{message}",
            "broadcast-sound": {
                "enable": True, "name": "block.note_block.bell", "pitch": 0.5, "volume": 1.0,
            },
        },
        "staff": {
            "format": "<dark_gray>[<red>Personnel</red>]</dark_gray> <white>{prefix}{displayname}{suffix} <gray>» <white>{message}",
            "call-event": False, "filter-profanity": False, "block-urls": False, "cooldown": False,
            "type": "stringchannel", "membership": "permission", "message-deletion": False,
            "symbol": "$", "broadcast-format": "<dark_gray>[<red>Personnel</red>]</dark_gray> <white>{message}",
        },
        "helpop": {
            "format": "<dark_gray>[<dark_red>Aide</dark_red>]</dark_gray> <white>{username} <gray>» <white>{message}",
            "call-event": False, "filter-profanity": False, "block-urls": False, "cooldown": False,
            "type": "helpop", "membership": "protected", "message-deletion": False, "symbol": "?",
        },
        "proximite": {
            "format": "<dark_gray>[<green>Proximité</green>]</dark_gray> <white>{prefix}{displayname}{suffix} <gray>» <white>{message}",
            **common,
            "distance": 100,
            "type": "proximity",
            "worlds": worlds,
            "priority": 10,
            "broadcast-format": "<dark_gray>[<green>Proximité</green>]</dark_gray> <white>{message}",
        },
    }
    for row in rows:
        channels[f"monde_{row['id']}"] = {
            "format": f"<dark_gray>[<yellow>{row['alias']}</yellow>]</dark_gray> <white>{{prefix}}{{displayname}}{{suffix}} <gray>» <white>{{message}}",
            **common,
            "type": "world",
            "worlds": [row["id"]],
            "priority": 5,
            "broadcast-format": f"<dark_gray>[<yellow>{row['alias']}</yellow>]</dark_gray> <white>{{message}}",
        }
    data = {"mini-message": True, "channels": channels}
    header = (
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.\n"
        "# Strings 1.8.0 channels: proximity is the default (100 blocks, same world);\n"
        "# one monde_<id> channel per world keeps messages inside that world; global\n"
        "# stays available with /c global (Strings command; TownyChat also owns /channel).\n"
        "# Team chat is Donut Teams /tc; town/nation chat is TownyChat /vchat and /nchat.\n"
    )
    return header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000)


def _render_farm_spawn(map_doc: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    farm = map_doc.get("farm") or {}
    farm_base = next(row["base"] for row in rows if row["kind"] == "farm")
    town = str(farm.get("spawn_town", "spawn_ferme"))
    radius = int(farm.get("spawn_radius", 4))
    return f"""# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.
# Farm spawn claim bootstrap for Towny 0.103.3.1. NEVER auto-executed by the chart.
# Run these commands manually as an in-game admin player (not from the console)
# standing on the exact respawn point of {farm_base}, with Towny admin permissions.
# /townyadmin town new <name> npc only works for a Player sender and creates the
# NPC mayor at the current location.
#
# Stand at {farm_base} spawn first; do not move while claiming the home chunk:
/townyadmin town new {town} npc
# Claim a {radius}-chunk square around spawn as town-owned plots.
/townyadmin set plot {town} rect {radius}
#
# Lock the spawn plot flags explicitly: PvP/fire/explosion off, mobs allowed,
# outsiders denied build/destroy/item_use/switch.
/plot toggle pvp off
/plot toggle fire off
/plot toggle explosion off
/plot toggle mobs on
/plot set perm outsider build off
/plot set perm outsider destroy off
/plot set perm outsider item_use off
/plot set perm outsider switch off
/plot set perm ally build off
/plot set perm ally destroy off
/plot set perm ally item_use off
/plot set perm ally switch off
/plot set perm nation build off
/plot set perm nation destroy off
/plot set perm nation item_use off
/plot set perm nation switch off
#
# Beta verification (in-game as admin at spawn, then once as a non-admin account):
#   /plot perm            -> PvP OFF, explosions OFF, firespread OFF, mobs ON
#   /town {town}     -> mayor is an NPC resident (admin-owned town)
#   place lava/trap/block as a non-admin outsider -> denied
#
# SpawnProtection 1.5 has no world filter: its PvP-only fixed protection runs
# in every world, including lobbies where Towny world PvP is off.
"""


def _snbt_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    return "'" + escaped + "'"


def _volume_fill(
    commands: list[str],
    prefix: str,
    x1: int,
    y1: int,
    z1: int,
    x2: int,
    y2: int,
    z2: int,
    block: str,
) -> None:
    """Emit fills split vertically so no command exceeds 30,000 blocks."""
    width = x2 - x1 + 1
    depth = z2 - z1 + 1
    if width * depth > 32768:
        raise ValueError("fill footprint exceeds the 32,768-block command limit")
    max_layers = max(1, 30000 // (width * depth))
    y = y1
    while y <= y2:
        end = min(y2, y + max_layers - 1)
        commands.append(
            f"{prefix}fill {x1} {y} {z1} {x2} {end} {z2} {block}"
        )
        y = end + 1


def _cover_rectangles(
    cells: set[tuple[int, int]]
) -> list[tuple[int, int, int, int]]:
    """Cover integer (x, z) cells with disjoint inclusive rectangles."""
    if not cells:
        return []
    rows: dict[int, list[int]] = {}
    for wx, wz in cells:
        rows.setdefault(wz, []).append(wx)
    runs_by_z: dict[int, list[tuple[int, int]]] = {}
    for wz, xs in rows.items():
        xs.sort()
        runs: list[tuple[int, int]] = []
        start = prev = xs[0]
        for value in xs[1:]:
            if value == prev + 1:
                prev = value
                continue
            runs.append((start, prev))
            start = prev = value
        runs.append((start, prev))
        runs_by_z[wz] = runs
    rects: list[tuple[int, int, int, int]] = []
    open_runs: dict[tuple[int, int], tuple[int, int]] = {}
    for wz in sorted(runs_by_z):
        current = set(runs_by_z[wz])
        for key in list(open_runs):
            if key not in current:
                start_z, end_z = open_runs.pop(key)
                rects.append((key[0], start_z, key[1], end_z))
        for key in current:
            if key in open_runs:
                start_z, _ = open_runs[key]
                open_runs[key] = (start_z, wz)
            else:
                open_runs[key] = (wz, wz)
    for key, (start_z, end_z) in open_runs.items():
        rects.append((key[0], start_z, key[1], end_z))
    return rects


def _emit_rect_fills(
    commands: list[str],
    prefix: str,
    cells: set[tuple[int, int]],
    y1: int,
    y2: int,
    material: str,
) -> None:
    for x1, z1, x2, z2 in _cover_rectangles(cells):
        _volume_fill(commands, prefix, x1, y1, z1, x2, y2, z2, material)


def _enforce_step_limit(
    cols: dict[tuple[int, int], dict[str, Any]], limit: int = 1
) -> None:
    """Raise lower columns so no 8-neighbour drops or rises more than `limit`."""
    offsets = ((1, 0), (0, 1), (1, 1), (1, -1))
    changed = True
    while changed:
        changed = False
        for key in sorted(cols):
            top = int(cols[key]["top"])
            wx, wz = key
            for dx, dz in offsets:
                neighbour = cols.get((wx + dx, wz + dz))
                if neighbour is None:
                    continue
                other = int(neighbour["top"])
                if top - other > limit:
                    neighbour["top"] = top - limit
                    changed = True
                elif other - top > limit:
                    top = other - limit
                    cols[key]["top"] = top
                    changed = True


def _shore_edge_height(heights: dict[int, int], degrees: float) -> float:
    """Interpolate the perimeter target height table around the compass."""
    degrees %= 360.0
    keys = sorted(heights)
    for index, start in enumerate(keys):
        end_key = keys[(index + 1) % len(keys)]
        end = end_key if end_key > start else end_key + 360
        value = degrees if degrees >= start else degrees + 360
        if start <= value <= end:
            ratio = (value - start) / (end - start) if end > start else 0.0
            return heights[start] + (heights[end_key] - heights[start]) * ratio
    return float(heights[keys[0]])


def _render_spawn(map_doc: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    spawn = map_doc.get("spawn")
    if not isinstance(spawn, dict):
        raise ValueError("map.yml needs a spawn mapping")
    world = str(spawn.get("world", ""))
    valid_worlds = {
        row["id"]
        for row in rows
        if row["kind"] == "lobby" and row["dimension"] == "normal"
    }
    if world not in valid_worlds:
        raise ValueError(f"spawn names unknown or non-lobby overworld {world!r}")
    x, y, z = (int(spawn[key]) for key in ("x", "y", "z"))
    radius = int(spawn["radius"])
    foundation = int(spawn.get("foundation", y - 10))
    ceiling = int(spawn["ceiling"])
    plateau_radius = int(spawn.get("plateau_radius", 14))
    shore_min = float(spawn.get("shore_min_radius", 24))
    shore_variation = float(spawn.get("shore_variation", 3))
    shore_drop = int(spawn.get("shore_drop", 8))
    land_rise = int(spawn.get("land_rise", 2))
    if (
        radius < 20
        or foundation >= y - shore_drop
        or ceiling <= y + land_rise + 2
        or not 1 <= plateau_radius < shore_min - 2
        or shore_min + shore_variation > radius - 1
        or shore_drop < 1
        or land_rise < 0
    ):
        raise ValueError("spawn radius/shore/foundation/ceiling are out of range")
    plaza_radius = int(spawn.get("plaza_radius", 7))
    if not 1 <= plaza_radius < plateau_radius:
        raise ValueError("spawn plaza_radius must be smaller than plateau_radius")
    foundation_material = str(spawn.get("foundation_material", "minecraft:stone"))
    surface_material = str(spawn.get("surface_material", "minecraft:grass_block"))
    plaza_material = str(spawn.get("plaza_material", "minecraft:stone_bricks"))
    path_material = str(spawn.get("path_material", "minecraft:stone_bricks"))
    path_half = int(spawn.get("path_half_width", 1))
    if path_half < 1 or path_half >= plaza_radius:
        raise ValueError("spawn path_half_width is out of range")
    court = spawn.get("portal_court") or {}
    court_half = int(court.get("x_half", 15))
    court_z_start = int(court.get("z_start", -15))
    court_z_end = int(court.get("z_end", -8))
    if not (court_half >= 4 and court_z_start <= court_z_end < 0):
        raise ValueError("spawn portal_court is out of range")
    raw_edges = spawn.get("shore_edge_heights")
    if not isinstance(raw_edges, dict) or len(raw_edges) < 4:
        raise ValueError("spawn shore_edge_heights needs at least four angle entries")
    shore_edges: dict[int, int] = {}
    for raw_angle, raw_height in raw_edges.items():
        angle = int(raw_angle)
        height = int(raw_height)
        if not 0 <= angle < 360 or angle in shore_edges:
            raise ValueError(f"spawn shore_edge_heights angle {raw_angle!r} is invalid")
        if not y - shore_drop <= height <= y + land_rise:
            raise ValueError(
                f"spawn shore_edge_heights value {height} at {angle} is out of range"
            )
        shore_edges[angle] = height
    portals = _spawn_portals(map_doc, rows)
    for portal in portals:
        if portal["world"] != world:
            raise ValueError("portal world must match spawn world")
        if not (
            portal["x1"] - 1 >= x - court_half
            and portal["x2"] + 1 <= x + court_half
            and portal["z1"] == court_z_start
        ):
            raise ValueError(
                f"portal {portal['id']} must sit on the portal court north plane"
            )

    prefix = f"/execute in minecraft:{world} run "

    def clamp01(value: float) -> float:
        return max(0.0, min(1.0, value))

    def is_court(wx: int, wz: int) -> bool:
        dx, dz = wx - x, wz - z
        return abs(dx) <= court_half and court_z_start <= dz <= court_z_end

    def is_plaza(wx: int, wz: int) -> bool:
        dx, dz = wx - x, wz - z
        return dx * dx + dz * dz <= plaza_radius * plaza_radius

    def is_path(wx: int, wz: int) -> bool:
        dx, dz = wx - x, wz - z
        south = abs(dx) <= path_half and dz >= plaza_radius + 1
        axes = abs(dz) <= path_half and plaza_radius + 1 <= abs(dx) <= plateau_radius
        return south or axes

    cols: dict[tuple[int, int], dict[str, Any]] = {}
    for wz in range(z - radius, z + radius + 1):
        for wx in range(x - radius, x + radius + 1):
            dx, dz = wx - x, wz - z
            r = math.hypot(dx, dz)
            theta = math.atan2(dz, dx)
            outer = shore_min + shore_variation * clamp01(
                0.55 + 0.30 * math.sin(3.0 * theta + 0.4) + 0.15 * math.sin(5.0 * theta - 0.9)
            )
            if r > outer:
                continue
            in_court = is_court(wx, wz)
            in_plaza = is_plaza(wx, wz)
            # The court, plaza and inner plateau are flat at the floor layer;
            # the outside slopes toward the perimeter target for its angle.
            edge_target = _shore_edge_height(
                shore_edges, math.degrees(theta) % 360.0
            )
            top = y
            if not (in_court or in_plaza or r <= plateau_radius):
                t = clamp01(
                    (r - plateau_radius) / max(0.001, outer - plateau_radius - 1.0)
                )
                top = y + int(round((edge_target - y) * t))
            top = max(y - shore_drop, min(y + land_rise, top))
            sea = clamp01((y - edge_target) / max(1, shore_drop))
            cols[(wx, wz)] = {"top": top, "sea": sea}

    _enforce_step_limit(cols, 1)
    for (wx, wz), cell in cols.items():
        top = int(cell["top"])
        if is_court(wx, wz) or is_plaza(wx, wz):
            surface = plaza_material
        elif is_path(wx, wz):
            surface = path_material
        elif top <= y - shore_drop + 1:
            surface = "minecraft:sand"
        elif top == y - shore_drop + 2 and cell["sea"] > 0.25:
            surface = "minecraft:gravel"
        else:
            surface = surface_material
        if surface in (plaza_material, path_material):
            sub = "minecraft:stone"
        elif surface == "minecraft:sand":
            sub = "minecraft:sand"
        elif surface == "minecraft:gravel":
            sub = "minecraft:stone"
        else:
            sub = "minecraft:dirt"
        cell["surface"] = surface
        cell["sub"] = sub

    commands: list[str] = []
    all_cells = set(cols)
    min_top = min(cell["top"] for cell in cols.values())
    max_top = max(cell["top"] for cell in cols.values())

    # Remove old trees/terrain above the new sculpted surface and the previous
    # square platform, then lay the solid foundation and the surface layers.
    _emit_rect_fills(commands, prefix, all_cells, min_top + 1, ceiling, "minecraft:air")
    if foundation <= min_top:
        _emit_rect_fills(
            commands, prefix, all_cells, foundation, min_top, foundation_material
        )
    for level in range(max(foundation, min_top + 1), max_top + 1):
        mask = {key for key, cell in cols.items() if cell["top"] >= level}
        _emit_rect_fills(commands, prefix, mask, level, level, foundation_material)
    sub_masks: dict[tuple[int, str], set[tuple[int, int]]] = {}
    surface_masks: dict[tuple[int, str], set[tuple[int, int]]] = {}
    for key, cell in cols.items():
        top = int(cell["top"])
        for level in (top - 1, top - 2):
            if level >= foundation:
                sub_masks.setdefault((level, str(cell["sub"])), set()).add(key)
        surface_masks.setdefault((top, str(cell["surface"])), set()).add(key)
    for (level, material), mask in sorted(
        sub_masks.items(), key=lambda item: (item[0][0], item[0][1])
    ):
        _emit_rect_fills(commands, prefix, mask, level, level, material)
    for (level, material), mask in sorted(
        surface_masks.items(), key=lambda item: (item[0][0], item[0][1])
    ):
        _emit_rect_fills(commands, prefix, mask, level, level, material)

    # Lantern posts on the four plaza corners.
    corner = plaza_radius + 1
    for lx, lz in (
        (x - corner, z - corner),
        (x - corner, z + corner),
        (x + corner, z - corner),
        (x + corner, z + corner),
    ):
        commands.append(
            f"{prefix}setblock {lx} {y + 1} {lz} minecraft:stone_brick_wall"
        )
        commands.append(
            f"{prefix}setblock {lx} {y + 2} {lz} minecraft:lantern[hanging=false]"
        )

    # Nether portal: a 4x5 frame standing on the floor plane, 2x3 portal inside.
    nether = spawn.get("nether_portal") or {}
    nx1, ny1, nz1, nx2, ny2, nz2 = (
        int(nether[key]) for key in ("x1", "y1", "z1", "x2", "y2", "z2")
    )
    if nx1 == nx2:
        if nz2 < nz1:
            nz1, nz2 = nz2, nz1
        if nz2 - nz1 + 1 < 3 or ny2 - ny1 + 1 < 4:
            raise ValueError("nether portal must be at least 3 wide and 4 tall")
        inner = (nx1, ny1 + 1, nz1 + 1, nx2, ny2 - 1, nz2 - 1)
        portal_axis = "z"
    elif nz1 == nz2:
        if nx2 < nx1:
            nx1, nx2 = nx2, nx1
        if nx2 - nx1 + 1 < 3 or ny2 - ny1 + 1 < 4:
            raise ValueError("nether portal must be at least 3 wide and 4 tall")
        inner = (nx1 + 1, ny1 + 1, nz1, nx2 - 1, ny2 - 1, nz2)
        portal_axis = "x"
    else:
        raise ValueError("nether portal must lie in a single x or z plane")
    if not all(
        x - radius <= px <= x + radius
        and z - radius <= pz <= z + radius
        and foundation <= py <= ceiling
        for px in (nx1, nx2)
        for py in (ny1, ny2)
        for pz in (nz1, nz2)
    ):
        raise ValueError("nether portal lies outside the force-loaded spawn area")
    _volume_fill(
        commands,
        prefix,
        nx1,
        ny1,
        nz1,
        nx2,
        ny2,
        nz2,
        str(nether.get("frame", "minecraft:obsidian")),
    )
    _volume_fill(
        commands,
        prefix,
        inner[0],
        inner[1],
        inner[2],
        inner[3],
        inner[4],
        inner[5],
        f"{nether.get('portal', 'minecraft:nether_portal')}[axis={portal_axis}]",
    )

    # End portal: 5x5 ring (corners kept as path) around a 3x3 floor portal.
    end = spawn.get("end_portal") or {}
    ex = int(end["center_x"])
    ey = int(end["center_y"])
    ez = int(end["center_z"])
    if not all(
        x - radius <= ex + dx <= x + radius
        and z - radius <= ez + dz <= z + radius
        and foundation <= ey <= ceiling
        for dx in (-2, 0, 2)
        for dz in (-2, 0, 2)
    ):
        raise ValueError("end portal lies outside the force-loaded spawn area")
    end_frame = str(end.get("frame", "minecraft:end_portal_frame"))
    end_portal = str(end.get("portal", "minecraft:end_portal"))
    _volume_fill(
        commands,
        prefix,
        ex - 2,
        ey,
        ez - 2,
        ex + 2,
        ey,
        ez + 2,
        end_frame,
    )
    for cx, cz in (
        (ex - 2, ez - 2),
        (ex - 2, ez + 2),
        (ex + 2, ez - 2),
        (ex + 2, ez + 2),
    ):
        commands.append(f"{prefix}setblock {cx} {ey} {cz} {path_material}")
    _volume_fill(
        commands,
        prefix,
        ex - 1,
        ey,
        ez - 1,
        ex + 1,
        ey,
        ez + 1,
        end_portal,
    )

    # Multiverse-Portals destinations in the north court.
    for portal in portals:
        px1, py1, pz1, px2, py2, pz2 = (
            portal[key] for key in ("x1", "y1", "z1", "x2", "y2", "z2")
        )
        _volume_fill(
            commands,
            prefix,
            px1 - 1,
            py1 - 1,
            pz1,
            px2 + 1,
            py2 + 1,
            pz2,
            str(portal.get("frame", "minecraft:obsidian")),
        )
        _volume_fill(
            commands,
            prefix,
            px1,
            py1,
            pz1,
            px2,
            py2,
            pz2,
            f"{portal.get('portal', 'minecraft:nether_portal')}[axis=x]",
        )

    # Blend the headland into the forest with trees, boulders and grass.
    def reserved_at(wx: int, wz: int) -> bool:
        dx, dz = wx - x, wz - z
        if is_plaza(wx, wz) or is_court(wx, wz) or is_path(wx, wz):
            return True
        if abs(dx) <= 2 or abs(dz) <= 2:
            return True
        if abs(dx) <= court_half + 3 and court_z_start - 2 <= dz <= court_z_end + 2:
            return True
        return False

    tree_positions: list[tuple[int, int, int, str, str, int]] = []
    tree_angles = list(range(150, 306, 15))
    tree_radii = [20, 22, 19, 23, 21, 22, 20, 23, 19, 21, 22]
    for index, angle in enumerate(tree_angles):
        if len(tree_positions) >= 9:
            break
        radians = math.radians(angle + 4 * (index % 2))
        r = tree_radii[index % len(tree_radii)]
        wx = x + int(round(math.cos(radians) * r))
        wz = z + int(round(math.sin(radians) * r))
        cell = cols.get((wx, wz))
        if cell is None or cell["sea"] > 0.15:
            continue
        if reserved_at(wx, wz) or cell["surface"] != surface_material:
            continue
        if any(abs(wx - tx) <= 4 and abs(wz - tz) <= 4 for tx, tz, *_ in tree_positions):
            continue
        log, leaves = (
            ("minecraft:oak_log", "minecraft:oak_leaves[persistent=true]")
            if index % 3
            else ("minecraft:birch_log", "minecraft:birch_leaves[persistent=true]")
        )
        tree_positions.append((wx, wz, int(cell["top"]), log, leaves, 4 + (index % 2)))
    for wx, wz, top, log, leaves, height in tree_positions:
        base = top + 1
        _volume_fill(
            commands, prefix, wx - 2, base + height - 2, wz - 2,
            wx + 2, base + height - 2, wz + 2, leaves,
        )
        _volume_fill(
            commands, prefix, wx - 2, base + height - 1, wz - 2,
            wx + 2, base + height - 1, wz + 2, leaves,
        )
        _volume_fill(
            commands, prefix, wx - 1, base + height, wz - 1,
            wx + 1, base + height, wz + 1, leaves,
        )
        _volume_fill(commands, prefix, wx, base, wz, wx, base + height - 1, wz, log)
    trees_at = {(wx, wz) for wx, wz, *_ in tree_positions}

    boulder_offsets = [(-18, 8), (-20, -4), (7, 19), (17, 4), (-12, 18)]
    for index, (dx, dz) in enumerate(boulder_offsets):
        wx, wz = x + dx, z + dz
        cell = cols.get((wx, wz))
        if cell is None or reserved_at(wx, wz) or (wx, wz) in trees_at:
            continue
        base = int(cell["top"]) + 1
        commands.append(
            f"{prefix}setblock {wx} {base} {wz} minecraft:mossy_cobblestone"
        )
        commands.append(
            f"{prefix}setblock {wx} {base + 1} {wz} minecraft:cobblestone"
        )

    flower_kinds = (
        "minecraft:short_grass",
        "minecraft:poppy",
        "minecraft:dandelion",
        "minecraft:cornflower",
        "minecraft:short_grass",
        "minecraft:azure_bluet",
    )
    added = 0
    for (wx, wz), cell in sorted(cols.items()):
        if added >= 24:
            break
        if cell["surface"] != surface_material or reserved_at(wx, wz):
            continue
        if (wx, wz) in trees_at:
            continue
        if (wx * 7 + wz * 13) % 29 != 0:
            continue
        top = int(cell["top"])
        if cols.get((wx, wz + 1), {}).get("top") != top:
            continue
        commands.append(
            f"{prefix}setblock {wx} {top + 1} {wz} "
            f"{flower_kinds[added % len(flower_kinds)]}"
        )
        added += 1

    # Spawn at the plaza centre facing south (+Z), feet on the surface layer.
    commands.append(
        f"/mv setspawn {world}:{x + 0.5:g},{y + 1},{z + 0.5:g},0,0"
    )

    return "\n".join(
        [
            "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.",
            "# Community spawn hub: sculpted coastal headland, stone-brick plaza and",
            "# portal court, Nether/End portals, three Multiverse-Portals frames, and",
            "# the world spawn. `hack/minecraft_ops.py spawn` force-loads the area,",
            "# runs this list, world-spawns.txt and docs-signs.txt, saves, then releases.",
            *commands,
        ]
    ) + "\n"


def _book_pages(guide_doc: dict[str, Any], farm_base: str) -> list[str]:
    """Render every non-menu guide page into written-book pages."""
    pages: list[str] = []
    for page in guide_doc.get("pages") or []:
        if page.get("id") == "menu":
            continue
        title = str(page.get("title", page.get("id", "")))
        chunks: list[str] = []
        current = [title]
        size = len(title)
        for line in page.get("lines") or []:
            if isinstance(line, dict):
                text = str(line.get("text", ""))
            else:
                text = str(line)
            text = text.replace("{farm}", farm_base)
            if not text:
                continue
            if size + 1 + len(text) > 700 and len(current) > 1:
                chunks.append("\n".join(current))
                current = [title]
                size = len(title)
            current.append(text)
            size += 1 + len(text)
        chunks.append("\n".join(current))
        pages.extend(chunks)
    return pages


def _render_signs(
    guide_doc: dict[str, Any],
    rows: list[dict[str, Any]],
    map_doc: dict[str, Any] | None = None,
) -> str:
    valid_worlds = {row["id"] for row in rows}
    overworld_worlds = {
        row["id"] for row in rows if row["dimension"] == "normal"
    }
    bounds: dict[str, dict[str, Any]] = {}
    if map_doc is not None:
        spawn = map_doc.get("spawn") or {}
        if spawn:
            bounds[str(spawn["world"])] = spawn
        for hub in _world_spawn_hubs(map_doc, rows):
            bounds[hub["world"]] = hub
    farm_base = _farm_base(rows)
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/guide.yml.",
        "# Signs and lecterns in the spawn hubs. Every block command is wrapped in",
        "# `execute in minecraft:<world>` so `hack/minecraft_ops.py spawn` can apply",
        "# it over RCON after force-loading the chunks; coordinates are explicit.",
    ]
    def check_spawn_area(kind: str, index: int, world: str, x: int, y: int, z: int) -> None:
        area = bounds.get(world)
        if area is None:
            return
        sx, sy, sz = (int(area[key]) for key in ("x", "y", "z"))
        sr = int(area["radius"])
        sf = int(area.get("foundation", sy - 10))
        sc = int(area["ceiling"])
        if (
            not sx - sr <= x <= sx + sr
            or not sz - sr <= z <= sz + sr
            or not sf <= y <= sc
        ):
            raise ValueError(
                f"{kind} {index} lies outside the force-loaded spawn area"
            )

    commands: list[str] = []
    for index, sign in enumerate(guide_doc.get("signs") or []):
        raw_world = str(sign.get("world", ""))
        world = farm_base if raw_world in ("farm", farm_base) else raw_world
        if world not in valid_worlds:
            raise ValueError(f"sign {index} names unknown world {raw_world!r}")
        if "dimension" in sign and sign["dimension"] in ("nether", "end"):
            raise ValueError("signs must be in overworld worlds; use a numeric Y position")
        if world not in overworld_worlds:
            raise ValueError(
                f"sign {index} must name an overworld world: {raw_world!r}"
            )
        x, y, z = (int(sign[key]) for key in ("x", "y", "z"))
        check_spawn_area("sign", index, world, x, y, z)
        rotation = int(sign.get("rotation", 0))
        if not 0 <= rotation <= 15:
            raise ValueError(f"sign {index} rotation must be 0-15")
        material = str(sign.get("material", "oak_sign"))
        if not re.fullmatch(r"[a-z0-9_]+_sign", material):
            raise ValueError(f"sign {index} has invalid sign material {material!r}")
        raw_lines = [
            str(line).replace("{farm}", farm_base)
            for line in (sign.get("lines") or [])
        ]
        if not 1 <= len(raw_lines) <= 4:
            raise ValueError(f"sign {index} must have 1 to 4 lines")
        while len(raw_lines) < 4:
            raw_lines.append("")
        # 26.x sign block entities store text components as NBT compounds,
        # not JSON strings; a JSON string is rendered as literal text.
        messages = []
        for line in raw_lines:
            messages.append("{text:" + _snbt_string(line) + "}")
        commands.append(
            f"/execute in minecraft:{world} run setblock {x} {y} {z} "
            f"{material}[rotation={rotation}]"
            f"{{front_text:{{messages:[{','.join(messages)}]}}}}"
        )
    if not commands:
        lines.append("# No signs configured yet (signs: [] in automation/guide.yml).")

    lecterns = guide_doc.get("lecterns") or []
    book_pages = _book_pages(guide_doc, farm_base) if lecterns else []
    if lecterns and len(book_pages) > 100:
        raise ValueError("guide book exceeds 100 written-book pages")
    for index, lectern in enumerate(lecterns):
        raw_world = str(lectern.get("world", ""))
        world = farm_base if raw_world == "farm" else raw_world
        if world not in overworld_worlds:
            raise ValueError(
                f"lectern {index} must name an overworld world: {raw_world!r}"
            )
        x, y, z = (int(lectern[key]) for key in ("x", "y", "z"))
        check_spawn_area("lectern", index, world, x, y, z)
        facing = str(lectern.get("facing", "north"))
        if facing not in ("north", "south", "east", "west"):
            raise ValueError(f"lectern {index} has invalid facing {facing!r}")
        title = str(lectern.get("title", "Guide Ashulab"))
        author = str(lectern.get("author", "Ashulab"))
        book = (
            '{id:"minecraft:written_book",count:1,components:{'
            '"minecraft:written_book_content":{'
            f"title:{{raw:{_snbt_string(title)}}},"
            f"author:{_snbt_string(author)},"
            "pages:[]}}}"
        )
        commands.append(
            f"/execute in minecraft:{world} run setblock {x} {y} {z} "
            f"minecraft:lectern[facing={facing},has_book=true]"
            f"{{Book:{book}}}"
        )
        # Append one page per command so no RCON packet exceeds the command
        # length limit; the setblock above resets the book on every re-run.
        for page in book_pages:
            commands.append(
                f"/execute in minecraft:{world} run data modify block {x} {y} {z} "
                'Book.components."minecraft:written_book_content".pages append '
                f"value {{text:{_snbt_string(page)}}}"
            )
    if commands:
        worlds = list(
            dict.fromkeys(
                (farm_base if str(item["world"]) == "farm" else str(item["world"]))
                for key in ("signs", "lecterns")
                for item in (guide_doc.get(key) or [])
            )
        )
        for world in worlds:
            lines.append(f"# Signs and lecterns world: {world}.")
        lines.extend(commands)
    return "\n".join(lines) + "\n"


def _tellraw_json(components: Any) -> str:
    return json.dumps(components, ensure_ascii=False, separators=(",", ":"))


def _text_component(text: str, color: str = "white", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"text": text, "color": color}
    item.update(extra)
    return item


def _button_component(label: str, page_number: int, hover: str) -> dict[str, Any]:
    return {
        "text": label,
        "color": "aqua",
        "click_event": {
            "action": "run_command",
            "command": f"/trigger aide set {page_number}",
        },
        "hover_event": {"action": "show_text", "value": hover},
    }


def _guide_line_component(line: Any, farm_base: str) -> dict[str, Any]:
    if isinstance(line, dict):
        text = str(line.get("text", "")).replace("{farm}", farm_base)
        component = _text_component(text, "white")
        command = line.get("command")
        if command is not None:
            component["click_event"] = {
                "action": "suggest_command",
                "command": str(command).replace("{farm}", farm_base),
            }
            component["hover_event"] = {
                "action": "show_text",
                "value": "Remplir la commande",
            }
        url = line.get("url")
        if url is not None:
            if command is not None:
                raise ValueError("guide line cannot carry both command and url")
            url = str(url)
            parsed = urlparse(url)
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError(f"guide line url must be a full https URL: {url!r}")
            component["click_event"] = {"action": "open_url", "url": url}
            component["hover_event"] = {
                "action": "show_text",
                "value": "Ouvrir le lien",
            }
        return component
    return _text_component(str(line).replace("{farm}", farm_base), "white")


def _render_guide_files(
    guide_doc: dict[str, Any], farm_base: str
) -> dict[str, str]:
    pages = list(guide_doc.get("pages") or [])
    if not pages or pages[0].get("id") != "menu":
        raise ValueError("guide.yml pages must start with the menu page")
    page_ids = [str(page.get("id", "")) for page in pages]
    if len(page_ids) != len(set(page_ids)):
        raise ValueError("guide.yml page ids must be unique")
    for page_id in page_ids:
        if not re.fullmatch(r"[a-z0-9_]+", page_id):
            raise ValueError(f"invalid guide page id {page_id!r}")
    color_for_page = "gold"
    files: dict[str, str] = {}
    pack = {
        "pack": {
            "description": "Ashulab : aide en jeu (/trigger aide) et accueil des joueurs",
            "min_format": [121, 0],
            "max_format": 121,
        }
    }
    files[f"{GUIDE_ROOT}/pack.mcmeta"] = json.dumps(pack, ensure_ascii=False, indent=2) + "\n"
    files[f"{GUIDE_ROOT}/data/minecraft/tags/function/load.json"] = (
        json.dumps({"values": ["ashulab:load"]}, separators=(",", ":")) + "\n"
    )
    files[f"{GUIDE_ROOT}/data/minecraft/tags/function/tick.json"] = (
        json.dumps({"values": ["ashulab:tick"]}, separators=(",", ":")) + "\n"
    )
    fn_root = f"{GUIDE_ROOT}/data/ashulab/function"
    files[f"{fn_root}/load.mcfunction"] = "\n".join(
        [
            "scoreboard objectives add guide_joined dummy",
            "scoreboard objectives add aide trigger",
            "",
        ]
    )
    tick_lines = [
        "scoreboard players enable @a aide",
        "execute as @a unless score @s guide_joined matches 1 run function ashulab:join",
        "execute as @a[scores={aide=1}] run function ashulab:menu",
    ]
    for index, page in enumerate(pages):
        if index == 0:
            continue
        tick_lines.append(
            f"execute as @a[scores={{aide={index + 1}}}] run function ashulab:page_{page['id']}"
        )
    files[f"{fn_root}/tick.mcfunction"] = "\n".join(tick_lines + [""])

    join_lines = [
        "scoreboard players set @s guide_joined 1",
        f"tellraw @s {_tellraw_json([_text_component(str(guide_doc.get('welcome', 'Bienvenue !')), 'gold')])}",
        "function ashulab:menu",
        "",
    ]
    files[f"{fn_root}/join.mcfunction"] = "\n".join(join_lines)

    menu_lines = [
        "scoreboard players set @s aide 0",
        f"tellraw @s {_tellraw_json([_text_component(str(guide_doc.get('menu_title', 'Aide')), 'gold', bold=True)])}",
        f"tellraw @s {_tellraw_json([_text_component(str(guide_doc.get('menu_intro', 'Choisissez une page :')), 'gray')])}",
    ]
    for index, page in enumerate(pages):
        if index == 0:
            continue
        title = str(page.get("title", page["id"]))
        menu_lines.append(
            f"tellraw @s {_tellraw_json([_button_component(f'[{title}]', index + 1, 'Ouvrir cette page')])}"
        )
    menu_lines.append("")
    files[f"{fn_root}/menu.mcfunction"] = "\n".join(menu_lines)

    return_label = str(guide_doc.get("return_label", "Retour au menu"))
    for index, page in enumerate(pages):
        if index == 0:
            continue
        title = str(page.get("title", page["id"]))
        lines = [f"scoreboard players set @s aide 0"]
        lines.append(
            f"tellraw @s {_tellraw_json([_text_component(title, 'gold', bold=True)])}"
        )
        for line in page.get("lines") or []:
            lines.append(
                f"tellraw @s {_tellraw_json([_guide_line_component(line, farm_base)])}"
            )
        lines.append(
            f"tellraw @s {_tellraw_json([_button_component(f'[{return_label}]', 1, 'Revenir au menu principal')])}"
        )
        lines.append("")
        files[f"{fn_root}/page_{page['id']}.mcfunction"] = "\n".join(lines)

    files[f"{GUIDE_ROOT}/README.md"] = f"""# guide — aide en jeu (Paper 26.3)

Datapack serveur généré depuis `automation/guide.yml`. Il ne demande aucun mod
client et n'ajoute aucun plugin Java.

- À la première connexion d'un joueur, le pack envoie le message de bienvenue
  puis ouvre le menu.
- `/trigger aide` ouvre le menu ; les boutons cliquables lancent
  `/trigger aide set <page>` pour afficher les pages en français, et les
  commandes de jeu sont cliquables pour remplir le chat (`suggest_command`).
- Les pages sont : {", ".join("`" + page_id + "`" for page_id in page_ids)}.
- `bootstrap/docs-signs.txt` place les panneaux et les pupitres (livre écrit
  généré depuis les pages ci-dessus) déclarés dans `automation/guide.yml` avec
  `execute in minecraft:<monde> run setblock` ; les coordonnées sont explicites
  car ils reposent sur le spawn bâti par `bootstrap/spawn.txt`.

Le pack est copié avec tous les autres datapacks dans
`/data/world/datapacks/guide` à chaque démarrage du pod (idempotent).
"""
    return files


def _render_world_spawns(
    map_doc: dict[str, Any], rows: list[dict[str, Any]]
) -> str:
    hubs = _world_spawn_hubs(map_doc, rows)
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.",
        "# Organized spawn hubs for the other playable overworlds: a stone-brick",
        "# plaza, lantern posts, a return Multiverse-Portals frame to community,",
        "# the world spawn. `hack/minecraft_ops.py spawn`",
        "# force-loads every hub, runs spawn.txt, this list and docs-signs.txt,",
        "# saves, then removes every force-load.",
    ]

    def clamp01(value: float) -> float:
        return max(0.0, min(1.0, value))

    for hub in hubs:
        world = hub["world"]
        x, y, z = hub["x"], hub["y"], hub["z"]
        radius = hub["radius"]
        foundation = hub["foundation"]
        ceiling = hub["ceiling"]
        plateau_radius = hub["plateau_radius"]
        shore_min = hub["shore_min_radius"]
        shore_variation = hub["shore_variation"]
        land_rise = hub["land_rise"]
        plaza_radius = hub["plaza_radius"]
        path_half = hub["path_half_width"]
        plaza_material = hub["plaza_material"]
        path_material = hub["path_material"]
        surface_material = hub["surface_material"]
        sub_material = hub["sub_material"]
        foundation_material = hub["foundation_material"]
        prefix = f"/execute in minecraft:{world} run "
        court_half = max(5, plaza_radius + 1)
        court_start = 4
        court_end = 8
        portal = hub["portal"]

        def is_plaza(wx: int, wz: int) -> bool:
            dx, dz = wx - x, wz - z
            return dx * dx + dz * dz <= plaza_radius * plaza_radius

        def is_court(wx: int, wz: int) -> bool:
            dx, dz = wx - x, wz - z
            return abs(dx) <= court_half and court_start <= dz <= court_end

        def is_path(wx: int, wz: int) -> bool:
            dx, dz = wx - x, wz - z
            vertical = abs(dx) <= path_half and abs(dz) >= plaza_radius + 1
            horizontal = abs(dz) <= path_half and abs(dx) >= plaza_radius + 1
            return vertical or horizontal

        cols: dict[tuple[int, int], dict[str, Any]] = {}
        for wz in range(z - radius, z + radius + 1):
            for wx in range(x - radius, x + radius + 1):
                dx, dz = wx - x, wz - z
                r = math.hypot(dx, dz)
                theta = math.atan2(dz, dx)
                outer = shore_min + shore_variation * clamp01(
                    0.55
                    + 0.30 * math.sin(3.0 * theta + 0.4)
                    + 0.15 * math.sin(5.0 * theta - 0.9)
                )
                if r > outer:
                    continue
                in_plaza = is_plaza(wx, wz)
                in_court = is_court(wx, wz)
                on_path = is_path(wx, wz)
                top = y
                if not (in_plaza or in_court or r <= plateau_radius):
                    t = clamp01((r - plateau_radius) / max(0.001, outer - plateau_radius))
                    bump = (
                        land_rise
                        * (0.55 + 0.45 * math.sin(2.0 * theta + 0.8))
                        * t
                    )
                    top = y + max(0, int(round(bump)))
                if in_plaza or in_court:
                    surface = plaza_material
                elif on_path:
                    surface = path_material
                else:
                    surface = surface_material
                sub = (
                    "minecraft:stone"
                    if surface in (plaza_material, path_material)
                    else sub_material
                )
                cols[(wx, wz)] = {
                    "top": top,
                    "surface": surface,
                    "sub": sub,
                }

        _enforce_step_limit(cols, 1)
        commands: list[str] = []
        all_cells = set(cols)
        min_top = min(cell["top"] for cell in cols.values())
        max_top = max(cell["top"] for cell in cols.values())
        _emit_rect_fills(commands, prefix, all_cells, min_top + 1, ceiling, "minecraft:air")
        if foundation <= min_top:
            _emit_rect_fills(
                commands, prefix, all_cells, foundation, min_top, foundation_material
            )
        for level in range(max(foundation, min_top + 1), max_top + 1):
            mask = {key for key, cell in cols.items() if cell["top"] >= level}
            _emit_rect_fills(commands, prefix, mask, level, level, foundation_material)
        sub_masks: dict[tuple[int, str], set[tuple[int, int]]] = {}
        surface_masks: dict[tuple[int, str], set[tuple[int, int]]] = {}
        for key, cell in cols.items():
            top = int(cell["top"])
            for level in (top - 1, top - 2):
                if level >= foundation:
                    sub_masks.setdefault((level, str(cell["sub"])), set()).add(key)
            surface_masks.setdefault((int(cell["top"]), str(cell["surface"])), set()).add(key)
        for (level, material), mask in sorted(
            sub_masks.items(), key=lambda item: (item[0][0], item[0][1])
        ):
            _emit_rect_fills(commands, prefix, mask, level, level, material)
        for (level, material), mask in sorted(
            surface_masks.items(), key=lambda item: (item[0][0], item[0][1])
        ):
            _emit_rect_fills(commands, prefix, mask, level, level, material)

        # Lantern posts on the four plaza corners.
        corner = plaza_radius + 1
        for lx, lz in (
            (x - corner, z - corner),
            (x - corner, z + corner),
            (x + corner, z - corner),
            (x + corner, z + corner),
        ):
            commands.append(
                f"{prefix}setblock {lx} {y + 1} {lz} minecraft:stone_brick_wall"
            )
            commands.append(
                f"{prefix}setblock {lx} {y + 2} {lz} minecraft:lantern[hanging=false]"
            )

        # Return portal frame and portal blocks at the south edge, with no
        # wall behind them.
        _volume_fill(
            commands,
            prefix,
            portal["x1"] - 1,
            portal["y1"] - 1,
            portal["z1"],
            portal["x2"] + 1,
            portal["y2"] + 1,
            portal["z2"],
            portal["frame"],
        )
        _volume_fill(
            commands,
            prefix,
            portal["x1"],
            portal["y1"],
            portal["z1"],
            portal["x2"],
            portal["y2"],
            portal["z2"],
            f"{portal['portal']}[axis=x]",
        )

        def reserved_at(wx: int, wz: int) -> bool:
            dx, dz = wx - x, wz - z
            if is_plaza(wx, wz) or is_court(wx, wz) or is_path(wx, wz):
                return True
            if abs(dx) <= 2 or abs(dz) <= 2:
                return True
            if abs(dx) <= court_half + 3 and court_start - 1 <= dz <= court_end + 3:
                return True
            return False

        tree_positions: list[tuple[int, int, int, str, str, int]] = []
        if hub.get("trees", True):
            for index, angle in enumerate(range(20, 341, 45)):
                radians = math.radians(angle + 7 * (index % 2))
                r = plateau_radius + 2 + (index % 3)
                wx = x + int(round(math.cos(radians) * r))
                wz = z + int(round(math.sin(radians) * r))
                cell = cols.get((wx, wz))
                if cell is None or reserved_at(wx, wz):
                    continue
                if cell["surface"] != surface_material:
                    continue
                if any(abs(wx - tx) <= 4 and abs(wz - tz) <= 4 for tx, tz, *_ in tree_positions):
                    continue
                log, leaves = (
                    ("minecraft:oak_log", "minecraft:oak_leaves[persistent=true]")
                    if index % 2 == 0
                    else ("minecraft:birch_log", "minecraft:birch_leaves[persistent=true]")
                )
                tree_positions.append(
                    (wx, wz, int(cell["top"]), log, leaves, 4 + (index % 2))
                )
        for wx, wz, top, log, leaves, height in tree_positions:
            base = top + 1
            _volume_fill(
                commands, prefix, wx - 2, base + height - 2, wz - 2,
                wx + 2, base + height - 2, wz + 2, leaves,
            )
            _volume_fill(
                commands, prefix, wx - 2, base + height - 1, wz - 2,
                wx + 2, base + height - 1, wz + 2, leaves,
            )
            _volume_fill(
                commands, prefix, wx - 1, base + height, wz - 1,
                wx + 1, base + height, wz + 1, leaves,
            )
            _volume_fill(commands, prefix, wx, base, wz, wx, base + height - 1, wz, log)
        trees_at = {(wx, wz) for wx, wz, *_ in tree_positions}

        if hub.get("boulders", True):
            for index, (dx, dz) in enumerate(((-8, 5), (8, -5), (-6, -8))):
                wx, wz = x + dx, z + dz
                cell = cols.get((wx, wz))
                if cell is None or reserved_at(wx, wz) or (wx, wz) in trees_at:
                    continue
                if cell["surface"] != surface_material:
                    continue
                base = int(cell["top"]) + 1
                commands.append(
                    f"{prefix}setblock {wx} {base} {wz} minecraft:mossy_cobblestone"
                )
                commands.append(
                    f"{prefix}setblock {wx} {base + 1} {wz} minecraft:cobblestone"
                )

        if hub.get("flowers", True):
            flower_kinds = (
                "minecraft:short_grass",
                "minecraft:poppy",
                "minecraft:dandelion",
                "minecraft:cornflower",
                "minecraft:short_grass",
                "minecraft:azure_bluet",
            )
            added = 0
            for (wx, wz), cell in sorted(cols.items()):
                if added >= 10:
                    break
                if cell["surface"] != surface_material or reserved_at(wx, wz):
                    continue
                if (wx, wz) in trees_at:
                    continue
                if (wx * 7 + wz * 13) % 23 != 0:
                    continue
                top = int(cell["top"])
                if cols.get((wx, wz + 1), {}).get("top") != top:
                    continue
                commands.append(
                    f"{prefix}setblock {wx} {top + 1} {wz} "
                    f"{flower_kinds[added % len(flower_kinds)]}"
                )
                added += 1

        commands.append(
            f"/mv setspawn {world}:{x + 0.5:g},{y + 1},{z + 0.5:g},0,0"
        )
        lines.append(f"# World spawn hub: {world} ({hub['key']}).")
        lines.extend(commands)
    return "\n".join(lines) + "\n"


def _render_multiverse_portals(
    map_doc: dict[str, Any], rows: list[dict[str, Any]]
) -> str:
    portals: dict[str, Any] = {}
    for portal in _all_portals(map_doc, rows):
        location = (
            f"{portal['world']}:{float(portal['x1'])},{float(portal['y1'])},{float(portal['z1'])}:"
            f"{float(portal['x2'])},{float(portal['y2'])},{float(portal['z2'])}"
        )
        portals[portal["id"]] = {
            "action": {
                "type": "multiverse-destination",
                "value": f"w:{portal['destination']}",
            },
            "check-destination-safety": True,
            "entry-fee": {"currency": "AIR", "price": 0.0},
            "location": location,
            "message": {
                "action-success": "@disabled",
                "no-permission": "@default",
            },
            "owner": "",
            "safe-teleport": True,
            "teleport-non-players": False,
            "version": 1.3,
        }
    header = (
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.\n"
        "# Multiverse-Portals 5.3.0 physical portals at the spawn hubs: outgoing\n"
        "# portals from community and one return portal per other playable overworld.\n"
        "# config-copy replaces this file in /data/plugins/Multiverse-Portals/portals.yml\n"
        "# on every pod start; each portal's location is its portal-block interior\n"
        "# (world:minX,minY,minZ:maxX,maxY,maxZ), matching bootstrap/spawn*.txt.\n"
    )
    return header + yaml.safe_dump(
        {"portals": portals}, allow_unicode=True, sort_keys=False, width=1000
    )


def _render_worldguard_regions(
    map_doc: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, str]:
    spawn = map_doc.get("spawn") or {}
    entries: list[tuple[str, int, int, int]] = []
    if spawn:
        entries.append(
            (
                str(spawn["world"]),
                int(spawn["x"]),
                int(spawn["z"]),
                int(spawn.get("protection_radius", int(spawn["radius"]) + 1)),
            )
        )
    for hub in _world_spawn_hubs(map_doc, rows):
        entries.append(
            (hub["world"], hub["x"], hub["z"], hub["protection_radius"])
        )
    files: dict[str, str] = {}
    farm_base = _farm_base(rows)
    for world, cx, cz, radius in entries:
        regions: dict[str, Any] = {
            "spawn": {
                "type": "cuboid",
                "min": {"x": cx - radius, "y": -64, "z": cz - radius},
                "max": {"x": cx + radius, "y": 320, "z": cz + radius},
                "priority": 0,
                "flags": {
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
                    "enderman-grief": "deny",
                    "wither-damage": "deny",
                },
                "owners": {},
                "members": {},
            }
        }
        if world == farm_base:
            # Keep the farm overworld's global mailbox command filter in the
            # managed regions.yml; config-copy overwrites this file each pod
            # start, so it must carry both regions, not only the spawn one.
            regions["__global__"] = {
                "type": "global",
                "priority": 0,
                "flags": {"blocked-cmds": BLOCKED_MAILBOX_COMMANDS.split(",")},
                "owners": {},
                "members": {},
            }
        data = {"regions": regions}
        header = (
            "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/map.yml.\n"
            f"# WorldGuard 7.0.19 spawn protection region for the {world} overworld.\n"
            "# config-copy replaces this file in\n"
            f"# /data/plugins/WorldGuard/worlds/{world}/regions.yml on every pod start.\n"
            "# Build/break/use/chests, PvP, damage and mob griefing are denied; `use` stays\n"
            "# allowed so players can read the guide lecterns, and `invincible` keeps the\n"
            "# spawn safe. Operators with WorldGuard bypass remain exempt.\n"
        )
        files[f"config/plugins/WorldGuard/worlds/{world}/regions.yml"] = (
            header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000)
        )
    return files


def _read_templates_ok() -> None:
    for path in (
        TEMPLATES / "MailboxGUI/config.yml",
        TEMPLATES / "GravesX/grave.yml",
        TEMPLATES / "HiddenOre/hiddenore.toml",
    ):
        if not path.is_file():
            raise FileNotFoundError(path)


def expected_files(
    map_doc: dict[str, Any] | None = None,
    guide_doc: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return every generated file as chart-relative path -> UTF-8 text."""
    if map_doc is None:
        map_doc = _load_yaml(CHART / "automation/map.yml")
    if guide_doc is None:
        guide_doc = _load_yaml(CHART / "automation/guide.yml")
    _read_templates_ok()
    rows = _world_rows(map_doc)
    files: dict[str, str] = {
        "bootstrap/worlds.txt": _render_worlds(map_doc, rows),
        "bootstrap/towny-worlds.txt": _render_towny_worlds(rows),
        "bootstrap/luckperms.txt": _render_luckperms(map_doc, rows),
        "bootstrap/farm-spawn.txt": _render_farm_spawn(map_doc, rows),
        "bootstrap/spawn.txt": _render_spawn(map_doc, rows),
        "bootstrap/world-spawns.txt": _render_world_spawns(map_doc, rows),
        "bootstrap/docs-signs.txt": _render_signs(guide_doc, rows, map_doc),
        "config/plugins/Multiverse-Inventories/groups.yml": _render_inventory_groups(rows),
        "config/plugins/Multiverse-NetherPortals/links.yml": _render_portal_links(rows),
        "config/plugins/Multiverse-Portals/portals.yml": _render_multiverse_portals(map_doc, rows),
        "config/plugins/MailboxGUI/config.yml": _render_mailbox_config(rows),
        "config/plugins/GravesX/config/grave.yml": _render_grave_config(rows),
        "config/plugins/Strings/channels.yml": _render_strings_channels(rows),
    }
    files.update(_render_worldguard_regions(map_doc, rows))
    files[HIDDENORE_CONFIG] = _render_hiddenore_config(rows)
    files.update(_render_guide_files(guide_doc, _farm_base(rows)))
    return files


def _managed_paths() -> list[pathlib.Path]:
    paths = [CHART / rel for rel in GENERATED_TOP_LEVEL]
    for tree in GENERATED_TREES:
        root = CHART / tree
        if root.is_dir():
            paths.extend(path for path in root.rglob("*") if path.is_file())
    return sorted(paths)


def check() -> list[str]:
    expected = expected_files()
    problems: list[str] = []
    for rel, text in expected.items():
        path = CHART / rel
        if not path.is_file():
            problems.append(f"missing: {rel}")
        elif path.read_text(encoding="utf-8") != text:
            problems.append(f"out of date: {rel}")
    known = {CHART / rel for rel in expected}
    for path in _managed_paths():
        if path not in known:
            problems.append(f"unexpected generated file: {path.relative_to(CHART).as_posix()}")
    return problems


def render() -> int:
    expected = expected_files()
    for tree in GENERATED_TREES:
        root = CHART / tree
        if root.exists():
            shutil.rmtree(root)
    for rel, text in expected.items():
        path = CHART / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        # Preserve CRLF in no file: generated files are UTF-8/LF.
        path.write_text(text, encoding="utf-8", newline="\n")
    print(f"rendered {len(expected)} generated files")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("render", "check"))
    args = parser.parse_args(argv)
    if args.action == "render":
        return render()
    problems = check()
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    print("generated Minecraft files are up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
