# lobby-strip — neutralisation du worldgen des mondes lobby (Paper 26.2)

Datapack côté serveur uniquement, sans mod client ni plugin Java. Le conteneur
d'init le copie dans `datapacks/lobby-strip` de `friends`, `community` et `vip`
avant la première génération ; il n'est jamais copié dans `farm_s1*`.

## Format

- `pack.mcmeta` utilise le format 26.2 : `min_format: [107, 1]`,
  `max_format: 107`, identique aux packs intégrés du client 26.2
  (`version.json` : `data_major: 107`, `data_minor: 1`).

## Ensembles de structures neutralisés (les 20 de vanilla 26.2)

Chaque fichier `data/minecraft/worldgen/structure_set/*.json` remplace la liste
`structures` par `[]` et garde un placement `random_spread` minimal valide.

- `ancient_cities` (`minecraft:ancient_city`)
- `buried_treasures` (`minecraft:buried_treasure`)
- `desert_pyramids` (`minecraft:desert_pyramid`)
- `end_cities` (`minecraft:end_city`)
- `igloos` (`minecraft:igloo`)
- `jungle_temples` (`minecraft:jungle_pyramid`)
- `mineshafts` (`minecraft:mineshaft`, `minecraft:mineshaft_mesa`)
- `nether_complexes` (`minecraft:fortress`, `minecraft:bastion_remnant`)
- `nether_fossils` (`minecraft:nether_fossil`)
- `ocean_monuments` (`minecraft:monument`)
- `ocean_ruins` (`minecraft:ocean_ruin_cold`, `minecraft:ocean_ruin_warm`)
- `pillager_outposts` (`minecraft:pillager_outpost`)
- `ruined_portals` (les 7 variantes `minecraft:ruined_portal*`)
- `shipwrecks` (`minecraft:shipwreck`, `minecraft:shipwreck_beached`)
- `strongholds` (`minecraft:stronghold`)
- `swamp_huts` (`minecraft:swamp_hut`)
- `trail_ruins` (`minecraft:trail_ruins`)
- `trial_chambers` (`minecraft:trial_chambers`)
- `villages` (`minecraft:village_plains`, `village_desert`, `village_savanna`,
  `village_snowy`, `village_taiga`)
- `woodland_mansions` (`minecraft:mansion`)

Aucun coffre de loot, spawner ou village ne peut donc être généré par structure
dans les dimensions lobby (overworld, Nether, End).

## Fonctionnalités de ressources neutralisées

Le datapack définit `lobby_strip:no_op` (`minecraft:no_op`) et remplace chaque
`placed_feature` ci-dessous par ce no-op avec un placement `count: 0`, donc
jamais exécuté :

- Minerais et ressources : `ore_ancient_debris_large`, `ore_debris_small`,
  `ore_coal_lower`, `ore_coal_upper`, `ore_copper`, `ore_copper_large`,
  `ore_diamond`, `ore_diamond_buried`, `ore_diamond_large`,
  `ore_diamond_medium`, `ore_emerald`, `ore_gold`, `ore_gold_deltas`,
  `ore_gold_extra`, `ore_gold_lower`, `ore_gold_nether`, `ore_iron_middle`,
  `ore_iron_small`, `ore_iron_upper`, `ore_lapis`, `ore_lapis_buried`,
  `ore_quartz_deltas`, `ore_quartz_nether`, `ore_redstone`,
  `ore_redstone_lower`, `ore_infested`
- Coffres/spawners de donjon : `monster_room`, `monster_room_deep`
  (`minecraft:monster_room`, le « dungeon » vanilla)
- Fossiles porteurs de minerai : `fossil_lower`, `fossil_upper`
  (`fossil_coal`, `fossil_diamonds`)

Liste blanche documentée de features de terrain naturel **conservées** (non
surchargées) : `ore_andesite_lower`, `ore_andesite_upper`,
`ore_diorite_lower`, `ore_diorite_upper`, `ore_granite_lower`,
`ore_granite_upper`, `ore_dirt`, `ore_gravel`, `ore_clay`, `ore_tuff`,
`ore_blackstone`, `ore_gravel_nether`, `ore_magma`, `ore_soul_sand`, ainsi que
les arbres, `disk_sand`/`disk_gravel`/`disk_clay`, sources, végétation,
`amethyst_geode` et `desert_well`, qui ne donnent ni minerai ni loot.

## Villageois : apparition et guérison

- **Apparition (datapack)** : les 66 fichiers `data/minecraft/worldgen/biome/`
  de vanilla 26.2 sont surchargés ; l'entrée `minecraft:zombie_villager` est
  retirée de `spawners` dans les 53 biomes qui la déclarent, et les références
  aux features neutralisées sont retirées de `features`. Les arbres, le terrain
  et les autres créatures restent inchangés.
- **Guérison (plugin NoCure 1.2.1)** : `config/plugins/NoCure/config.yml` ne
  contient que le bloc `notifications` du jar. NoCure est global, sans filtre de
  monde : il annule la pomme d'or sur un villageois zombie, le suivi de
  faiblesse et l'événement `EntityTransformEvent` `CURED` dans tous les mondes,
  donc dans les lobbies **et** dans `farm_s1`. Impact ferme : la guérison de
  villageois zombies est aussi bloquée en ferme ; les villageois de ferme
  viennent des villages générés (le datapack n'y est pas copié) ou d'un ajout
  administrateur. Décision à revoir si NoCure ajoute un filtre par monde.
  `notifications.operators: false` évite d'envoyer aux joueurs le message
  anglais codé en dur dans 1.2.1 ; la ligne reste dans la console. Écart de
  traduction française à proposer en revue bêta.

## Anciens chunks : remise à zéro obligatoire

Le datapack n'agit qu'à la génération de chunks neufs. Tout monde lobby déjà
généré sans lui (ou avec un ancien monde repris) conserve ses minerais, villages
et coffres dans les chunks existants : il doit être supprimé/régénéré, puis
vérifié avec une nouvelle génération avant la bêta.
