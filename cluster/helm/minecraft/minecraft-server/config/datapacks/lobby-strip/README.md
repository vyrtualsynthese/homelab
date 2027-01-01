# lobby-strip — retrait global des donjons (Paper 26.3)

Datapack serveur minimal, sans mod client ni plugin Java. Il ne contient que
le retrait de la fonctionnalité de donjon `monster_room` :

- `pack.mcmeta` : format 26.3 (`min_format: [121, 0]`, `max_format: 121`,
  identique aux packs intégrés du client 26.3 : `data_major: 121`,
  `data_minor: 0`).
- `data/minecraft/worldgen/configured_feature/monster_room.json` :
  `minecraft:monster_room` remplacé par `minecraft:no_op`.
- `data/minecraft/worldgen/placed_feature/monster_room.json` et
  `monster_room_deep.json` : feature pointée sur `minecraft:monster_room`
  (devenue no-op) avec un placement `minecraft:count` à 0.

## Portée et limites acceptées

- Paper charge les datapacks depuis la sauvegarde primaire : le pack est copié
  à chaque démarrage (idempotent) dans `/data/world/datapacks/lobby-strip` par
  le conteneur d'init `config-copy`, sans jamais toucher aux fichiers de région.
  Il s'applique à **tous** les mondes du serveur dans les chunks neufs.
- **Coût accepté en ferme** : `farm_s1`, `farm_s1_nether` et `farm_s1_the_end`
  perdent aussi les donjons (`monster_room`, coffres et spawners). La ferme
  conserve comme sources les villages, mineshafts, forteresses, bastions,
  chambres d'épreuve, cités antiques et cités de l'End (voir ci-dessous).
- **Structures lobby** : les neuf mondes lobby (`friends`, `community`, `vip`
  et leurs `_nether`/`_the_end`) sont créés avec
  `/mv create <monde> <env> --no-structures` dans `bootstrap/worlds.txt`. Cela
  retire villages, chambres d'épreuve, mineshafts, strongholds, forteresses,
  bastions, cités de l'End et toutes les structures à loot côté lobby
  uniquement ; les mondes `farm_s1*` gardent leurs structures.
- **Minerais lobby** : le plugin `HiddenOre` 1.6.3 remplace les dix-neuf blocs
  de minerai vanilla (charbon, cuivre, fer, or, diamant, redstone, lapis,
  émeraude et leurs variantes deepslate, or du Nether, quartz du Nether,
  débris antiques) par de la pierre, du deepslate ou du netherrack dans les
  chunks nouvellement générés des neuf mondes lobby uniquement, via
  `config/plugins/HiddenOre/hiddenore.toml` (politique globale désactivée,
  exception par clé de monde lobby). La ferme `farm_s1*` et les saisons
  futures gardent les minerais par défaut. Les onze autres features
  `minecraft:ore_*` (andésite, diorite, granite, tuf, terre, gravier, argile,
  magma, sable des âmes, pierre infestée, blackstone) se génèrent de nouveau
  dans les mondes lobby : limite acceptée du remplacement d'Ore-Control.
  HiddenOre n'agit que sur les chunks neufs : la bêta doit inspecter des chunks
  neufs dans un overworld, un Nether et un End lobby (absence de minerais et de
  structures à butin) et dans `farm_s1*` (minerais présents) avant de valider
  la porte.
- **Villageois** : `NoCure` 1.2.1 bloque globalement la guérison des
  villageois zombies (`config/plugins/NoCure/config.yml`). Le lobby n'a plus de
  village via `--no-structures` et la guérison y est bloquée. Limite acceptée :
  `farm_s1` ne peut pas non plus guérir les villageois zombies ; les
  villageois de ferme viennent des villages générés ou d'un ajout
  administrateur.
- **Anciens chunks** : tout monde lobby déjà généré sans ces réglages
  (structures, minerais, donjons) doit être supprimé/régénéré et vérifié par
  une nouvelle génération avant la bêta ; les chunks existants conservent ce
  qu'ils ont généré.
