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
import pathlib
import re
import shutil
import sys
from typing import Any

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
    "bootstrap/docs-signs.txt",
    "config/plugins/Multiverse-Inventories/groups.yml",
    "config/plugins/Multiverse-NetherPortals/links.yml",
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
    farm_base = next(row["base"] for row in rows if row["kind"] == "farm")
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
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _render_signs(guide_doc: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    valid_worlds = {row["id"] for row in rows}
    lines = [
        "# GENERATED by `python3 hack/minecraft_automation.py render` from automation/guide.yml.",
        "# Player-run list: never send these over RCON. A vanilla /setblock command",
        "# acts in the sender's current Multiverse world, so an in-game admin runs",
        "# each line's block standing in the named overworld after choosing the safe",
        "# spot at spawn. Coordinates are explicit because spawn depends on the map.",
    ]
    commands: list[str] = []
    for index, sign in enumerate(guide_doc.get("signs") or []):
        world = str(sign.get("world", ""))
        if world not in valid_worlds:
            raise ValueError(f"sign {index} names unknown world {world!r}")
        if "dimension" in sign and sign["dimension"] in ("nether", "end"):
            raise ValueError("signs must be in overworld worlds; use a numeric Y position")
        if world not in {row["base"] for row in rows if row["dimension"] == "normal"}:
            raise ValueError(
                f"sign {index} must name an overworld base world: {world!r}"
            )
        x, y, z = (int(sign[key]) for key in ("x", "y", "z"))
        rotation = int(sign.get("rotation", 0))
        if not 0 <= rotation <= 15:
            raise ValueError(f"sign {index} rotation must be 0-15")
        material = str(sign.get("material", "oak_sign"))
        if not re.fullmatch(r"[a-z0-9_]+_sign", material):
            raise ValueError(f"sign {index} has invalid sign material {material!r}")
        raw_lines = [str(line) for line in (sign.get("lines") or [])]
        if not 1 <= len(raw_lines) <= 4:
            raise ValueError(f"sign {index} must have 1 to 4 lines")
        while len(raw_lines) < 4:
            raw_lines.append("")
        messages = []
        for line in raw_lines:
            component = json.dumps(
                {"text": line}, ensure_ascii=False, separators=(",", ":")
            )
            messages.append(_snbt_string(component))
        commands.append(
            f"/setblock {x} {y} {z} {material}[rotation={rotation}]"
            f"{{front_text:{{messages:[{','.join(messages)}]}}}}"
        )
    if not commands:
        lines.append("# No signs configured yet (signs: [] in automation/guide.yml).")
    else:
        for sign in guide_doc.get("signs") or []:
            lines.append(f"# Sign world: {sign['world']} (run this block as an in-game admin in that world).")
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


def _guide_line_component(line: Any, farm_base: str = "farm_s1") -> dict[str, Any]:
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
        return component
    return _text_component(str(line).replace("{farm}", farm_base), "white")


def _render_guide_files(
    guide_doc: dict[str, Any], farm_base: str = "farm_s1"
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
- `bootstrap/docs-signs.txt` place les panneaux déclarés dans
  `automation/guide.yml` avec `/setblock` ; les coordonnées sont explicites car
  le point de spawn sûr dépend de la carte générée.

Le pack est copié avec tous les autres datapacks dans
`/data/world/datapacks/guide` à chaque démarrage du pod (idempotent).
"""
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
        "bootstrap/docs-signs.txt": _render_signs(guide_doc, rows),
        "config/plugins/Multiverse-Inventories/groups.yml": _render_inventory_groups(rows),
        "config/plugins/Multiverse-NetherPortals/links.yml": _render_portal_links(rows),
        "config/plugins/MailboxGUI/config.yml": _render_mailbox_config(rows),
        "config/plugins/GravesX/config/grave.yml": _render_grave_config(rows),
        "config/plugins/Strings/channels.yml": _render_strings_channels(rows),
    }
    files[HIDDENORE_CONFIG] = _render_hiddenore_config(rows)
    farm_base = next(row["base"] for row in rows if row["kind"] == "farm")
    files.update(_render_guide_files(guide_doc, farm_base))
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
