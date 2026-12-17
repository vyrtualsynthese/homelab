ashulab-26.3-fabric-1.0.0.mrpack — Modrinth modpack for Prism Launcher
====================================================================

Optional client pack for the Ashulab Minecraft 26.3 server, linked from
docs/how-it-works/minecraft-onboarding.md. The server stays playable on a
vanilla client; this pack only saves a visitor the manual setup.

Contents, taken from the operator's Prism Launcher instance "26.3 Fabric"
(Minecraft 26.3, Fabric Loader 0.20.1):

- 29 client mods, each pinned by its exact Modrinth version file
  (sha1/sha512 in modrinth.index.json, downloaded from cdn.modrinth.com).
- overrides/config/: the instance's mod configs, including iris.properties
  (Complementary Reimagined enabled).
- overrides/shaderpacks/ComplementaryReimagined_r5.10.1.zip.
- overrides/resourcepacks/Traduction FR des mods/.
- overrides/options.txt: the instance's options with lang:fr_fr, guiScale:3,
  fullscreen:true and overrideWidth/overrideHeight 2560x1440.
- overrides/servers.dat: a single pre-filled entry, Ashulab —
  minecraft.ashuvidz.com (gzip NBT).

To publish a new pack version, copy the updated files from the Prism instance,
resolve every mod jar's sha1 through the Modrinth API
(https://api.modrinth.com/v2/version_file/<sha1>?algorithm=sha1), repackage as
a .mrpack, and update the version and links in the onboarding page and in
hack/tests/test_minecraft_chart.py.
