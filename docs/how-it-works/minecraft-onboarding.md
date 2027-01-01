# Rejoindre le serveur Minecraft : guide du joueur

> **In one line.** Version, adresse, accès et règles pour rejoindre la bêta du serveur Minecraft
> Ashulab.
>
> **Use it when** vous voulez jouer sur le serveur, demander l'accès en whitelist ou savoir quels
> mods client sont acceptés · **Verified** pending — written 2026-12-17 from the Prism instance
> « 26.3 Fabric » and the pack index; the clean Windows account check is still to run ·
> **Kind:** how-to
>
> **Sources** `cluster/helm/minecraft/minecraft-server/values.yaml`,
> `cluster/helm/minecraft/minecraft-server/automation/map.yml`,
> `cluster/helm/minecraft/minecraft-server/automation/guide.yml`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/spawn.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/world-spawns.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/docs-signs.txt`,
> `docs/how-it-works/minecraft.md`,
> `docs/assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack`

## Se connecter

| Réglage | Valeur |
|---|---|
| Édition | Minecraft Java 26.3 (serveur Paper 26.3) |
| Adresse | `minecraft.ashuvidz.com` |
| Port | `25565` (port par défaut) |

Le serveur utilise l'authentification Microsoft officielle (mode en ligne) : un compte Minecraft
Java légitime est obligatoire. Aucun mod client n'est nécessaire, le client vanilla suffit.

La bêta n'est pas encore ouverte au public : le serveur reste en liste blanche et rien ne répond
tant que la bêta n'est pas lancée. L'adresse et le port ci-dessus sont ceux à saisir dans
**Multijoueur → Ajouter un serveur** une fois l'ouverture annoncée.

Page publique (FR/EN) : <https://ashuvidz.com/minecraft/> — à partager avec les viewers ; ce guide
interne reste la référence.

## Demander l'accès

La bêta est uniquement sur liste blanche : un compte non listé ne peut pas rejoindre le serveur,
même avec la bonne adresse.

1. Rejoignez le Discord Ashulab et demandez l'accès avec votre nom de joueur Minecraft Java exact.
2. Un administrateur vous ajoute à la liste blanche et vous attribue votre groupe (ami, VIP,
   viewer ou admin).
3. Attendez la confirmation avant de vous connecter ; un compte non listé est refusé.

L'accès public reste un changement décidé par l'opérateur, jamais le réglage par défaut. Ne
partagez pas votre compte : chaque joueur se connecte avec le sien.

## À l'arrivée au spawn

Vous apparaissez dans le lobby **Communauté**, sur la place du spawn (`0.5, 72, 0.5`, face au
sud), au cœur d'une presqu'île paysagée : la place et les allées en pierre taillée dominent des
talus d'herbe, des arbres et des terrasses de sable qui descendent vers l'eau. Des panneaux
français rappellent le guide (`/trigger aide`), la création de ville (`/town new <nom>`), la
réclamation de parcelle (`/plot claim`), le voyage vers la ferme (`/mvtp farm_s1`), les règles
(`/rules`) et l'aide (`/helpop`). Deux pupitres portent un livre écrit avec le guide complet
(connexion, site, Discord, règles, mondes, parcelles, tombe, boîte aux lettres et commandes). Les
portails du Nether et de l'End sont sur les allées est et ouest ; chacun relie Communauté à son
propre Nether ou End. Au nord, le tribunal des portails mène vers les mondes **Amis**, **VIP** et
**Ferme** : chaque destination a son propre spawn organisé et un portail de retour vers
Communauté. Chaque spawn est une zone protégée (pas de construction, de casse, de coffre, de PvP
ni de dégâts).

La bêta peut être remise à zéro à tout moment avant la sortie : rien de ce que vous construisez
pendant la bêta n'est garanti permanent. Le site public est
[ashuvidz.com/minecraft](https://ashuvidz.com/minecraft/).

## Les règles en résumé

- **Lobby** (Amis, Communauté, VIP) : PvP interdit et inventaire conservé à la mort.
- **Ferme** : PvP autorisé dans la nature, parcelles protégées ; le propriétaire d'une parcelle
  peut activer le PvP dessus.
- **Constructions** : construisez uniquement dans les parcelles de votre ville ; les parcelles
  protègent les constructions et les coffres.
- **Villes** : chaque joueur peut fonder sa propre ville ; rejoindre une ville est volontaire.
  Quitter une ville remet ses parcelles à la ville.
- **Mondes** : chaque monde garde son propre Nether et son propre End ; les portails du Nether et
  de l'End ne traversent pas d'un monde à l'autre. Les portails du tribunal du spawn relient
  Communauté à Amis, VIP et Ferme ; le portail de chaque spawn ramène à Communauté.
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

## Modpack Prism : rejoindre en un clic (optionnel)

Le modpack client est **entièrement optionnel** : le serveur reste jouable sur un client vanilla.
Pour ceux qui veulent les mods de confort et de performance, le shader et les réglages déjà prêts,
le pack « Ashulab 26.3 Fabric » reprend l'instance Prism « 26.3 Fabric » : 29 mods côté client
(performance, carte Xaero, Jade, Zoomify, etc.), le shader Complementary Reimagined, l'interface en
français (`fr_fr`), la résolution 2560×1440 en plein écran, les touches par défaut et l'entrée du
serveur déjà enregistrée.

- **[Importer dans Prism Launcher](prismlauncher://import?url=https%3A%2F%2Fdocs.kub.internal%2Fhomelab%2Fdevelop%2Fassets%2Fminecraft%2Fashulab-26.3-fabric-1.0.0.mrpack)** :
  ouvre Prism Launcher et crée l'instance prête à jouer.
- **[Télécharger le modpack (.mrpack)](../assets/minecraft/ashulab-26.3-fabric-1.0.0.mrpack)** :
  solution de repli si le bouton d'import ne s'ouvre pas (Prism Launcher → **Add Instance** →
  **Import** → choisir le fichier).

### Installer et rejoindre, étape par étape

1. Installez [Prism Launcher](https://prismlauncher.org/download/) (Windows, macOS ou Linux) et
   ouvrez-le une première fois.
2. Connectez-vous dans Prism avec un compte Microsoft qui possède **Minecraft Java Edition**
   (l'authentification du serveur est en mode en ligne).
3. Cliquez sur **Importer dans Prism Launcher** ci-dessus, ou téléchargez le fichier `.mrpack` et
   ouvrez-le depuis Prism (**Add Instance** → **Import**). L'instance « 26.3 Fabric » est créée
   avec ses mods, son shader et ses réglages.
4. Lancez l'instance « 26.3 Fabric ». Le premier lancement télécharge Minecraft 26.3, Fabric Loader
   et les mods depuis Modrinth : il faut une connexion internet et quelques minutes.
5. Dans **Multijoueur**, l'entrée `Ashulab` (`minecraft.ashuvidz.com`) est déjà là : connectez-vous
   une fois votre compte ajouté à la liste blanche.

L'interface du jeu est en français (`lang:fr_fr`). La plupart des mods fournissent leurs propres
traductions françaises et suivent la langue du jeu ; quelques mods sans fichier français restent en
anglais.

## Aide

En jeu, `/trigger aide` ouvre ou rouvre le guide français cliquable. La page **Premiers pas**
donne les sept étapes des dix premières minutes (se connecter, fonder sa ville, réclamer une
parcelle, aller dans la ferme, mort, boîte aux lettres, aide) ; les pages **Connexion**,
**Règles**, **Les mondes**, **Villes et parcelles**, **Mort et tombe**, **Boîte aux lettres** et
**Commandes utiles** complètent la référence. Les lignes de commande sont cliquables pour remplir
le chat (`/mvtp farm_s1`, `/mvtp community`, `/town new`, `/plot claim`, `/mb send package`,
`/mb open`, `/helpop`) : le joueur relit la commande puis appuie sur Entrée.

Les mêmes contenus sont publiés sur le site :
[Premiers pas en 10 minutes](https://ashuvidz.com/minecraft/premiers-pas/) et
[Guide complet](https://ashuvidz.com/minecraft/guide/), reliés depuis
[la page Minecraft](https://ashuvidz.com/minecraft/). Pour toute question, demande d'accès ou
signalement, passez par le Discord Ashulab.
