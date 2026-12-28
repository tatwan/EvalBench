/** Every state a page can be in, narrow and wide, light and dark: contrast, size of text, room for it, and larger text. */
import type { Page } from "@playwright/test";
import { API, expect, ollama, quiet, runId, test } from "./helpers";
import { cloudModel, companies, sheetOf, verdictOf } from "./fixtures";

type Row = Parameters<typeof sheetOf>[0][number];
const SHOTS = process.env.EVALBENCH_SHOTS; // a folder to keep a picture of each state in
const json = (page: Page, path: string, body: unknown) => page.route(`**/api/${path}`, (r) => r.fulfill({ json: body }));
const models = async (change: object) => (await (await fetch(`${API}/models`)).json()).map((m: object) => ({ ...m, ...change }));

/** A run that is only on paper, for what the seeded ones do not have. */
async function paper(page: Page, rows: Row[], more: Parameters<typeof verdictOf>[1]) {
  const sheet = sheetOf(rows), verdict = verdictOf(sheet, more);
  await json(page, "eval-runs/1/sheet", sheet);
  await json(page, "eval-runs/1/verdict*", verdict);
  await page.route("**/api/eval-runs/1/items/*", (r) => r.fulfill({ json: {
    item: { ...sheet.items[0], context: null }, answers: sheet.models.map((m) => ({ modelId: m.id, answerId: m.id, text: "The answer is 1.", cutShort: false, status: "answered",
      outputTokens: 5, result: "right", found: "1", reason: "", decidedBy: "rule", score: null })) } }));
}
const TWENTY: Row[] = Array.from({ length: 20 }, (_, i) => [`model-number-${i + 1}:${i + 1}b`, 0.5 + i, 200 - 9 * i, [..."1111111111"].map((x, j) => (j < i % 10 ? x : "0")).join("")]);

const STATES: Record<string, [address: () => string, prepare?: (page: Page) => Promise<unknown>]> = {
  "first run": [() => "/", (p) => json(p, "eval-runs/summaries", [])],
  home: [() => "/"],
  "new run": [() => "/new"],
  "Ollama off": [() => "/new", async (p) => json(p, "models", await models({ isInstalled: null }))],
  "Ollama off, models": [() => "/models", async (p) => json(p, "models", await models({ isInstalled: null }))],
  "no models": [() => "/new", (p) => json(p, "models", [])],
  "no models, models": [() => "/models", (p) => json(p, "models", [])],
  pick: [() => `/runs/${runId("math")}`],
  "failed model": [() => `/runs/${runId("nobody")}`],
  stopped: [() => `/runs/${runId("stopped")}`],
  "unclear answers": [() => `/runs/${runId("waiting")}`],
  "no pick": [() => `/runs/${runId("below")}`],
  "1 model": [() => "/runs/1", (p) => paper(p, [["llama3.2:3b", 2, 97, "1111111100"]], { wording: "only", pick: 1 })],
  "20 models": [() => "/runs/1", (p) => paper(p, TWENTY, { wording: "just", pick: 10, runnerUp: 20, split: [1, 1], pValue: 1 })],
  "100 questions": [() => `/runs/${runId("hundred")}`],
  "long names": [() => `/runs/${runId("odd")}`],
  "scores only": [() => `/runs/${runId("translation")}`],
  "old run": [() => `/runs/${runId("old")}`],
  "not reliable": [() => `/runs/${runId("documents")}`],
  runs: [() => "/runs"],
  comparing: [() => "/compare"],
  "a model": [() => "/models/2"],
  datasets: [() => "/datasets/11"],
  settings: [() => "/settings"],
  "keys that work and one that is refused": [() => "/settings/keys", (p) => json(p, "settings/providers", companies({
    openai: { state: "refused", message: "OpenAI refused this key. It may be mistyped, switched off, or made for something else.", said: "Incorrect API key provided.", readAt: null },
    grok: { state: "no_credit", message: "xAI Grok says this account has no credit left.", models: [cloudModel("grok::a-model-with-a-very-long-name-that-goes-on-and-on-2026-11-20", { created: 1.79e9, price: [2, 10] })] },
    openrouter: { state: "works", models: [cloudModel("openrouter::birch/writer:free", { label: "Birch Writer", price: [0, 0], created: 1.79e9 })] } }))],
  "settings of the judge": [() => "/settings/judge"],
  "a judge that is not ready": [() => "/new", (p) => json(p, "eval-runs/facts", {
    codeProblem: null, judge: { model: "writer-9", ref: "writer-9", provider: null, problem: "Ollama does not answer. Is it running?" }, judgedTasks: ["reasoning"], judgeRequests: { reasoning: 1 }, summariesDownload: false })],
  "scores by a judge": [() => `/runs/${runId("judged")}`],
  "a judge that failed": [() => `/runs/${runId("unjudged")}`],
  arena: [() => "/arena"],
  ranking: [() => "/arena/leaderboard"],
  guide: [() => "/guide?score=bleu"],
  "no such page": [() => "/nothing-here"],
};

async function arrive(page: Page, address: string) {
  await page.goto(address);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
}

/** Texts that are too faint for their ground, or too small. */
const faults = (page: Page) => page.evaluate(() => {
  type Colour = [number, number, number, number];
  const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
  const read = (css: string): Colour => {
    canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = css; canvas.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data; return [r, g, b, a / 255];
  };
  const over = (top: Colour, under: Colour, a = top[3]): Colour => [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a)).concat(1) as Colour;
  const light = (c: Colour) => { const [r, g, b] = c.map((x) => { const v = x / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const found = new Set<string>(), walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const text = node.textContent!.trim(), e = node.parentElement!, style = getComputedStyle(e), box = e.getBoundingClientRect();
    if (!text || !box.width || box.width <= 1 || !e.checkVisibility({ visibilityProperty: true } as never) || e.closest("option,[disabled],[aria-disabled=true],script,style,title")) continue;
    const chain: Element[] = [];
    for (let up: Element | null = e; up; up = up.parentElement) chain.unshift(up);
    // From the page inwards. What is faded is mixed with what was there before it.
    let ground: Colour = [255, 255, 255, 1], ink = ground;
    const layers: { before: Colour; alpha: number }[] = [];
    for (const up of chain) {
      const s = getComputedStyle(up);
      if (Number(s.opacity) < 1) layers.push({ before: ground, alpha: Number(s.opacity) });
      ground = over(read(s.backgroundColor), ground);
    }
    const isSvg = e instanceof SVGElement;
    ink = over(read(isSvg ? style.fill : style.color), ground);
    for (const { before, alpha } of layers.reverse()) { ink = over(ink, before, alpha); ground = over(ground, before, alpha); }
    const [a, b] = [light(ink), light(ground)].sort((x, y) => y - x), ratio = (a + 0.05) / (b + 0.05);
    if (ratio < 4.5) found.add(`${ratio.toFixed(2)} to 1: "${text.slice(0, 40)}" (${e.className.toString() || e.tagName})`);
    if (!isSvg && parseFloat(style.fontSize) < 12) found.add(`${style.fontSize}: "${text.slice(0, 40)}"`);
  }
  return [...found];
});

const tooWide = (page: Page) => page.evaluate(() => Math.max(
  document.documentElement.scrollWidth - document.documentElement.clientWidth, document.querySelector("main")!.scrollWidth - document.querySelector("main")!.clientWidth));

for (const [name, [address, prepare]] of Object.entries(STATES)) {
  test(`state: ${name}`, async ({ page }) => {
    test.setTimeout(60_000);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prepare?.(page);
    const wrong: string[] = [];
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await arrive(page, address());
      for (const colorScheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme });
        await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
        wrong.push(...(await faults(page)).map((x) => `${width} ${colorScheme}: ${x}`));
        if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name.replace(/\W+/g, "-")}-${width}-${colorScheme}.png`, fullPage: true });
      }
      if (await tooWide(page) > 0) wrong.push(`${width}: too wide by ${await tooWide(page)}px`);
    }
    // Zoomed to 200%, a window of 1440 has room for 720.
    await page.setViewportSize({ width: 720, height: 450 });
    if (await tooWide(page) > 0) wrong.push(`at 200%: too wide by ${await tooWide(page)}px`);
    // Text alone at 200%, as Firefox and Safari can do.
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => {
      const all = [...document.querySelectorAll<HTMLElement>("body *:not(svg *)")].map((e) => [e, parseFloat(getComputedStyle(e).fontSize)] as const);
      for (const [e, size] of all) e.style.fontSize = `${size * 2}px`;
    });
    const clipped = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>("main button, main a, main h1, main h2, main h3, main p, main label")].filter((e) => {
      const s = getComputedStyle(e);
      return e.offsetWidth > 1 && s.overflow !== "visible" && s.overflowX !== "auto" && !e.classList.contains("cell") && (e.scrollHeight > e.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2);
    }).map((e) => `text at 200% is cut off: "${e.innerText.slice(0, 40)}"`));
    wrong.push(...clipped);
    if (await tooWide(page) > 0) wrong.push(`text at 200%: too wide by ${await tooWide(page)}px`);
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name.replace(/\W+/g, "-")}-text-200.png`, fullPage: true });
    expect(wrong).toEqual([]);
  });
}

test("state: running @alone", async ({ page }) => {
  await quiet();
  await ollama({ allow: 3 });
  // Questions nobody asked yet, because answers are remembered.
  const post = async (path: string, body: object) => (await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
  const items = Array.from({ length: 10 }, (_, i) => ({ input: `State ${Date.now()}: what is ${i} plus 3?`, expectedOutput: String(i + 3) }));
  const { id: datasetId } = await post("/datasets", { name: `State ${Date.now()}`, task: "reasoning", items });
  const ids = (await models({})).filter((m: { name: string }) => ["llama3.2:3b", "codellama:7b"].includes(m.name)).map((m: { id: number }) => m.id);
  const { id } = await post("/eval-runs", { modelIds: ids, cloudModels: [], taskType: "reasoning", datasetId, bar: 0.7, useJudge: false });
  const wrong: string[] = [];
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/runs/${id}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Checking 3");
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      await expect(page.locator("html")).toHaveAttribute("data-theme", colorScheme);
      wrong.push(...(await faults(page)).map((x) => `${width} ${colorScheme}: ${x}`));
      if (SHOTS) await page.screenshot({ path: `${SHOTS}/running-${width}-${colorScheme}.png`, fullPage: true });
    }
    if (await tooWide(page) > 0) wrong.push(`${width}: too wide`);
  }
  await quiet();
  expect(wrong).toEqual([]);
});
