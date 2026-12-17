# guide — aide en jeu (Paper 26.3)

Datapack serveur généré depuis `automation/guide.yml`. Il ne demande aucun mod
client et n'ajoute aucun plugin Java.

- À la première connexion d'un joueur, le pack envoie le message de bienvenue
  puis ouvre le menu.
- `/trigger aide` ouvre le menu ; les boutons cliquables lancent
  `/trigger aide set <page>` pour afficher les pages en français, et les
  commandes de jeu sont cliquables pour remplir le chat (`suggest_command`).
- Les pages sont : `menu`, `premiers_pas`, `connexion`, `regles`, `mondes`, `claims`, `mort`, `ressources`, `commandes`.
- `bootstrap/docs-signs.txt` place les panneaux et les pupitres (livre écrit
  généré depuis les pages ci-dessus) déclarés dans `automation/guide.yml` avec
  `execute in minecraft:<monde> run setblock` ; les coordonnées sont explicites
  car ils reposent sur le spawn bâti par `bootstrap/spawn.txt`.

Le pack est copié avec tous les autres datapacks dans
`/data/world/datapacks/guide` à chaque démarrage du pod (idempotent).
