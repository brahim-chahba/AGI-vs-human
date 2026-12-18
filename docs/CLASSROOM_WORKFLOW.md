# Classroom workflow (Windows + Docker Desktop + Cloudflare quick tunnel)

Everything below runs on the presenter's Windows PC. Commands in **PowerShell** unless marked *WSL*.

## Once

1. Install the tunnel tool: `winget install --id Cloudflare.cloudflared`
2. Keys go in `showcase\.env` only (never in chat, never committed):
   `GROQ_API_KEY=...` and `SUBQ_API_KEY=...`
3. Choose the AI providers (*WSL*, in `showcase/`):
   - `make ai-preset PRESET=main`: Standard LLM = Groq `qwen/qwen3.8-27b` with reasoning off;
     Reasoning LLM and Augmented Agent = SubQ `subq-savant-1.4` (default effort).
   - `make ai-preset PRESET=groq`: backup when SubQ is down: everything on Groq
     (Reasoning/Agent = `openai/gpt-oss-120b`, medium effort). The free Groq tier allows 8,000 tokens
     per minute per model, so some agent answers may show « Erreur du fournisseur » (HTTP 429).
   - `make ai-preset PRESET=subq`: everything on SubQ (Standard then also reasons: SubQ cannot turn
     thinking off).
   The switch is explicit and happens before class; the app never changes model during a game.
4. Production mode and a host password (*WSL*): set `APP_ENV=production` in `.env`, then
   `make host-password` (10 characters minimum).

## Before each class (5 minutes)

1. Start the tunnel and leave this window open for the whole class:
   ```
   cloudflared tunnel --url http://localhost:4200
   ```
   Copy the `https://….trycloudflare.com` address it prints (it changes at every start).
2. In `showcase\.env`, set `PUBLIC_BASE_URL=https://….trycloudflare.com` (no trailing slash).
3. Restart the app so it uses the new address:
   ```
   docker compose up -d --build --force-recreate app
   ```
4. Open **`https://….trycloudflare.com/host`** (the tunnel address, not localhost: in production the
   app only accepts actions from its public address). Log in.
5. « Vérifications avant le cours » must be all ✓. If an AI line shows ✗:
   click « Revérifier »; if it stays ✗, switch preset (step 3 of "Once"), restart (step 3 above),
   and check again. To run without AI at all, create the game in mode « Humains ».
6. « Créer la partie », project the screen (F for full screen). Students scan the QR code on
   Wi-Fi or mobile data.

## After class

Stop the tunnel window (Ctrl+C). `docker compose down` stops the app; data stays in the volumes.

## Costs

Each game makes about 20 provider requests (3 systems × 6 questions, the agent sometimes 2).
`MAX_PROVIDER_REQUESTS` (default 200) caps a run. Only the logged-in presenter can start a game.
