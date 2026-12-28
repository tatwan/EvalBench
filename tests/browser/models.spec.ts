import type { Page } from "@playwright/test";
import { API, expect, ollama, quiet, runId, test } from "./helpers";

type Model = { id: number; name: string; isInstalled: boolean | null; [key: string]: unknown };
type Run = { id: number; [key: string]: unknown };
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const part = (page: Page, name: string) => page.getByRole("region", { name });
const row = (page: Page, name: string) => page.getByRole("button", { name: new RegExp(`^${name}`) });
const item = (page: Page, name: string) => page.getByRole("listitem").filter({ has: row(page, name) });
const allModels = async (): Promise<Model[]> => (await fetch(`${API}/models`)).json();

/** Only these runs, the newest first. */
async function withRuns(page: Page, names: string[], change: Record<string, object> = {}) {
  const all: Run[] = await (await fetch(`${API}/eval-runs/summaries`)).json();
  await page.route("**/api/eval-runs/summaries", (r) => r.fulfill({ json: names.map((name) => ({ ...all.find((x) => x.id === runId(name))!, ...change[name] })) }));
}

test("details open from the row and by address", async ({ page }) => {
  await withRuns(page, ["clear"]);
  await page.goto("/models");
  const llama = row(page, "llama3\\.2:3b");
  await expect(llama).toHaveAttribute("aria-expanded", "false");
  await llama.click();
  await expect(llama).toHaveAttribute("aria-expanded", "true");
  const open = item(page, "llama3\\.2:3b");
  await expect(open).toContainText("Writes answers.");
  await expect(open).toContainText("File size2.0 GB");
  await expect(open).toContainText("ollama run llama3.2:3b");
  await expect(open.getByRole("link", { name: "Test this model" })).toHaveAttribute("href", /^\/new\?models=\d+$/);
  await expect(open.getByRole("link", { name: /^See the math run of/ })).toHaveAttribute("href", `/runs/${runId("clear")}`);
  await llama.press("Enter");
  await expect(llama).toHaveAttribute("aria-expanded", "false");

  const id = (await allModels()).find((m) => m.name === "codellama:7b")!.id;
  await page.goto(`/models/${id}`);
  await expect(row(page, "codellama:7b")).toHaveAttribute("aria-expanded", "true");
  await expect(row(page, "codellama:7b")).toBeInViewport();
  await page.goto("/models/99999");
  await expect(page.getByText("There is no such model.")).toBeVisible();
});

test("your pick is marked for the right tasks", async ({ page }) => {
  await withRuns(page, ["clear", "math", "below", "old"], { math: { task: "knowledge" } });
  await page.goto("/models");
  await expect(item(page, "llama3\\.2:3b").locator(".pickchip")).toHaveText("Your pick for math and knowledge");
  await expect(page.locator(".pickchip")).toHaveCount(1);
  await expect(row(page, "smollm2:360m")).toContainText("Math 1 of 10");
  await expect(row(page, "mistral-nemo")).toContainText("Knowledge 9 of 10");
  await row(page, "llama3\\.2:3b").click();
  const tests = item(page, "llama3\\.2:3b").locator(".tests li");
  await expect(tests).toHaveText([
    /^Math9 of 10 rightYour pick\. Next best: smollm2:360m\./, /^Knowledge9 of 10 rightYour pick\. Next best: mistral-nemo\./,
    /^Math4 of 10 rightUnder your bar of 7\./, /^Math9 of 10 rightOld run, so it gives no pick\./]);
});

test("a tie is not called better", async ({ page }) => {
  await withRuns(page, ["math"]);
  await page.goto("/models");
  await row(page, "mistral-nemo").click();
  await expect(item(page, "mistral-nemo").locator(".tests li")).toHaveText([/^Math9 of 10 rightLevel with llama3\.2:3b, which won the tie\./]);
});

test("a run that does not count says why, and a cloud model is never your pick", async ({ page }) => {
  await withRuns(page, ["documents", "waiting", "translation", "math"], { waiting: { task: "classification" } });
  await page.goto("/models");
  await row(page, "llama3\\.2:3b").click();
  const tests = item(page, "llama3\\.2:3b").locator(".tests");
  await expect(tests).toContainText("Not reliableThe models never saw the documents.");
  await expect(tests).toContainText("No verdict yet. Unclear answers need you.");
  await expect(tests).toContainText("Scores onlyThis task has no right or wrong.");
  const cloud = part(page, "Cloud, for comparison");
  await cloud.getByRole("button", { name: /^gpt-5\.4-nano/ }).click();
  await expect(cloud).toContainText("10 of 10 rightA yardstick, so it is never your pick.");
  await expect(cloud.locator(".cmdline")).toHaveCount(0);
});

test("an embedding model is told apart", async ({ page }) => {
  await page.goto("/models");
  await row(page, "all-minilm").click();
  await expect(item(page, "all-minilm")).toContainText("Finds text by meaning. It does not write answers.");
  await item(page, "all-minilm").getByRole("link", { name: "Test this model" }).click();
  await expect(page.getByRole("radio", { name: /^Finding text/ })).toBeChecked();
});

test("a model from past runs shows how to get it back", async ({ page }) => {
  await page.goto("/models");
  const past = part(page, "From past runs");
  await expect(past).toContainText("No longer on this computer. Their results stay.");
  await past.getByRole("button", { name: /^an-organisation/ }).click();
  await expect(past).toContainText("To test it again, download it first:");
  await expect(past).toContainText("ollama pull an-organisation");
  await expect(past.getByRole("link", { name: "Test this model" })).toHaveCount(0);
});

test("finding a model by name", async ({ page }) => {
  await page.goto("/models");
  await page.getByRole("searchbox", { name: "Find a model" }).fill("LLAMA");
  await expect(page.locator(".rowb")).toHaveCount(2);
  await page.getByRole("searchbox").fill("nothing like it");
  await expect(page.getByText("No model matches “nothing like it”.")).toBeVisible();
});

for (const width of [360, 1440]) {
  test(`20 models and a 60-character name fit at ${width}`, async ({ page }) => {
    const [first, ...rest] = await allModels(), long = "a-very-long-organisation-name/and-a-model-name-to-match:q4_K_M";
    expect(long.length).toBeGreaterThanOrEqual(60);
    const many = Array.from({ length: 20 }, (_, i) => ({ ...rest[0], id: 500 + i, name: i ? `model-${i}:7b` : long, isInstalled: i % 2 === 0 }));
    await page.route("**/api/models", (r) => r.fulfill({ json: [first, ...many] }));
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/models/500");
    await expect(row(page, "a-very-long")).toHaveAttribute("aria-expanded", "true");
    const past = part(page, "From past runs");
    await expect(past.locator(".rowb")).toHaveCount(5);
    await past.getByRole("button", { name: "Show all 10" }).click();
    await expect(past.locator(".rowb")).toHaveCount(10);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    const cut = await page.locator(".rowb *").evaluateAll((all) => all.filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== "inline").length);
    expect(cut).toBe(0);
  });
}

test.describe("what Ollama says @alone", () => {
  test.beforeEach(quiet);
  test.afterEach(quiet);

  test("Ollama off keeps every model and offers to start it", async ({ page }) => {
    const count = (await allModels()).length;
    await ollama({ off: true });
    await page.route("**/api/ollama/start", async (route) => {
      await ollama({ off: false });
      return route.fulfill({ json: { ok: true, running: true, message: "" } });
    });
    await page.goto("/models");
    await expect(page.getByRole("alert")).toContainText("Ollama is not running.");
    await expect(page.getByRole("alert")).toContainText("Past results are still here.");
    await expect(part(page, "Every model you have used")).toBeVisible();
    await expect(page.locator(".rowb")).toHaveCount(count);
    await expect(page.getByText("No longer on this computer")).toHaveCount(0);
    await page.getByRole("button", { name: "Start Ollama" }).click();
    await expect(part(page, "On this computer").locator(".rowb")).toHaveCount(7);
    expect((await allModels()).length).toBe(count);
  });

  test("no models shows the command", async ({ page }) => {
    await ollama({ installed: [] });
    await page.goto("/models");
    await expect(heading(page)).toHaveText("Models");
    await expect(page.getByRole("heading", { name: "No models on this computer yet" })).toBeVisible();
    await expect(page.getByText("ollama pull qwen3:1.7b")).toBeVisible();
    await expect(part(page, "From past runs")).toBeVisible(); // past results do not go away
  });

  test("look again finds a new model", async ({ page }) => {
    await page.goto("/models");
    await expect(part(page, "On this computer").locator(".rowb")).toHaveCount(7);
    await ollama({ installed: ["llama3.2:3b", "brand-new:1b"] });
    await page.getByRole("button", { name: "Look again" }).click();
    await expect(part(page, "On this computer").locator(".rowb")).toHaveCount(2);
    await expect(row(page, "brand-new:1b")).toContainText("Not tested yet");
    await expect(page.getByRole("status")).toHaveText("2 models on this computer.");
  });
});
