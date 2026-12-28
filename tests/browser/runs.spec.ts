import type { Page } from "@playwright/test";
import { API, expect, runId, test } from "./helpers";

type Run = { id: number; task: string };
const summaries = async (): Promise<Run[]> => (await fetch(`${API}/eval-runs/summaries`)).json();
const rows = (page: Page) => page.getByRole("list", { name: "Runs" }).getByRole("listitem");
const row = (page: Page, name: string) => rows(page).filter({ has: page.locator(`a[href="/runs/${runId(name)}"]`) });

test("every run is listed with its result", async ({ page }) => {
  await page.goto("/runs");
  await expect(rows(page)).toHaveCount((await summaries()).length);
  for (const [name, words] of [
    ["clear", /llama3\.2:3b.*9 of 10.*Nothing else came close/], ["math", /llama3\.2:3b.*Level with mistral-nemo/], ["below", /No pick.*The best got 4 of 10\. The bar was 7/],
    ["waiting", /answers need you/], ["nobody", /No local model finished/], ["translation", /Scores only/], ["old", /Old run/], ["documents", /Not reliable/],
  ] as const) await expect(row(page, name), name).toContainText(words);
  await expect(row(page, "math")).toContainText("Math word problems");
  await expect(row(page, "math")).toContainText("and 5 more");
  await expect(row(page, "math")).toContainText("2 Nov 2026");
  await expect(row(page, "old").locator(".pickchip")).toHaveCount(0);
  await row(page, "clear").getByRole("link").click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Pick llama3.2:3b. Nothing else came close.");
});

test("above 20 runs you can choose by task", async ({ page }) => {
  await page.goto("/runs");
  const task = page.getByRole("combobox", { name: "Task" });
  await task.selectOption({ label: "Translation" });
  await expect(rows(page)).toHaveCount((await summaries()).filter((r) => r.task === "translation").length);
  const few = (await summaries()).slice(0, 20);
  await page.route("**/api/eval-runs/summaries", (r) => r.fulfill({ json: few }));
  await page.reload();
  await expect(rows(page)).toHaveCount(20);
  await expect(task).toHaveCount(0);
});

test("the runs of one set of questions", async ({ page }) => {
  const translation = (await summaries()).find((r) => r.id === runId("translation")) as Run & { datasetId: number };
  await page.goto(`/runs?dataset=${translation.datasetId}`);
  await expect(page.getByText("Only runs of English to French.")).toBeVisible();
  await expect(rows(page)).toHaveCount(2);
  await page.getByRole("link", { name: "Show every run" }).click();
  await expect(rows(page)).toHaveCount((await summaries()).length);
});

test("no runs yet leads to New run, and the Arena is linked", async ({ page }) => {
  await page.route("**/api/eval-runs/summaries", (r) => r.fulfill({ json: [] }));
  await page.goto("/runs");
  await expect(page.locator("main").getByRole("link", { name: "Start a run" })).toHaveAttribute("href", "/new");
  await expect(page.getByRole("link", { name: "Blind vote in the Arena" })).toHaveAttribute("href", "/arena");
});

const choose = async (page: Page, which: "First" | "Second", run: string, name: string) => {
  const box = page.getByRole("combobox", { name: `${which} model` });
  const all = (await summaries()) as (Run & { models: { id: number; name: string }[] })[];
  const found = all.find((r) => r.id === runId(run))!;
  await box.selectOption(`${found.id}:${found.models.find((m) => m.name === name)!.id}`);
};

test("compare opens directly and explains a mismatch", async ({ page }) => {
  await page.goto("/compare");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Compare two models");
  await choose(page, "First", "math", "llama3.2:3b");
  await choose(page, "Second", "clear", "smollm2:360m");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Pick llama3.2:3b. Nothing else came close.");
  await expect(page).toHaveURL(new RegExp(`/compare\\?a=${runId("math")}%3A\\d+&b=${runId("clear")}%3A\\d+$`));
  await expect(page.locator(".g tbody tr")).toHaveCount(2);
  await expect(page.getByText("Two runs with the same questions and settings. The bar is that of the first: 7 of 10.")).toBeVisible();

  // Both models' answers open, each from its own run.
  for (const [name, says] of [["llama3.2:3b", "The answer is 72."], ["smollm2:360m", "The answer is 96."]]) {
    await page.getByRole("button", { name: new RegExp(`^${name}, question 1:`) }).click();
    await expect(page.getByRole("region", { name: "Full answer" })).toContainText(says);
  }
  await page.reload(); // the address is enough
  await expect(page.locator(".g tbody tr")).toHaveCount(2);

  await choose(page, "Second", "hundred", "mistral-nemo:latest");
  await expect(page.getByRole("alert")).toContainText("These runs used different questions, so their scores do not compare.");
  await expect(page.locator(".g, .slab")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Compare two models");
  await choose(page, "Second", "math", "llama3.2:3b");
  await expect(page.getByRole("alert")).toContainText("Choose two different models.");
});

test("a pair without right or wrong is read side by side", async ({ page }) => {
  await page.goto("/compare");
  await choose(page, "First", "translation", "llama3.2:3b");
  await choose(page, "Second", "six", "codellama:7b");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("No pick for translation. Read and compare.");
  await expect(page.locator(".two > div h3")).toHaveText([/^llama3\.2:3b/, /^codellama:7b/]);
  await expect(page.locator(".two .out")).toHaveCount(2);
});

test("a run that cannot be compared is not offered", async ({ page }) => {
  await page.goto("/compare");
  await expect(page.getByRole("combobox", { name: "First model" })).toBeVisible();
  for (const name of ["old", "documents"]) await expect(page.locator(`option[value^="${runId(name)}:"]`)).toHaveCount(0);
});
test.use({ expectedErrors: /status of 409/ });

for (const width of [360, 820, 1440]) {
  test(`a comparison fits at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/compare");
    await choose(page, "First", "math", "llama3.2:3b");
    await choose(page, "Second", "clear", "smollm2:360m");
    await expect(page.locator(".g tbody tr")).toHaveCount(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
}
