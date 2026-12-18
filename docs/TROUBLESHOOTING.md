# Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| Le QR ouvre `localhost` ou `192.168…` sur le téléphone | `PUBLIC_BASE_URL` pointe vers une adresse locale | Mettez l’URL HTTPS publique dans `.env` puis redémarrez. L’écran présentateur affiche un avertissement tant que l’URL n’est pas publique. |
| « Mot de passe incorrect » en développement | Aucun `HOST_PASSWORD_HASH` : le mot de passe change à chaque démarrage | Lisez-le dans la console du serveur, ou fixez-le avec `make host-password`. |
| Le serveur refuse de démarrer : `Missing required production settings` | `APP_ENV=production` sans `SESSION_SECRET` ou `HOST_PASSWORD_HASH` | Renseignez-les (voir docs/DEPLOYMENT.md). |
| Le serveur refuse de démarrer : `WEB_CONCURRENCY=1` | Plusieurs workers configurés | Un seul processus : l’état du jeu et les chronos sont en mémoire. |
| Les téléphones affichent « Connexion perdue — reconnexion en cours… » en boucle | Le proxy ne transmet pas les WebSockets sur `/ws/` | Configurez l’en-tête `Upgrade` (docs/DEPLOYMENT.md §4). Le repli HTTP fonctionne quand même. |
| « Créer la partie » est refusé en mode `live` | Clés ou modèles manquants côté serveur | `make check` indique la variable manquante. Aucune simulation n’est substituée en silence. |
| Mode `replay` : IA « Indisponible » | Aucun enregistrement pour ce pack (hash différent) | Enregistrez-en un (`make record-replay`, facturable) ou passez en `simulation` (étiqueté) ou `human_only`. |
| Une IA affiche « Délai dépassé » | Le fournisseur a dépassé `MODEL_TIMEOUT_SECONDS` / `AGENT_TIME_LIMIT_SECONDS` | Normal en direct : la partie continue. Augmentez le délai pour les cours suivants si besoin. |
| « Budget épuisé » | `MAX_PROVIDER_REQUESTS` atteint, ou `MAX_RUN_COST` sans tarif daté | Augmentez le plafond, ou fournissez `PRICE_TABLE_PATH`. |
| Le chrono d’un téléphone semble décalé | Horloge du téléphone fausse | Sans effet : le chrono est calé sur l’horloge du serveur (échange aller-retour), et l’heure limite est appliquée par le serveur. |
| Un élève a fermé l’onglet | — | Il rouvre le même lien : même joueur, réponses et score conservés (cookie de session). |
| Deux élèves veulent le même pseudo | Les pseudos sont uniques par partie | Le second reçoit un message et en choisit un autre. |
| « Une partie est déjà en cours » | Une seule partie active par serveur | Reprenez-la depuis `/host`, ou terminez-la (avec confirmation) pour en créer une nouvelle. |
| Plus aucun réseau | — | Ouvrez le fichier hors ligne `build/rehearsal/rehearsal-*.html` (DEMO.md, plan de secours). |
| `make e2e` : navigateur introuvable | Chromium de Playwright non installé | `cd frontend && npx playwright install chromium`, ou `CHROMIUM_PATH=/usr/bin/chromium make e2e`. |
