# Déroulé de la démonstration — 12 minutes

Ce document sert pendant la séance : préparation, clics exacts, transitions, réponses correctes, plan de secours et débriefing.

Il y a deux écrans :
- **Ordinateur présentateur, projeté** : `https://<votre-domaine>/host`, connexion, puis la partie s’ouvre sur `/host/<id>`. C’est l’écran de jeu, avec une barre de commande discrète en bas à droite.
- **Second écran (facultatif)** : `https://<votre-domaine>/show/<CODE>`, en lecture seule.

Les élèves scannent le QR code, saisissent un pseudo et touchent A, B, C ou D.

## Raccourcis clavier (écran présentateur)

| Touche | Effet |
|---|---|
| **Espace** (ou → / Page suivante) | Action suivante : Démarrer → Lancer le chrono → Résultats → Classement → Question suivante → Podium (Révéler ×4) → Terminer |
| **L** | Verrouiller les réponses avant la fin du chrono |
| **F** | Plein écran |
| **P** | Panneau : passer une question, retirer une IA, joueurs (renommer, retirer), budget, minuteur de 12 min, revue |
| **C** | Afficher ou masquer la réplique suivante (visible uniquement par vous) |
| **R** | Montrer ou masquer la trace réelle de l’agent (question 04) |
| **M** | Couper ou rétablir le son |

Une pression ignorée n’est pas une erreur. Le serveur refuse les actions en double ou périmées, donc vous pouvez appuyer à nouveau.

## Préparation (la veille, puis 10 minutes avant)

**La veille**
1. Lancez `make check` (ou ouvrez `/host`) et vérifiez : base de données OK, URL publique HTTPS, et l’état du mode IA (`live` : fournisseurs configurés et plafond défini ; `replay` : enregistrement présent pour ce pack).
2. Avec un téléphone **en données mobiles (Wi-Fi coupé)**, scannez le QR, rejoignez, répondez, puis supprimez la partie de test (Revue → Supprimer).
3. Générez le secours hors ligne avec `make rehearsal` et copiez `build/rehearsal/rehearsal-*.html` sur l’ordinateur (clé USB ou bureau). Ce fichier contient les réponses : ne le diffusez pas.

**10 minutes avant**
1. Connectez-vous sur `/host`.
2. Choisissez le pack « Pack de répétition (annexe A) ».
3. Choisissez le mode IA. `live` : appels réels plafonnés. `replay` : exécution enregistrée. `simulation` : affichée « Simulation » et exclue des résultats. `human_only` : les IA ne jouent pas.
4. Cliquez sur **Créer la partie**, projetez, puis appuyez sur **F**.
5. Montez le son, ou appuyez sur **M** pour le couper.
6. Ouvrez le panneau (**P**) et cliquez sur **Démarrer le minuteur 12 min**.

## Déroulé minute par minute

Les durées de réponse sont fixées par le serveur. Le compte à rebours 3-2-1 précède chaque chrono.

| Temps | Écran | Vous faites | Vous dites (repère) |
|---|---|---|---|
| 0:00–1:00 | **Accueil** : QR, code, joueurs, 3 IA | Attendez que les noms s’affichent, puis **Espace** (Démarrer) | « Scannez, un pseudo suffit, aucun compte. Vous jouez contre trois IA. » |
| 1:00–2:45 | **01 · Abstract Reasoning** (30 s) | **Espace** pour lancer le chrono. Les résultats s’affichent seuls 2 s après la fin. **Espace** pour le classement, puis **Espace** | « Découvrez la règle à partir des exemples. » Puis : deux exemples suffisent-ils à fixer la règle ? |
| 2:45–4:30 | **02 · Compositional Generalization** (30 s) | Même séquence | « Vous connaissez A et B. Appliquez A, puis B. » Montrez l’étape intermédiaire. |
| 4:30–5:10 | **03 · Étape 1, Hypothèse initiale** (25 s, **non notée**) | **Espace** (chrono). À la fin, **rien n’est révélé**. **Espace** | « Plusieurs règles sont-elles encore possibles ? Indiquez votre confiance. » |
| 5:10–5:45 | **03 · Étape 2, Nouvel indice** (20 s) | **Espace** (chrono), puis **Espace** sans révélation | « Un nouvel exemple apparaît. Gardez-vous votre hypothèse ? » |
| 5:45–7:30 | **03 · Étape 3, Test inédit** (20 s), puis **la synthèse des trois étapes** | **Espace** (chrono). La synthèse s’affiche seule. **Espace** pour le classement, puis **Espace** | Comparez la première hypothèse, la révision et le transfert. |
| 7:30–9:30 | **04 · Augmented Intelligence** (30 s) | **Espace** (chrono). Aux résultats, **R** montre la trace réelle de l’agent. **Espace** pour le classement, puis **Espace** (Podium) | « Même modèle, avec et sans vérificateur. » Puis : « Sur quelles grilles le vérificateur a-t-il aidé ? Induit en erreur ? » |
| 9:30–10:15 | **Podium** 3 → 2 → 1, puis **Humains vs IA** | **Espace** ×4 | Félicitez le podium, puis lisez le résumé Humains vs IA. |
| 10:15–12:00 | **Débriefing** (ci-dessous) | **Espace** (Terminer) à la fin | |

Si vous êtes en retard : appuyez sur **L** dès que la plupart ont répondu. Le panneau (**P**) permet aussi de passer une question. Les questions passées sont marquées et exclues des calculs.

## Réponses correctes (pack de répétition, hash `fbc607fcb141`)

Ne les lisez pas à voix haute avant la révélation.

| Question | Réponse | Règle |
|---|---|---|
| 01 | **D ■** | rotation d’un quart de tour dans le sens horaire |
| 02 | **D ■** | rotation d’un quart de tour (horaire), puis échanger bleu et orange |
| 03 · étape 1 | non notée : **D ■ « Informations insuffisantes »** est la réponse qui reconnaît l’ambiguïté | deux règles restaient possibles |
| 03 · étape 2 | **B ◆** (garder l’objet orange) | garder le plus petit objet |
| 03 · étape 3 | **D ■** (garder l’objet vert) | garder le plus petit objet, avec d’autres couleurs et positions |
| 04 | **B ◆** | garder le plus grand objet, puis miroir gauche-droite, puis échanger bleu et orange |

Marques des options : ▲ A rouge · ◆ B bleu · ● C jaune · ■ D vert. Couleurs des grilles : 1 bleu, 2 orange, 3 vert, 4 violet (chiffres affichés dans les cases).

Pour un pack aléatoire, les réponses diffèrent. Elles sont consultables dans l’aperçu du pack sur `/host` (case « Afficher les réponses (ne pas projeter) », présentateur uniquement).

## Plan de secours

| Problème | Que faire |
|---|---|
| Une IA ne répond pas (délai, erreur, budget) | Rien : elle est marquée « Délai dépassé », « Erreur du fournisseur » ou « Indisponible », et la partie continue. Le panneau (**P**) permet de la retirer. Aucun autre modèle ne la remplace. |
| Un téléphone se déconnecte ou recharge la page | L’élève rouvre le même lien : même joueur, même réponse, même score. |
| L’ordinateur présentateur recharge la page | Rouvrez `/host` : la partie active est proposée. Le serveur garde l’état et le chrono. |
| Le Wi-Fi de la salle bloque | Les élèves passent en données mobiles (l’URL publique fonctionne). |
| **Plus aucun réseau** | Ouvrez le fichier `rehearsal-*.html` (hors ligne). Mêmes puzzles, chrono **Espace**, votes à main levée saisis avec **+ / −**, **R** pour révéler, **← →** pour naviguer. Les IA n’y apparaissent que si un enregistrement réel existe pour ce pack, avec l’étiquette « Exécution enregistrée ». |
| Un pseudo inapproprié | Panneau (**P**) → Joueurs → Renommer ou Retirer. |
| Il faut tout recommencer | Panneau → Terminer, puis créez une nouvelle partie. Une partie en cours n’est jamais remplacée sans confirmation. |

## Débriefing (2 minutes, quel que soit le résultat)

Les questions ci-dessous fonctionnent que les humains ou les IA gagnent :

1. **Résultat** : « Ce soir, sur ces six questions, *[les humains / telle IA]* ont fait mieux. C’est un échantillon minuscule : quatre problèmes, une classe. »
2. **Ambiguïté** (manche 03) : « Combien d’entre vous ont dit “informations insuffisantes” à l’étape 1 ? Les IA l’ont-elles reconnu ? Savoir dire “je ne sais pas encore” fait partie de l’intelligence. »
3. **Outil** (manche 04) : « Le vérificateur a-t-il aidé l’agent ? Un outil n’aide que si l’on sait quoi vérifier. »
4. **Généralisation** : « Ces résultats concernent les problèmes que nous avons testés. Que faudrait-il encore vérifier pour généraliser cette conclusion ? »
5. **Ouverture** : le benchmark automatisé (100 tâches, mêmes entrées pour les trois systèmes) se trouve dans l’onglet « Benchmark automatisé ». S’il n’a pas été exécuté, l’onglet l’indique.

À ne jamais dire sans preuve : qu’une IA « pense comme nous », qu’un résultat de simulation est une mesure, ou qu’une partie de classe mesure l’intelligence en général.

## Après la séance

- **Revue** (`/host/review/<id>`) : indicateurs de la classe, comparaison avec les IA, exports CSV/JSON pseudonymisés.
- Les données sont supprimées automatiquement après `DATA_RETENTION_HOURS` (72 h par défaut). Le bouton **Supprimer** de la revue efface tout immédiatement.
