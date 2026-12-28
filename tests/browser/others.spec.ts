import { API, expect, ollama, open, runId, tab, test } from "./helpers";

test("the theme choice is remembered", async ({ page }) => {
  const theme = () => page.evaluate(() => document.documentElement.dataset.theme);
  await open(page, "/settings/look");
  await expect(page.getByRole("radio", { name: "Same as this computer" })).toBeChecked();
  await page.getByRole("radio", { name: "Dark" }).check();
  expect(await theme()).toBe("dark");
  await open(page, "/");
  expect(await theme()).toBe("dark");
  await open(page, "/settings/look");
  await expect(page.getByRole("radio", { name: "Dark" })).toBeChecked();
  await page.getByRole("radio", { name: "Same as this computer" }).check();
  expect(await theme()).toBe("light");
});

test("deleting all results asks first and says what goes", async ({ page }) => {
  let asked = 0;
  await page.route("**/api/settings/wipe-data", (r) => { asked++; return r.fulfill({ json: { message: "" } }); });
  await open(page, "/settings/data");
  const button = page.getByRole("button", { name: "Delete all results" }), dialog = page.getByRole("dialog");
  await button.click();
  await expect(dialog).toContainText(/\d+ runs, with their answers and your corrections/);
  await expect(dialog).toContainText("Every blind vote and rating");
  await expect(dialog).toContainText("Your models, questions, keys and settings stay.");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(button).toBeFocused();
  expect(asked).toBe(0);
  await button.click();
  await dialog.getByRole("button", { name: "Delete them" }).click();
  await expect(page.getByText("All results are deleted.")).toBeVisible();
  expect(asked).toBe(1);
});

test("after deleting, a new run with an old number never shows the old one", async ({ page }) => {
  await page.route("**/api/settings/wipe-data", (r) => r.fulfill({ json: {} }));
  await open(page, "/runs");
  await page.locator(`a[href="/runs/${runId("clear")}"]`).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Nothing else came close.");
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("link", { name: "Your data" }).click();
  await page.getByRole("button", { name: "Delete all results" }).click();
  await page.getByRole("button", { name: "Delete them" }).click();
  await expect(page.getByText("All results are deleted.")).toBeVisible();
  await page.route(`**/api/eval-runs/${runId("clear")}/sheet`, () => {}); // the server takes its time
  await page.getByRole("link", { name: "Runs", exact: true }).click();
  await page.locator(`a[href="/runs/${runId("clear")}"]`).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Reading the answers");
});

test.describe("when a page breaks", () => {
  test.use({ expectedErrors: /./ });
  test("the menu stays, and it says what to do", async ({ page }) => {
    await page.route("**/api/guide", (r) => r.fulfill({ json: [{ key: "bleu", label: "BLEU", help: "", tasks: ["no-such-task"] }] }));
    await page.goto("/guide");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("This page stopped working");
    await page.getByRole("link", { name: "Runs" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Runs");
  });
});

test.describe("the Arena @alone", () => {
  test.afterEach(() => ollama({ reset: true }));

  test("a blind vote works by keyboard and names appear after it", async ({ page }) => {
    await open(page, "/arena");
    await page.getByRole("radio", { name: "Two that I choose" }).check();
    await expect(page.getByLabel("First model").getByRole("option", { name: /all-minilm/ })).toHaveCount(0);
    await page.getByLabel("First model").selectOption({ label: "llama3.2:3b" });
    await page.getByLabel("Second model").selectOption({ label: "codellama:7b" });
    await page.getByLabel("Your question").fill("Why is the sky blue?");
    await page.keyboard.press("Enter");

    const a = page.getByRole("region", { name: "Answer A" }), b = page.getByRole("region", { name: "Answer B" });
    await expect(a).toContainText("I am not sure.");
    await expect(page.getByRole("heading", { name: "Which answer is better?" })).toBeFocused();
    await expect(page.locator("main")).not.toContainText(/llama/);

    const stops: string[] = [];
    for (let i = 0; i < 8 && stops.at(-1) !== "A is better"; i++) {
      await tab(page);
      stops.push(await page.evaluate(() => (document.activeElement as HTMLElement).innerText));
    }
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { name: /You chose .*llama/ })).toBeFocused();
    await expect(a).toContainText(/llama/);
    await expect(b).toContainText(/llama/);
    await expect(page.getByRole("button", { name: "A is better" })).toHaveCount(0);

    await page.getByRole("link", { name: "See the ranking" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Ranking");
    await expect(page.getByRole("row", { name: /llama3\.2:3b/ })).toContainText("1");
  });

  test("a model that does not answer leaves nothing to vote on", async ({ page }) => {
    await ollama({ failing: ["codellama:7b"] });
    await open(page, "/arena");
    await page.getByRole("radio", { name: "Two that I choose" }).check();
    await page.getByLabel("First model").selectOption({ label: "llama3.2:3b" });
    await page.getByLabel("Second model").selectOption({ label: "codellama:7b" });
    await page.getByRole("button", { name: "Get two answers" }).click();
    await expect(page.getByRole("alert")).toContainText("codellama:7b did not answer, so there is nothing to vote on.");
    await expect(page.getByRole("button", { name: "A is better" })).toHaveCount(0);
  });
});

test("the Arena needs two models", async ({ page }) => {
  await page.route("**/api/arena/models", (r) => r.fulfill({ json: [] }));
  await open(page, "/arena");
  await expect(page.getByText("A blind vote needs two models that write answers.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Get two answers" })).toHaveCount(0);
});

test("the guide opens at the score you came from", async ({ page }) => {
  await open(page, `/runs/${runId("translation")}`);
  await page.getByRole("link", { name: "Same words in order" }).click();
  await expect(page).toHaveURL(/\/guide\?score=bleu$/);
  const bleu = page.getByRole("heading", { name: /Same words in order.*BLEU/ });
  await expect(bleu).toBeFocused();
  await expect(bleu).toBeInViewport();

  await open(page, `/runs/${runId("math")}`);
  await page.getByText("How sure is this?").click();
  await page.getByRole("link", { name: "How EvalBench decides that" }).click();
  await expect(page.getByRole("heading", { name: "How sure a pick is" })).toBeFocused();

  await open(page, `/runs/${runId("math")}`);
  await page.getByRole("complementary", { name: "One answer" }).getByRole("link", { name: "How answers are checked" }).click();
  await expect(page.getByRole("heading", { name: "Right, wrong and unclear" })).toBeFocused();
});

test("the guide explains every score", async ({ page }) => {
  const scores: { key: string; label: string }[] = await (await fetch(`${API}/guide`)).json();
  await open(page, "/guide");
  for (const { key, label } of scores) {
    const entry = page.locator(`[data-score="${key}"]`);
    await expect(entry).toContainText(label);
    await expect(entry.locator(".how")).not.toBeEmpty();
  }
  await open(page, "/guide?score=nothing-like-it");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Guide");
});
