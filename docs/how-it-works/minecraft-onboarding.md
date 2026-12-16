# Rejoindre le serveur Minecraft : guide du joueur

> **In one line.** Version, adresse, accès et règles pour rejoindre la bêta du serveur Minecraft
> Ashulab.
>
> **Use it when** vous voulez jouer sur le serveur, demander l'accès en whitelist ou savoir quels
> mods client sont acceptés · **Verified** 2026-12-16 · **Kind:** how-to
>
> **Sources** `cluster/helm/minecraft/minecraft-server/values.yaml`,
> `cluster/helm/minecraft/minecraft-server/automation/guide.yml`, `docs/how-it-works/minecraft.md`

## Se connecter

| Réglage | Valeur |
|---|---|
| Édition | Minecraft Java 26.2 (serveur Paper 26.2) |
| Adresse | `minecraft.ashuvidz.com` |
| Port | `25565` (port par défaut) |

Le serveur utilise l'authentification Microsoft officielle (mode en ligne) : un compte Minecraft
Java légitime est obligatoire. Aucun mod client n'est nécessaire, le client vanilla suffit.

La bêta n'est pas encore ouverte au public : le serveur reste en liste blanche et rien ne répond
tant que la bêta n'est pas lancée. L'adresse et le port ci-dessus sont ceux à saisir dans
**Multijoueur → Ajouter un serveur** une fois l'ouverture annoncée.

## Demander l'accès

La bêta est uniquement sur liste blanche : un compte non listé ne peut pas rejoindre le serveur,
même avec la bonne adresse.

1. Rejoignez le Discord Ashulab et demandez l'accès avec votre nom de joueur Minecraft Java exact.
2. Un administrateur vous ajoute à la liste blanche et vous attribue votre groupe (ami, VIP,
   viewer ou admin).
3. Attendez la confirmation avant de vous connecter ; un compte non listé est refusé.

L'accès public reste un changement décidé par l'opérateur, jamais le réglage par défaut. Ne
partagez pas votre compte : chaque joueur se connecte avec le sien.

## Les règles en résumé

- **Lobby** (Amis, Communauté, VIP) : PvP interdit et inventaire conservé à la mort.
- **Ferme** : PvP autorisé dans la nature, parcelles protégées ; le propriétaire d'une parcelle
  peut activer le PvP dessus.
- **Constructions** : construisez uniquement dans les parcelles de votre ville ; les parcelles
  protègent les constructions et les coffres.
- **Villes** : chaque joueur peut fonder sa propre ville ; rejoindre une ville est volontaire.
  Quitter une ville remet ses parcelles à la ville.
- **Mondes** : chaque monde garde son propre Nether et son propre End ; les portails ne traversent
  pas d'un monde à l'autre.
- **Mort en ferme** : tout l'inventaire reste dans une tombe privée qui n'expire pas ; la moitié
  de l'expérience est perdue et l'autre moitié est rendue par la tombe.
- **Boîte aux lettres** : dans la ferme, `/mb send package` envoie un colis à vous-même ; dans un
  lobby, `/mb open` ouvre votre boîte aux lettres. Le lobby ne peut pas envoyer et la ferme ne peut
  pas ouvrir.
- **Économie et guerre** : il n'y a ni économie, ni impôts, ni guerre ; les réclamations ne
  peuvent pas être prises par un autre joueur.

Les règles complètes, les commandes et le détail des mondes sont dans
[le fonctionnement du serveur Minecraft](minecraft.md) et dans le guide en jeu `/trigger aide`.

## Mods client

- **Aucun mod n'est requis** : le serveur est entièrement jouable sur un client Minecraft vanilla.
- Les **mods côté client optionnels** (performance, confort, accessibilité) sont acceptés et
  encouragés.
- Un mod ou un modpack précis ne devient requis que sur une dérogation écrite de l'opérateur,
  enregistrée avant adoption.
- La voix par proximité (Simple Voice Chat) n'est pas installée : elle exigerait un mod client et
  un port UDP dédiés.

## Aide

En jeu, `/trigger aide` ouvre ou rouvre le guide français cliquable (connexion, règles, mondes,
villes, mort, boîte aux lettres, commandes). Pour toute question, demande d'accès ou signalement,
passez par le Discord Ashulab.
