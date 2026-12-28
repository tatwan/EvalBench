import type { Page } from "@playwright/test";
import { API, expect, ollama, quiet, test } from "./helpers";

// A run that is really going, against the fake Ollama. It answers only when a test lets it, so every step can be looked at.
// These tests share that one Ollama, so each is @alone.
const FIRST = "llama3.2:3b", SECOND = "mistral-nemo:latest"; // asked in this order
let made = 0;

test.beforeEach(async () => {
  await quiet();
  await ollama({ allow: 0 });
});
test.afterEach(quiet);

const post = async (path: string, body: unknown) => {
  const response = await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  expect(response.ok, await response.clone().text()).toBe(true);
  return response.json();
};

/** Starts a run of new questions. Each row says which ones a model gets right (1), wrong (0) or unclear (u). */
async function start(rows: Record<string, string>, task = "reasoning"): Promise<number> {
  const set = `Set ${Date.now()}-${++made}`, count = Object.values(rows)[0].length;
  const items = Array.from({ length: count }, (_, i) => ({ input: `${set}, question ${i + 1}: what is ${i + 1} plus 30?`, expectedOutput: String(i + 31) }));
  const says = { "1": (n: string) => `The answer is ${n}.`, "0": () => "The answer is 999.", u: (n: string) => `It is probably ${n}, and I started from 7.` };
  await ollama({ answers: Object.fromEntries(Object.entries(rows).map(([model, row]) => [
    model, Object.fromEntries(items.map((item, i) => [item.input, says[row[i] as "1"](item.expectedOutput)]))])) });
  const dataset = await post("/datasets", { name: set, task, items });
  const models: { id: number; name: string }[] = await (await fetch(`${API}/models`)).json();
  const run = await post("/eval-runs", { modelIds: Object.keys(rows).map((name) => models.find((m) => m.name === name)!.id), taskType: task, datasetId: dataset.id, bar: 0.7 });
  return run.id;
}

const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const isAt = (page: Page, done: number, of: number) => expect(heading(page)).toHaveText(`Checking ${done} of ${of} answers`);
const dot = (page: Page, model: string) => page.locator(".map .pt", { has: page.locator("title", { hasText: model.replace(":latest", "") }) });
/** How many right answers up a dot is, read from where it is really drawn. */
const height = (page: Page, model: string, of: number) => dot(page, model).evaluate((e, count) => {
  const y = new DOMMatrix(getComputedStyle(e).transform).f;
  return Math.round(((338 - y) / 300) * count * 100) / 100;
}, of);
const row = (page: Page, model: string) => page.locator(".g tbody tr", { hasText: model.replace(":latest", "") });
const settled = (page: Page, model: string, of: number, right: number) => expect.poll(() => height(page, model, of)).toBe(right);

test("dots climb in turn @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "1101", [SECOND]: "1111" })}`);
  await isAt(page, 0, 8);
  await expect(page.locator(".map .pt")).toHaveCount(2);
  for (const model of [FIRST, SECOND]) await settled(page, model, 4, 0);
  await expect(page.locator(".slab .sub")).toContainText("llama3.2:3b is answering.");
  await expect(row(page, FIRST).locator("small")).toContainText("answering");
  await expect(page.locator(".cell.busy")).toHaveCount(1);

  for (const [done, right] of [[1, 1], [2, 2], [3, 2], [4, 3]]) {
    await ollama({ more: 1 });
    await isAt(page, done, 8);
    await settled(page, FIRST, 4, right);
    await settled(page, SECOND, 4, 0);
    await expect(row(page, FIRST).locator(".sc")).toHaveText(String(right));
  }
  await expect(page.locator(".slab .sub")).toContainText("mistral-nemo is answering.");
  await expect(row(page, SECOND).locator("small")).toContainText("answering");
  await expect(row(page, FIRST).locator("small")).not.toContainText("answering");
  await expect(row(page, FIRST).locator("button.cell").nth(2)).toHaveAccessibleName(/wrong, answered 999/);
  await expect(page.locator(".slab").getByRole("radio")).toHaveCount(0);
  await expect(page.locator(".map .barl")).toBeVisible(); // the bar was set before the run

  await ollama({ more: 2 });
  await settled(page, SECOND, 4, 2);
  await settled(page, FIRST, 4, 3);
  await ollama({ allow: null });
  await expect(heading(page)).toHaveText("Pick mistral-nemo, but only just.");
  await settled(page, SECOND, 4, 4);
  await expect(page.locator(".pt.best")).toContainText("mistral-nemo");
});

test("refresh in the middle shows everything so far @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "1101", [SECOND]: "1111" })}`);
  await ollama({ more: 5 });
  await isAt(page, 5, 8);
  const tiles = () => page.locator("button.cell").evaluateAll((all) => all.map((e) => e.getAttribute("aria-label")));
  const before = await tiles();
  await page.reload();
  await isAt(page, 5, 8);
  await expect(page.locator(".slab .sub")).toContainText("mistral-nemo is answering."); // though it missed that event
  expect(await tiles()).toEqual(before);
  await settled(page, FIRST, 4, 3);
  await settled(page, SECOND, 4, 1);
  await ollama({ more: 1 });
  await isAt(page, 6, 8);
});

test("two pages show the same @alone", async ({ page, context }) => {
  const run = await start({ [FIRST]: "1101", [SECOND]: "1111" });
  const other = await context.newPage();
  await page.goto(`/runs/${run}`);
  await ollama({ more: 2 });
  await isAt(page, 2, 8);
  await other.goto(`/runs/${run}`); // comes later
  for (const [more, done] of [[1, 3], [3, 6]]) {
    await ollama({ more });
    await isAt(page, done, 8);
    await isAt(other, done, 8);
    const [a, b] = await Promise.all([page, other].map((p) => p.locator(".g").innerText()));
    expect(a).toBe(b);
  }
  await ollama({ allow: null });
  for (const p of [page, other]) await expect(heading(p)).toHaveText("Pick mistral-nemo, but only just.");
});

test("names appear only at the end @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "11", [SECOND]: "10" })}`);
  await ollama({ more: 3 });
  await isAt(page, 3, 4);
  await expect(page.locator(".map .nm")).toHaveCount(0);
  await expect(page.locator(".pt.best, tr.best")).toHaveCount(0);
  await ollama({ allow: null });
  await expect(page.locator(".map .nm")).toHaveText(["mistral-nemo", "llama3.2:3b"]);
  await expect(page.locator("tr.best")).toContainText("llama3.2:3b");
});

test("the landing plays once @alone", async ({ page }) => {
  await page.addInitScript(() => {
    const seen: string[] = [];
    Object.assign(window, { __played: seen });
    addEventListener("animationstart", (e) => { if (e.animationName === "land" && (e.target as Element).tagName === "H1") seen.push(e.animationName); }, true);
  });
  const played = () => page.evaluate(() => (window as unknown as { __played: string[] }).__played.length);
  await page.goto(`/runs/${await start({ [FIRST]: "11", [SECOND]: "10" })}`);
  await ollama({ more: 3 });
  await isAt(page, 3, 4);
  expect(await played()).toBe(0);
  await ollama({ allow: null });
  await expect(heading(page)).toHaveText(/^Pick llama3\.2:3b/);
  await expect.poll(played).toBe(1);
  await page.getByRole("radio", { name: "Up to 4 GB" }).check();
  await expect(heading(page)).toHaveText("Pick llama3.2:3b. It clears your bar.");
  await page.waitForTimeout(150);
  expect(await played()).toBe(1);
  await page.reload();
  await expect(heading(page)).toHaveText(/^Pick llama3\.2:3b/);
  await page.waitForTimeout(150);
  expect(await played()).toBe(0);
});

test("reduced motion has no animation @alone", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.addInitScript(() => {
    const seen: string[] = [];
    Object.assign(window, { __moved: seen });
    for (const kind of ["animationstart", "transitionrun"]) addEventListener(kind, (e) => seen.push(`${kind} ${(e.target as Element).className}`), true);
  });
  await page.goto(`/runs/${await start({ [FIRST]: "11", [SECOND]: "10" })}`);
  await isAt(page, 0, 4);
  await ollama({ more: 1 });
  await isAt(page, 1, 4);
  expect(await height(page, FIRST, 2)).toBe(1); // there at once
  await ollama({ allow: null });
  await expect(heading(page)).toHaveText(/^Pick llama3\.2:3b/);
  expect(await page.evaluate(() => (window as unknown as { __moved: string[] }).__moved)).toEqual([]);
});

test("stop, then try again, finishes the run @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "1111", [SECOND]: "1110" })}`);
  await ollama({ more: 5 });
  await isAt(page, 5, 8);
  const heard = page.waitForResponse((r) => r.url().endsWith("/cancel")); // the page says so before the server knows
  await page.getByRole("button", { name: "Stop the run" }).click();
  await expect(page.locator(".slab .sub")).toContainText("Stopping after this answer.");
  await heard;
  await ollama({ more: 1 });
  await expect(heading(page)).toHaveText("Pick llama3.2:3b. It clears your bar.");
  await expect(heading(page)).toBeFocused(); // the button that had the focus is gone
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("The run was stopped before mistral-nemo:latest had finished, so it has no score.");
  await expect(row(page, SECOND).locator(".sc")).toHaveText("–");

  await alert.getByRole("button", { name: "Try it again" }).click();
  await isAt(page, 6, 8);
  await settled(page, FIRST, 4, 4);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await ollama({ allow: null });
  await expect(heading(page)).toHaveText("Pick llama3.2:3b, but only just.");
  await expect(row(page, SECOND).locator(".sc")).toHaveText("3");
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("a model that fails is named and can be tried again @alone", async ({ page }) => {
  const run = await start({ [FIRST]: "1111", [SECOND]: "1110" });
  await ollama({ failing: [FIRST], allow: null });
  await page.goto(`/runs/${run}`);
  await expect(heading(page)).toHaveText("Pick mistral-nemo. It clears your bar.");
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("llama3.2:3b could not answer any question, so it has no score.");
  await expect(row(page, FIRST).locator(".cell.err")).toHaveCount(4);
  await ollama({ failing: [], allow: 1 });
  await alert.getByRole("button", { name: "Try it again" }).click();
  await isAt(page, 5, 8);
  await settled(page, FIRST, 4, 1);
  await settled(page, SECOND, 4, 3);
  await expect(row(page, FIRST).locator(".cell.err")).toHaveCount(0);
  await ollama({ allow: null });
  await expect(heading(page)).toHaveText("Pick llama3.2:3b, but only just.");
});

test("summaries fill in without a map @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "11", [SECOND]: "10" }, "translation")}`);
  await isAt(page, 0, 4);
  await expect(page.locator(".map")).toHaveCount(0);
  const said = page.locator(".two > div");
  await expect(said).toHaveCount(2);
  await expect(said.nth(0)).toContainText("It is answering now.");
  await expect(said.nth(1)).toContainText("Not asked yet.");
  await ollama({ more: 1 });
  await expect(said.nth(0)).toContainText("The answer is 31.");
  await expect(page.locator(".pickq small")).toHaveText(["1 of 2 in", "0 of 2 in"]);
  await ollama({ more: 2 });
  await expect(said.nth(1)).toContainText("The answer is 31.");
  await ollama({ allow: null });
  await expect(heading(page)).toHaveText("No pick for translation. Read and compare.");
  await expect(page.locator(".pickq small")).toHaveCount(0);
  await expect(page.locator(".strip circle")).toHaveCount(4);
});

test("an answer can be read during the run, and corrected only after it @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "10", [SECOND]: "11" })}`);
  await isAt(page, 0, 4);
  const panel = page.getByRole("complementary", { name: "One answer" });
  await expect(panel).toContainText("Open any answer");
  await expect(page.locator("button.cell:enabled")).toHaveCount(0);
  await ollama({ more: 2 });
  await isAt(page, 2, 4);
  await row(page, FIRST).locator("button.cell").nth(1).click();
  await expect(panel).toContainText("The answer is 999.");
  await expect(panel).toContainText("You can correct this when the run ends.");
  await expect(panel.getByRole("button")).toHaveCount(0);
  await ollama({ more: 2 });
  await row(page, SECOND).locator("button.cell").nth(1).click();
  await expect(panel).toContainText("The answer is 32.");
  await expect(panel.getByRole("heading")).toHaveText("mistral-nemo on question 2"); // what you were reading stays open
  await expect(panel.getByRole("button", { name: "Score is wrong? Mark it wrong" })).toBeVisible();
});

test("someone listening hears the start, each model, and the verdict @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "11", [SECOND]: "10" })}`);
  const status = page.getByRole("status");
  await expect(status).toHaveText("Checking 4 answers.");
  await ollama({ more: 1 });
  await isAt(page, 1, 4);
  await expect(status).toHaveText("Checking 4 answers.");
  await ollama({ more: 1 });
  await expect(status).toHaveText("llama3.2:3b has finished, with 2 of 2 right.");
  await ollama({ allow: null });
  await expect(status).toContainText("The run has finished. Pick llama3.2:3b");
});

test.describe("when the connection is lost", () => {
  test.use({ expectedErrors: /502|can’t establish a connection/ });
  test("the page connects again and catches up @alone", async ({ page }) => {
    const run = await start({ [FIRST]: "11", [SECOND]: "10" });
    let broken = true;
    await page.route("**/progress", (route) => (broken ? route.fulfill({ status: 502, body: "" }) : route.continue()));
    await page.goto(`/runs/${run}`);
    await expect(page.locator(".slab .sub")).toContainText("EvalBench lost touch with this run and is connecting again.");
    await ollama({ more: 2 });
    broken = false;
    await isAt(page, 2, 4);
    await expect(page.locator(".slab .sub")).toContainText("mistral-nemo is answering.");
  });
});

for (const width of [360, 820]) {
  test(`a run that is going fits at ${width} @alone`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/runs/${await start({ [FIRST]: "1101", [SECOND]: "1111" })}`);
    await ollama({ more: 5 });
    await isAt(page, 5, 8);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
}

test("more than 20 questions are grouped when the run ends @alone", async ({ page }) => {
  await page.goto(`/runs/${await start({ [FIRST]: "1".repeat(20) + "0", [SECOND]: "1".repeat(19) + "00" })}`);
  await ollama({ more: 21 });
  await isAt(page, 21, 42);
  await expect(page.locator("details.group")).toHaveCount(0);
  await expect(page.locator("button.cell")).toHaveCount(42);
  await ollama({ allow: null });
  await expect(page.locator("details.group summary")).toHaveText(["They disagree, 1 question", "None got it right, 1 question", "All got it right, 19 questions"]);
  await expect(page.locator("button.cell:visible")).toHaveCount(2);
});
