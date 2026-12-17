# Minecraft Paper 26.3 upgrade and Ore-Control replacement — plan

## Task 1: Paper 26.3 and managed defaults

- `values.yaml`: `VERSION: "26.3"`; update the plugin comment to HiddenOre and the accepted
  non-ore blob change.
- Re-diff `config/config/paper-global.yml` and `paper-world-defaults.yml` against the defaults a
  local Paper 26.3-277 run generated; keep packet-limiter overrides and anti-xray.
- Update data pack format to 121 in `hack/minecraft_automation.py`, the guide/lobby-strip
  `pack.mcmeta` and their READMEs; render generated files.
- Update guide/onboarding/exposure version strings and chart tests that assert them.

## Task 2: Replace Ore-Control with HiddenOre 1.6.3

- Delete `config/plugins/Ore-Control/` and its `.gitignore` exceptions.
- Add `automation/templates/HiddenOre/hiddenore.toml`; add `_render_hiddenore_config` and
  `HIDDENORE_CONFIG` to `hack/minecraft_automation.py`; remove the Ore-Control tree renderer.
- Pin HiddenOre 1.6.3 Hangar CDN URL and SHA-256 `9dfa2002…1ed6` in the `values.yaml` `plugins`
  manifest (the boot-time SHA check), the README plugin table and the chart test.
- Rewrite the chart test to assert the HiddenOre config has global `default = false`, the nine
  lobby exceptions, an inert reward pipeline and no Ore-Control URL; update automation tests and the
  init-copy assertion.
- Update README, `docs/how-it-works/minecraft.md`, moderation runbook, chart notes and the French
  lobby-strip README to describe HiddenOre and record the eleven non-ore blobs that return.

## Task 3: Verify

- Local Paper 26.3-277 boot with all 21 pinned plugins and the managed configs; no plugin disabled.
- WorldEdit ore-block count on generated lobby (`friends` = 0) vs farm (`farm_s1` = 277292).
- Run `helm lint`, `helm template` + `kubeconform`, `hack/check-charts.sh --only minecraft`,
  `hack/check-app-version.sh`, `hack/check-exposure.sh --only minecraft`, the full `hack/tests`
  suite and `hack/check-docs.sh`.

## Task 4: Hand over

- Commit on `feature/minecraft-upgrade`, push, open a PR against `develop`.
- Move card #1705 to `Validation` with the handover comment and memory summary.
