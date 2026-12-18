# Beyond Training — Humains vs IA
# Aucune cible n'appelle un fournisseur payant, sauf benchmark-live / benchmark-resume / record-replay,
# qui exigent AI_MODE=live, des clés serveur, un plafond, et une confirmation explicite.

SHELL := /bin/bash
UV    ?= uv
NPM   ?= npm
BE    := cd backend &&
FE    := cd frontend &&
SEED  ?= 42
COUNT ?= 100
HOST  ?= 127.0.0.1
PORT  ?= 4200
PACK  ?= rehearsal-v1

.PHONY: help setup host-password dev start build test lint typecheck test-backend test-frontend e2e image-smoke ai-preset load \
        rehearsal benchmark-plan benchmark-dry-run benchmark-live benchmark-resume benchmark-cancel export \
        record-replay check migrate cleanup docker-up docker-down clean

help: ## Liste des commandes
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-20s\033[0m %s\n",$$1,$$2}'

setup: ## Installe les dépendances et crée .env (SESSION_SECRET aléatoire, mode simulation, aucune clé)
	$(BE) $(UV) sync --frozen
	$(FE) $(NPM) ci
	$(BE) $(UV) run python -m app.cli init-env
	$(BE) $(UV) run python -m app.cli migrate

host-password: ## Définit le mot de passe présentateur (hash argon2 écrit dans .env)
	$(BE) $(UV) run python -m app.cli set-host-password

dev: ## Développement : API :4200 (rechargement auto) + Vite :5173 avec proxy
	@trap 'kill 0' EXIT; \
	( $(BE) $(UV) run uvicorn app.main:app --host $(HOST) --port $(PORT) --reload --workers 1 ) & \
	( $(FE) $(NPM) run dev -- --host $(HOST) ) & \
	wait

build: ## Construit le frontend de production (frontend/dist)
	$(FE) $(NPM) run build

start: build ## Répétition locale en un seul processus : http://HOST:PORT (HOST=0.0.0.0 pour le Wi-Fi de la salle)
	$(BE) $(UV) run uvicorn app.main:app --host $(HOST) --port $(PORT) --workers 1 --proxy-headers

lint: ## Ruff (lint + format) et mypy
	$(BE) $(UV) run ruff check app tests ../tools
	$(BE) $(UV) run ruff format --check app tests ../tools
	$(BE) $(UV) run mypy app

typecheck: ## TypeScript strict
	$(FE) npx tsc -b

test-backend: ## pytest : moteur, API, sécurité, fuites, IA (faux serveur local), benchmark, charge 50 joueurs
	$(BE) $(UV) run pytest -q

test-frontend: ## vitest + build de production
	$(FE) npx vitest run
	$(FE) $(NPM) run build

test: lint typecheck test-backend test-frontend ## Toutes les vérifications hors navigateur (aucun appel payant)

e2e: ## Parcours navigateur Playwright (serveur jetable, simulation). CHROMIUM_PATH=/usr/bin/chromium possible
	./scripts/e2e.sh

load: ## Test de charge seul : 50 participants simulés
	$(BE) $(UV) run pytest -q tests/test_live_and_load.py -k fifty -s

rehearsal: ## Fichier HTML hors ligne pour le présentateur (build/rehearsal/), avec les réponses masquées
	$(BE) $(UV) run python -m app.rehearsal --pack $(PACK) --out ../build/rehearsal

benchmark-plan: ## Fige le manifeste : make benchmark-plan SEED=42 COUNT=100 (aucun appel)
	$(BE) $(UV) run python -m app.benchmark plan --seed $(SEED) --count $(COUNT)

benchmark-dry-run: ## 480 prédictions simulées, étiquetées et exclues des résultats (aucun réseau)
	$(BE) $(UV) run python -m app.benchmark dry-run --seed $(SEED) --count $(COUNT)

benchmark-live: ## Run réel facturable : make benchmark-live RUN_ID=ensah-01 (demande confirmation)
	@test -n "$(RUN_ID)" || { echo "RUN_ID requis, ex. make benchmark-live RUN_ID=ensah-01"; exit 2; }
	@$(BE) $(UV) run python -m app.cli check
	@read -r -p "Appels facturables pour le run $(RUN_ID) (plafonds de .env). Taper OUI pour continuer : " ok; [[ "$$ok" == "OUI" ]]
	$(BE) $(UV) run python -m app.benchmark live --run-id $(RUN_ID) --seed $(SEED) --count $(COUNT) --confirm-spend

benchmark-resume: ## Reprend un run (manifeste figé, prédictions validées ignorées) : RUN_ID=...
	@test -n "$(RUN_ID)" || { echo "RUN_ID requis"; exit 2; }
	@read -r -p "Reprise de $(RUN_ID) : appels facturables possibles. Taper OUI pour continuer : " ok; [[ "$$ok" == "OUI" ]]
	$(BE) $(UV) run python -m app.benchmark resume $(RUN_ID) --confirm-spend

benchmark-cancel: ## Annule un run en cours : RUN_ID=...
	$(BE) $(UV) run python -m app.benchmark cancel $(RUN_ID)

export: ## Exporte un run (JSON, CSV prédictions, CSV résumé, manifeste) : make export RUN_ID=...
	@test -n "$(RUN_ID)" || { echo "RUN_ID requis"; exit 2; }
	$(BE) $(UV) run python -m app.benchmark export $(RUN_ID) --out ../build/exports

record-replay: ## Enregistre de vraies réponses IA pour le pack de répétition (facturable, AI_MODE=live)
	@read -r -p "Enregistrement facturable (18 réponses max) pour $(PACK). Taper OUI pour continuer : " ok; [[ "$$ok" == "OUI" ]]
	$(BE) $(UV) run python -m app.cli record-replay --pack $(PACK) --confirm-spend

check: ## Préparation : configuration, base, URL publique, fournisseurs (aucun appel payant)
	$(BE) $(UV) run python -m app.cli check

migrate: ## Migrations Alembic jusqu'à head
	$(BE) $(UV) run python -m app.cli migrate

cleanup: ## Supprime les parties plus anciennes que DATA_RETENTION_HOURS
	$(BE) $(UV) run python -m app.cli cleanup

image-smoke: ## Rejoue les étapes du Dockerfile sans Docker (contexte .dockerignore, --no-dev, code en lecture seule)
	./scripts/image-smoke.sh

ai-preset: ## Choisit les fournisseurs IA : PRESET=main (Groq + SubQ), groq (secours) ou subq
	cd backend && uv run python -m app.cli ai-preset $(PRESET)

docker-up: ## Application + PostgreSQL (docker compose)
	docker compose up --build -d

docker-down:
	docker compose down

clean:
	rm -rf frontend/dist build frontend/test-results
