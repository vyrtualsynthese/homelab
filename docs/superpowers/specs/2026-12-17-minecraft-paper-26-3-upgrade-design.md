# Minecraft Paper 26.3 upgrade and Ore-Control replacement — design

> **Kind:** design · **Status:** approved by the operator on 2026-12-17

## Why

`cluster/helm/minecraft/minecraft-server` pinned Paper `26.2` (build 135) while `26.3` (build 277,
channel STABLE) is the latest stable Paper release; `26.4` has only ALPHA builds. The itzg server
image (`2026.12.0`) and `mc-monitor` (`1.22.0`) are already latest, so the upgrade moves the Paper
version, its managed defaults, the datapack format and plugin compatibility.

On Paper 26.3 the pinned Ore-Control `2026.08.23` fails to enable
(`NoClassDefFoundError: net/minecraft/world/level/levelgen/feature/configurations/FeatureConfiguration`).
Upstream has no newer release and issue #59 ("26.3 Compatability") is open with no maintainer reply.

## What was considered

- **Wait for Ore-Control 26.3** — rejected: the chart would stay on 26.2 while the plugin is dormant
  (last code commit 2026-07-05).
- **Pre-generate + WorldEdit ore replacement** — WorldEdit 7.4.6 (GPL-3.0, already pinned) supports
  `//world` from console, but every lobby world would need a mandatory pre-generation pass and a
  strip pass on every border growth; heavy and operationally fragile.
- **HiddenOre 1.6.3 ore-removal** (chosen) — GPL-3.0, `github.com/VolmitSoftware/HiddenOre`, active
  (commit 2026-12-11 supports 26.4), Hangar publishes 26.1.2–26.3 builds. Its `ore-removal`
  populator replaces the nineteen vanilla ore blocks (coal, copper, iron, gold, diamond, redstone,
  lapis, emerald and deepslate forms, nether gold/quartz, ancient debris) with stone, deepslate or
  netherrack in newly generated chunks, with per-world exceptions. It booted cleanly on a disposable
  Paper 26.3-277 server with our managed configs and plugins. Trade-offs accepted: young project
  (2 stars, 15 Hangar downloads) and the eleven non-ore `minecraft:ore_*` features (andesite,
  diorite, granite, tuff, dirt, gravel, clay, magma, soul sand, infested stone, blackstone) generate
  again in lobby worlds; Ore-Control had disabled all 40.

## Design

- `env.VERSION` `26.2` → `26.3`. Managed `config/config/paper-global.yml` and
  `paper-world-defaults.yml` are re-diffed to the Paper 26.3-277 generated defaults: remove the two
  deleted keys, add the new keys, rename the map cursor keys, keep the chart's packet-limiter
  overrides and anti-xray policy. `_version` stays 31.
- Data pack format `107` → `121` (`min_format [121, 0]`, `max_format 121`) for both `guide` and
  `lobby-strip`, verified from the 26.3 server's `version.json` (`data_major 121`, `data_minor 0`).
- Replace Ore-Control with HiddenOre 1.6.3: remove the 369-file Ore-Control config tree and its
  `plugins` manifest entry; add `config/plugins/HiddenOre/hiddenore.toml`, generated from `automation/map.yml` through
  `automation/templates/HiddenOre/hiddenore.toml`. The config enables `ore-removal`, leaves the
  global policy off (`default = false`) and lists the nine lobby world keys as exceptions with
  `default = true`, so `farm_s1*` and future seasons keep vanilla ores. The mining reward/vein
  pipeline stays inert: only unbreakable bedrock is a managed block and the single drop rule is a
  zero-chance command rule (the plugin's loader requires one of each).
- Other twenty plugin pins stay as they are; all enabled on the Paper 26.3 boot. Guide, onboarding,
  exposure and moderation text move to 26.3 where they state the running version; dated 26.2
  rehearsals remain recorded as historical evidence.

## Verification

- `helm lint`, `helm template` + `kubeconform`, `hack/check-charts.sh --only minecraft`,
  `hack/check-app-version.sh`, `hack/check-exposure.sh --only minecraft`.
- Full `hack/tests` suite and `hack/check-docs.sh`.
- Disposable Paper 26.3-277 boot with all 21 pinned plugins and the managed config tree: no plugin
  disabled or errored; HiddenOre reports ore replacement enabled.
- Generated-chunk probe: WorldEdit `//count` of the nineteen ore blocks over the same box returned
  `0` in `friends` and `277292` in `farm_s1`.
