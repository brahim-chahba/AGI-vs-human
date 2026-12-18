import { test, expect, type Page, type Browser, type BrowserContext } from "@playwright/test";

const PASSWORD = process.env.E2E_HOST_PASSWORD ?? "rehearsal-pass-123";
const SHOTS = process.env.E2E_SHOTS ?? "test-results/shots";
// Projector size: 1366x768 by default; E2E_PROJECTOR=1920x1080 for full-HD projectors.
const [PW, PH] = (process.env.E2E_PROJECTOR ?? "1366x768").split("x").map(Number);
const PHONE = { viewport: { width: 360, height: 740 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 };

async function phone(browser: Browser, name: string): Promise<{ ctx: BrowserContext; page: Page }> {
  const ctx = await browser.newContext(PHONE);
  const page = await ctx.newPage();
  await page.goto("/");
  await page.getByPlaceholder("ex. Sara").fill(name);
  await page.getByRole("button", { name: "Rejoindre" }).click();
  await expect(page.getByText("Vous êtes dans la partie !")).toBeVisible();
  return { ctx, page };
}

async function shot(page: Page, name: string) {
  await page.waitForTimeout(700); // let entrance animations settle
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
}

/** Press Space and wait for the server to accept the action (a second press while one is in flight is ignored by design). */
async function advance(host: Page) {
  const done = host.waitForResponse((r) => r.url().includes("/actions") && r.request().method() === "POST");
  await host.keyboard.press("Space");
  const res = await done;
  expect(res.status(), await res.text()).toBe(200);
  await host.waitForTimeout(150);
}

async function lock(host: Page) {
  const done = host.waitForResponse((r) => r.url().includes("/actions") && r.request().method() === "POST");
  await host.keyboard.press("l");
  const res = await done;
  expect(res.status(), await res.text()).toBe(200);
}

test("classe complète : projecteur + 3 téléphones", async ({ browser }) => {
  // ---- presenter
  const hctx = await browser.newContext({ viewport: { width: PW, height: PH } });
  const host = await hctx.newPage();
  await host.goto("/host");
  await host.getByPlaceholder("Mot de passe").fill(PASSWORD);
  await host.getByRole("button", { name: "Connexion" }).click();
  await expect(host.getByText("Vérifications avant le cours")).toBeVisible();
  await shot(host, "01-host-setup");
  await host.getByLabel("Simulation").check().catch(async () => { await host.getByText("Simulation", { exact: true }).click(); });
  for (const [k, v] of Object.entries({ q1: 12, q2: 12, q3a: 12, q3b: 12, q3c: 12, q4: 12 })) {
    await host.getByLabel(k, { exact: true }).fill(String(v));
  }
  const replace = host.getByRole("button", { name: "Remplacer la partie en cours" });
  host.on("dialog", (d) => void d.accept());
  if (await replace.isVisible()) await replace.click();
  else await host.getByRole("button", { name: "Créer la partie" }).click();
  await expect(host).toHaveURL(/\/host\/[0-9a-f-]+$/);
  await expect(host.getByRole("heading", { name: "Joueurs" })).toBeVisible();

  // ---- phones
  const players = [await phone(browser, "Sara"), await phone(browser, "Yanis"), await phone(browser, "Ines")];
  await expect(host.getByText("Yanis")).toBeVisible();
  await shot(host, "02-lobby");
  await shot(players[0].page, "p01-joined");

  // ---- Q1
  await advance(host); // start -> intro
  await expect(host.getByText("01 · Abstract Reasoning").first()).toBeVisible();
  await shot(host, "03-intro");
  await advance(host); // open (countdown)
  await expect(host.getByRole("timer")).toBeVisible({ timeout: 10_000 });
  await expect(players[0].page.getByRole("button", { name: /Option A/ })).toBeVisible();
  await shot(host, "04-question-open");
  await shot(players[0].page, "p02-question");
  // Nothing on the projector reveals the answer while the window is open.
  await expect(host.getByText("Bonne réponse")).toHaveCount(0);
  await players[0].page.getByRole("button", { name: /Option D/ }).click();
  await expect(players[0].page.getByText("Réponse enregistrée")).toBeVisible();
  await shot(players[0].page, "p03-recorded");
  await players[1].page.getByRole("button", { name: /Option A/ }).click();
  await expect(host.getByText(/2 \/ 3 réponses/)).toBeVisible();
  await lock(host); // lock early
  await expect(host.getByText("Bonne réponse")).toBeVisible({ timeout: 15_000 });
  await shot(host, "05-results");
  await expect(players[0].page.getByLabel("Bonne réponse")).toBeVisible();
  await shot(players[0].page, "p04-result");
  await advance(host); // leaderboard
  await expect(host.getByRole("heading", { name: "Classement" })).toBeVisible();
  await shot(host, "06-leaderboard");

  // ---- Q2 (timer expiry, no presenter action)
  await advance(host);
  await advance(host);
  await expect(host.getByRole("timer")).toBeVisible({ timeout: 10_000 });
  await players[2].page.getByRole("button", { name: /Option B/ }).click();
  await expect(host.getByText("Bonne réponse")).toBeVisible({ timeout: 30_000 });
  await advance(host);
  await advance(host);

  // ---- Q3a: confidence + insufficient information, no reveal
  await advance(host);
  await expect(host.getByText("Hypothèse initiale").first()).toBeVisible({ timeout: 10_000 });
  await expect(players[0].page.getByRole("button", { name: /informations insuffisantes/ })).toBeVisible({ timeout: 10_000 });
  await shot(host, "07-q3a");
  await players[0].page.getByRole("button", { name: /informations insuffisantes/ }).click();
  await shot(players[0].page, "p05-confidence");
  await players[0].page.getByRole("button", { name: /Envoyer/ }).click();
  await expect(players[0].page.getByText("Réponse enregistrée")).toBeVisible();
  await lock(host);
  await expect(host.getByText("Les réponses seront révélées après l’étape 3.")).toBeVisible();
  await expect(host.getByText("Bonne réponse")).toHaveCount(0);

  // ---- Q3b, Q3c
  await advance(host);
  await advance(host);
  await expect(host.getByText("Nouvel exemple", { exact: true })).toBeVisible({ timeout: 10_000 });
  await shot(host, "08-q3b-new-example");
  await lock(host);
  await expect(host.getByText("Les réponses seront révélées après l’étape 3.")).toBeVisible();
  await advance(host);
  await advance(host);
  await expect(host.getByRole("timer")).toBeVisible({ timeout: 10_000 });
  await players[1].page.getByRole("button", { name: /Option A/ }).click();
  await lock(host);
  await expect(host.getByText(/les trois étapes/)).toBeVisible({ timeout: 15_000 });
  await expect(host.getByText("Étape 3")).toBeVisible();
  await host.waitForTimeout(2200); // staged reveal: three stages, then the revision statistics
  await shot(host, "09-round3-summary");
  await advance(host);
  await advance(host);

  // ---- Q4 with agent replay
  await advance(host);
  await expect(host.getByRole("timer")).toBeVisible({ timeout: 10_000 });
  await lock(host);
  await expect(host.getByText("Le raisonnement de l’agent")).toBeVisible({ timeout: 20_000 });
  await host.waitForTimeout(2500);
  await shot(host, "10-q4-agent");
  await advance(host); // leaderboard
  await advance(host); // podium step 0
  for (let i = 1; i <= 3; i++) { await advance(host); await host.waitForTimeout(900); }
  await shot(host, "11-podium");
  await advance(host);
  await expect(host.getByText("Moyenne de la classe")).toBeVisible();
  await shot(host, "12-humans-vs-ai");
  await advance(host); // end
  await expect(players[0].page.getByText("Classement final")).toBeVisible();
  await shot(players[0].page, "p06-final");

  // ---- review page: live class vs automated benchmark kept apart
  const gid = host.url().split("/").pop();
  await host.goto(`/host/review/${gid}`);
  await expect(host.getByRole("tab", { name: "Classe en direct" })).toBeVisible();
  await expect(host.getByText(/ne sont pas des mesures/)).toBeVisible();
  await shot(host, "13-review-live");
  await host.getByRole("tab", { name: "Benchmark automatisé" }).click();
  await host.waitForTimeout(800);
  await shot(host, "14-review-bench");

  for (const p of players) await p.ctx.close();
  await hctx.close();
});

test("rafraîchissement du téléphone : même joueur, réponse conservée", async ({ browser, request }) => {
  // Fresh game through the API (presenter session in this request context).
  const login = await request.post("/api/auth/login", { data: { password: PASSWORD } });
  const csrf = (await login.json()).csrf as string;
  const headers = { "x-csrf-token": csrf };
  const g = await request.post("/api/sessions", { data: { packId: "rehearsal-v1", aiMode: "human_only", replace: true }, headers });
  expect(g.status()).toBe(200);
  const gid = (await g.json()).gameId as string;
  const act = async (action: string) => {
    const v = await (await request.get(`/api/sessions/${gid}`)).json();
    const r = await request.post(`/api/sessions/${gid}/actions`, { data: { action, expectedRevision: v.revision, requestId: crypto.randomUUID(), params: {} }, headers });
    expect(r.status(), await r.text()).toBe(200);
  };

  const { ctx, page } = await phone(browser, "Refresh");
  await page.reload();
  await expect(page.getByText("Vous êtes dans la partie !")).toBeVisible();
  await expect(page.getByPlaceholder("ex. Sara")).toHaveCount(0);
  await act("start");
  await act("open");
  await page.getByRole("button", { name: /Option C/ }).click({ timeout: 15_000 });
  await expect(page.getByText("Réponse enregistrée")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Réponse enregistrée")).toBeVisible();
  await expect(page.getByLabel(/Option C/)).toBeVisible();
  await ctx.close();
});
