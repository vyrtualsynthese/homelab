# lobby-strip — retrait global des donjons (Paper 26.2)

Datapack serveur minimal, sans mod client ni plugin Java. Il ne contient que
le retrait de la fonctionnalité de donjon `monster_room` :

- `pack.mcmeta` : format 26.2 (`min_format: [107, 1]`, `max_format: 107`,
  identique aux packs intégrés du client 26.2 : `data_major: 107`,
  `data_minor: 1`).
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
- **Minerais lobby** : le plugin `Ore-Control` 2026.08.23 désactive les
  40 features `minecraft:ore_*` / `scattered_ore` dans les neuf mondes lobby
  uniquement via `config/plugins/Ore-Control/data/configs/<monde>/`. Aucun
  dossier de config pour `farm_s1*` : la ferme garde les minerais par défaut.
  La sémantique du chemin interne `world/minecraft` pour les dimensions
  Nether/End n'est pas vérifiée en direct : la bêta doit inspecter des chunks
  neufs dans un Nether et un End lobby (absence de minerais et de structures à
  butin) avant de valider la porte.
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
