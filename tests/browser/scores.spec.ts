import type { Page } from "@playwright/test";
import { API, expect, runId, test } from "./helpers";

const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const reader = (page: Page) => page.getByRole("region", { name: "Side by side" });
const show = async (page: Page, name: string, title: string) => {
  await page.goto(`/runs/${runId(name)}`);
  await expect(heading(page)).toHaveText(title);
};
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("translation shows no pick and no yellow row", async ({ page }) => {
  await show(page, "translation", "No pick for translation. Read and compare.");
  await expect(page.locator("tr.best, .pt.best, .cell")).toHaveCount(0);
  await expect(page.locator(".b-pick")).toHaveCount(1); // the slab's one action
  await expect(page.getByRole("img", { name: /llama3\.2:3b: average \d+ of 100\. mistral-nemo: average \d+ of 100/ })).toBeVisible();
  await page.getByRole("button", { name: "Read them side by side" }).click();
  await expect(reader(page).getByRole("heading", { name: "Side by side" })).toBeFocused();
  const table = page.getByRole("region", { name: "Every score" });
  await expect(table).toContainText("They compare wording, not quality.");
  await expect(table.getByRole("rowheader")).toHaveText([/Same letters/, /Same words in order/]);
  await expect(page.getByText(/^English to French, \d+ sentences\. Run of/)).toBeVisible();
});

test("the chosen question is marked in the strip", async ({ page }) => {
  await show(page, "translation", "No pick for translation. Read and compare.");
  const chosen = page.locator(".strip circle.sel"), places = () => chosen.evaluateAll((all) => all.map((c) => c.getAttribute("cx")));
  await expect(chosen).toHaveCount(2); // one for each model
  const before = await places();
  await reader(page).getByRole("navigation").getByRole("button").nth(3).click();
  await expect(reader(page)).toContainText("Sentence 4 of");
  await expect(reader(page).locator("[aria-current]")).toHaveCount(1);
  await expect(chosen).toHaveCount(2);
  expect(await places()).not.toEqual(before);
  // Nothing covers it.
  expect(await page.locator(".strip g[data-model]").evaluateAll((rows) => rows.map((r) => [...r.querySelectorAll("circle")].pop()!.getAttribute("class")))).toEqual(["sel", "sel"]);
});

test("chat has no score that ranks models", async ({ page }) => {
  await show(page, "chat", "No pick for chat. Read and compare.");
  await expect(page.locator(".slab.solo")).toBeVisible();
  await expect(page.locator(".strip, .map")).toHaveCount(0);
  await expect(page.locator(".two h3 span")).toHaveCount(0); // no "71 of 100" beside an answer
  await expect(page.getByRole("region", { name: "Every score" })).toContainText("An average, from 0 to 100. It describes the writing, not its quality.");
  await expect(page.locator(".two > div")).toHaveCount(2);
});

for (const [name, why] of [["unreliable", "scored by matching words"], ["documents", "never shown the documents"]]) {
  test(`an unreliable run shows no number for its scores: ${name}`, async ({ page }) => {
    await show(page, name, "These old scores don't count. Run it again.");
    await expect(page.locator(".slab .sub")).toContainText(why);
    await expect(page.locator(".strip, .map, .sctab, .cell, .two h3 span")).toHaveCount(0);
    expect(await page.locator("main").innerText()).not.toMatch(/of 100|\d+ of \d+ right/);
    await page.getByRole("button", { name: "Read the old answers" }).click();
    await expect(reader(page).getByRole("region", { name: "Answer from llama3.2:3b" })).not.toBeEmpty();
    if (name === "documents") await expect(reader(page)).toContainText("The document they should have seen");
  });
}

test("a re-scored run can be corrected and still gives no pick", async ({ page }) => {
  const TITLE = "No pick from this old run. Its scores are corrected.";
  await show(page, "old-edit", TITLE);
  await expect(page.locator(".pt.best, tr.best, .map .bar, .map .barl")).toHaveCount(0);
  await expect(page.getByRole("radio")).toHaveCount(0);
  await expect(page.locator(".slab .b-pick")).toHaveText("Run these questions again");
  await expect(page.getByText(/^Math word problems, 10 questions\. Old run, .*, checked again with today’s rules\./)).toBeVisible();
  const score = page.locator(".g tbody tr", { hasText: "llama3.2:3b" }).locator(".sc");
  await expect(score).toHaveText("9");
  await page.getByRole("button", { name: /^llama3\.2:3b, question 7: wrong/ }).click();
  await page.getByRole("button", { name: "Score is wrong? Mark it right" }).click();
  await expect(score).toHaveText("10");
  await expect(page.locator(".slab .sub")).toContainText("llama3.2:3b got 10 of 10");
  await expect(heading(page)).toHaveText(TITLE);
  await expect(page.locator(".pt.best, tr.best")).toHaveCount(0);
});

test("an old run without speeds has no empty map, and does not claim that a model said nothing", async ({ page }) => {
  await show(page, "old-search", "No pick from this old run. Its scores are unchanged.");
  await expect(page.locator(".map")).toHaveCount(0);
  await expect(page.locator(".slab.solo")).toBeVisible();
  const wrong = page.getByRole("button", { name: /^mistral-nemo, question 1: wrong, expected/ });
  await expect(wrong).toHaveText("wrong");
  await wrong.click();
  await expect(page.getByRole("complementary", { name: "One answer" })).toContainText("Not recorded");
});

test("three answers stand next to each other at 1300", async ({ page }) => {
  await page.setViewportSize({ width: 1300, height: 900 });
  await show(page, "six", "No pick for translation. Read and compare.");
  await expect(page.locator(".two > div")).toHaveCount(3);
  expect(new Set(await page.locator(".two > div").evaluateAll((all) => all.map((e) => Math.round(e.getBoundingClientRect().top)))).size).toBe(1);
});

test("six models can be compared three at a time", async ({ page }) => {
  await show(page, "six", "No pick for translation. Read and compare.");
  const columns = page.locator(".two > div h3"), choose = (n: number) => page.getByRole("combobox", { name: `Model in place ${n}` });
  await expect(columns).toHaveText([/^llama3\.2:3b/, /^mistral-nemo/, /^codellama:7b/]); // the three closest first
  await choose(1).selectOption({ label: "functiongemma" });
  await expect(columns).toHaveText([/^functiongemma/, /^mistral-nemo/, /^codellama:7b/]);
  await choose(3).selectOption({ label: "functiongemma" }); // one that is shown already changes places
  await expect(columns).toHaveText([/^codellama:7b/, /^mistral-nemo/, /^functiongemma/]);
  await reader(page).getByRole("navigation").getByRole("button").nth(1).click();
  await expect(columns).toHaveText([/^codellama:7b/, /^mistral-nemo/, /^functiongemma/]); // and stays for the next question
  await expect(page.locator(".strip g[data-model]")).toHaveCount(6);
});

test("run it again carries the questions over", async ({ page }) => {
  await show(page, "documents", "These old scores don't count. Run it again.");
  await page.getByRole("link", { name: "Run it again" }).click();
  await expect(page).toHaveURL(/\/new\?dataset=\d+&models=\d+%2C\d+$/);
  await expect(page.getByRole("radio", { name: /^Answers from documents\s*10 questions/ })).toBeChecked();
  await expect(page.getByRole("group", { name: "Models" }).getByRole("checkbox", { checked: true })).toHaveCount(2);
  for (const name of [/llama3\.2:3b/, /mistral-nemo/]) await expect(page.getByRole("checkbox", { name })).toBeChecked();
  let sent: Record<string, unknown> = {};
  await page.route("**/api/eval-runs", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    sent = route.request().postDataJSON();
    return route.fulfill({ status: 201, json: await (await fetch(`${API}/eval-runs/${runId("documents")}`)).json() }); // nothing is started
  });
  await page.getByRole("button", { name: "Start the run" }).click();
  await expect.poll(() => sent.taskType).toBe("rag");
  expect(sent.modelIds).toHaveLength(2);
  expect(sent.datasetId).toBe(Number(new URL(page.url()).searchParams.get("dataset")));
});

test("summaries say the score is a hint", async ({ page }) => {
  await show(page, "summaries", "No pick for summaries. Read and compare.");
  await expect(page.locator(".slab .sub")).toContainText("mistral-nemo stays closer to the expected wording, at 45 against 41 of 100. That is a hint, not a verdict.");
  await expect(reader(page).getByRole("region", { name: "The article" })).toBeVisible();
});

for (const width of [360, 820, 1100, 1440]) {
  test(`scores fit the page at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    for (const name of ["six", "summaries", "documents", "old"]) {
      await page.goto(`/runs/${runId(name)}`);
      await expect(heading(page)).toContainText(/No pick|These old/);
      if (name !== "old") await expect(page.locator(".two > div").first()).toBeVisible();
      expect(await sideways(page), name).toBeLessThanOrEqual(0);
    }
    if (width <= 820) {
      await page.goto(`/runs/${runId("six")}`);
      await reader(page).getByRole("button", { name: "Next sentence" }).click(); // the list is folded into a menu
      await expect(reader(page).getByRole("combobox", { name: "Choose a sentence" })).toHaveValue(/\d+/);
      await expect(reader(page)).toContainText("Sentence 2 of");
    }
  });
}
