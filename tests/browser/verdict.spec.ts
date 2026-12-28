import type { Page } from "@playwright/test";
import { expect, runId, tab, test } from "./helpers";

const show = async (page: Page, name: string) => {
  await page.goto(`/runs/${runId(name)}`);
  await expect(page.getByRole("region", { name: "Every answer" })).toBeVisible();
};
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const tile = (page: Page, model: string, question: number) =>
  page.getByRole("button", { name: new RegExp(`^${model.replace(".", "\\.")}, question ${question}:`) });
const panel = (page: Page) => page.getByRole("complementary", { name: "One answer" });
const MATCHES = "Pick llama3.2:3b. It matches a model over three times its size.";

const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("picks and explains", async ({ page }) => {
  await show(page, "math");
  await expect(heading(page)).toHaveText(MATCHES);
  await expect(page).toHaveTitle(/Pick llama3\.2:3b/);
  await expect(page.getByText("It ties mistral-nemo at 9 of 10")).toBeVisible();
  await expect(page.locator(".map .pt.best")).toHaveCount(1);
  await expect(page.locator(".map .pt.best")).toContainText("llama3.2:3b");
  await expect(page.locator("tr.best")).toContainText("llama3.2:3b");
  await expect(page.locator(".b-pick")).toHaveCount(1);
  await expect(page.getByText("Math word problems, 10 questions. Your bar was 7 of 10.")).toBeVisible();

  await page.getByText("How sure is this?").click();
  await expect(page.getByText("disagree on 2 of 10 questions")).toBeVisible();

  const column = page.getByRole("columnheader").filter({ hasText: "30000" });
  await expect(column).toHaveAttribute("title", /apple tree/);
  await expect(panel(page)).toContainText("llama3.2:3b on question 7"); // the one the pick got wrong
});

test("use this model shows the command, and Escape gives the focus back", async ({ page }) => {
  await show(page, "math");
  const use = page.getByRole("button", { name: "Use this model" });
  await use.click();
  const dialog = page.getByRole("dialog", { name: "Use llama3.2:3b" });
  await expect(dialog).toContainText("ollama run llama3.2:3b");
  await expect(dialog).toContainText("2.0 GB");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(use).toBeFocused();
});

test("make it surer lists the questions the top two disagree on", async ({ page }) => {
  await show(page, "math");
  await page.getByRole("button", { name: "Make it surer" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("listitem")).toHaveCount(2);
  await expect(dialog).toContainText("bakery");
  await expect(dialog.getByRole("link", { name: "Add questions" })).toHaveAttribute("href", "/datasets");
});

test("choosing a size changes the pick", async ({ page }) => {
  await show(page, "math");
  await page.getByRole("radio", { name: "Up to 1 GB" }).check();
  await expect(heading(page)).toHaveText("Nothing this small is good enough.");
  await expect(page.locator(".slab .sub")).toHaveText("The best up to 1 GB, smollm2:360m, got 3 of 10. Your bar is 7. llama3.2:3b clears it, at 2.0 GB.");
  await expect(page.locator(".map .pt.best, tr.best")).toHaveCount(0);
  await expect(page.locator(".map .pt.out")).toHaveCount(3);
  await page.getByRole("button", { name: "Allow a bigger model" }).click();
  await expect(heading(page)).toHaveText(MATCHES);
  await expect(heading(page)).toBeFocused();
  await expect(page.getByRole("radio", { name: "Any size" })).toBeChecked();
});

test("every tile opens its answer", async ({ page }) => {
  await show(page, "math");
  const tiles = page.locator("button.cell");
  await expect(tiles).toHaveCount(70);
  for (let i = 0; i < 70; i++) {
    const name = (await tiles.nth(i).getAttribute("aria-label"))!;
    const [, model, question, result] = /^(.+), question (\d+): (right|wrong)/.exec(name)!;
    await tiles.nth(i).click();
    await expect(tiles.nth(i)).toHaveAttribute("aria-pressed", "true");
    await expect(panel(page).getByRole("heading")).toHaveText(`${model} on question ${question}`);
    await expect(panel(page)).toContainText(result === "right" ? "I went through it one step at a time." : "I put the numbers together.");
  }
  await expect(page.locator("button.cell[aria-pressed=true]")).toHaveCount(1);
});

test("correcting a score changes the verdict, and undo restores it", async ({ page }) => {
  await show(page, "edit");
  await tile(page, "mistral-nemo", 6).click();
  await panel(page).getByRole("button", { name: "Score is wrong? Mark it right" }).click();
  await expect(heading(page)).toHaveText("Pick mistral-nemo, but only just.");
  await expect(page.getByRole("status")).toContainText("Marked right. Pick mistral-nemo, but only just.");
  await expect(panel(page)).toContainText("Right, changed by you");
  await expect(tile(page, "mistral-nemo", 6)).toHaveAccessibleName(/right, changed by you/);
  await expect(page.locator("tr.best .sc")).toHaveText("10");

  await page.reload();
  await expect(heading(page)).toHaveText("Pick mistral-nemo, but only just.");
  await tile(page, "mistral-nemo", 6).click();
  const undo = panel(page).getByRole("button", { name: "Undo your change" });
  await undo.click();
  await expect(heading(page)).toHaveText(MATCHES);
  await expect(panel(page).getByRole("button", { name: "Score is wrong? Mark it right" })).toBeFocused();
});

test.describe("when a change cannot be saved", () => {
  test.use({ expectedErrors: /500/ });
  test("it says so and changes nothing", async ({ page }) => {
    await page.route("**/api/answers/**", (route) => route.fulfill({ status: 500, body: "{}" }));
    await show(page, "math");
    await tile(page, "mistral-nemo", 6).click();
    await panel(page).getByRole("button", { name: /Mark it right/ }).click();
    await expect(panel(page).getByRole("alert")).toContainText("Your change was not saved");
    await expect(heading(page)).toHaveText(MATCHES);
    await expect(tile(page, "mistral-nemo", 6)).toHaveAccessibleName(/wrong/);
  });
});

test("100 questions are grouped", async ({ page }) => {
  await show(page, "hundred");
  const groups = page.locator("details.group");
  await expect(groups).toHaveCount(3);
  await expect(groups.locator("summary")).toHaveText(["They disagree, 15 questions", "None got it right, 5 questions", "All got it right, 80 questions"]);
  await expect(groups.nth(0)).toHaveAttribute("open", "");
  await expect(page.locator("button.cell:visible")).toHaveCount(45);
  await expect(page.locator("button.cell[aria-pressed=true]")).toBeVisible(); // what is open first is in the open group
  await expect(groups.nth(0).getByRole("table")).toHaveCount(2); // blocks of ten
  await groups.nth(2).locator("summary").click();
  await expect(page.locator("button.cell:visible")).toHaveCount(45 + 240);
  await tile(page, "smollm2:360m", 80).click();
  await expect(panel(page).getByRole("heading")).toHaveText("smollm2:360m on question 80");
});

test("HTML in an answer is shown as text", async ({ page }) => {
  await show(page, "odd");
  await page.locator("button.cell[aria-label*='question 1:']").first().click();
  await expect(panel(page)).toContainText('<img src=x onerror="window.__ran=1"><b>bold</b>');
  await page.locator("button.cell[aria-label*='question 1:']").last().click();
  await expect(panel(page)).toContainText('<img src=x onerror="window.__ran=1">');
  await page.waitForTimeout(200);
  expect(await page.evaluate(() => (window as { __ran?: number }).__ran)).toBeUndefined();
});

test("a 2,000-line answer scrolls in its own box", async ({ page }) => {
  await show(page, "odd");
  await page.locator("button.cell[aria-label^='an-organisation'][aria-label*='question 2:']").click();
  const words = panel(page).getByRole("region", { name: "Full answer" });
  await expect(words).toContainText("line 2000");
  const box = await words.evaluate((e) => ({ seen: e.clientHeight, all: e.scrollHeight }));
  expect(box.seen).toBeLessThan(400);
  expect(box.all).toBeGreaterThan(20_000);
  await words.focus();
  await page.keyboard.press("End");
  await expect.poll(() => words.evaluate((e) => e.scrollTop)).toBeGreaterThan(1000);
});

for (const width of [360, 820, 1100, 1440]) {
  test(`long model names and long words do not break the page at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await show(page, "odd");
    for (const question of [1, 2, 3]) {
      await page.locator(`button.cell[aria-label*='question ${question}:']`).first().click();
      await expect(panel(page).getByRole("region", { name: "Full answer" })).not.toBeEmpty();
      expect(await sideways(page)).toBeLessThanOrEqual(0);
    }
    const outside = await page.locator(".who, .slab h1, .slab .sub, .card").evaluateAll((all) => all.filter((e) => e.scrollWidth > e.clientWidth + 1).length);
    expect(outside).toBe(0);
  });
}

test("one model with no answers keeps the others", async ({ page }) => {
  await show(page, "stopped");
  await expect(heading(page)).toHaveText(MATCHES);
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("codellama:7b could not answer 4 of 10 questions, so it has no score.");
  await expect(alert.getByRole("button", { name: "Try it again" })).toBeVisible();
  await expect(page.locator("tr", { hasText: "codellama:7b" }).locator(".sc")).toHaveText("–");
  await tile(page, "codellama:7b", 8).click();
  await expect(panel(page)).toContainText("No answer");
  await expect(panel(page)).toContainText("It is not counted as wrong.");
  await expect(panel(page)).not.toContainText("Mark it");
});

test.describe("trying again when it is refused", () => {
  test.use({ expectedErrors: /409/ });
  test("says why, and offers a new run", async ({ page }) => {
    await page.route("**/retry", (route) => route.fulfill({ status: 409, json: { detail: "Ollama is not running. Start it, then try again." } }));
    await show(page, "stopped");
    await page.getByRole("button", { name: "Try it again" }).click();
    await expect(page.getByRole("alert")).toContainText("Ollama is not running. Start it, then try again.");
    await expect(page.getByRole("alert").getByRole("link", { name: "Start a new run" })).toHaveAttribute("href", /^\/new\?dataset=\d+&models=/); // with the same questions
  });
});

test.describe("when the run cannot be read", () => {
  test.use({ expectedErrors: /500|404/ });
  test("a failed request offers one way forward", async ({ page }) => {
    let broken = true;
    await page.route("**/sheet", (route) => (broken ? route.fulfill({ status: 500, body: "oops" }) : route.continue()));
    await page.goto(`/runs/${runId("math")}`);
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("EvalBench could not read this run.");
    await expect(alert.getByRole("button")).toHaveCount(1);
    broken = false;
    await alert.getByRole("button", { name: "Try again" }).click();
    await expect(heading(page)).toHaveText(MATCHES);
  });

  test("an answer that cannot be read says so in its panel, and the verdict stays", async ({ page }) => {
    await page.route("**/items/*", (route) => route.fulfill({ status: 500, body: "oops" }));
    await show(page, "math");
    await expect(panel(page).getByRole("alert")).toContainText("EvalBench could not read this answer.");
    await expect(heading(page)).toHaveText(MATCHES);
  });

  test("a run that is not there says so", async ({ page }) => {
    await page.goto("/runs/99999");
    await expect(heading(page)).toHaveText("There is no run 99999.");
    await expect(page.getByRole("link", { name: "See all runs" })).toHaveAttribute("href", "/runs");
  });
});

test("no number is drawn before its data arrives, and the slab keeps its height", async ({ page }) => {
  let letGo = () => {};
  const held = new Promise<void>((done) => (letGo = done));
  await page.route("**/api/eval-runs/*/verdict*", async (route) => { await held; await route.continue(); });
  await page.goto(`/runs/${runId("math")}`);
  await expect(heading(page)).toHaveText("Reading the answers");
  expect(await page.locator("main").innerText()).not.toMatch(/\d/);
  const before = (await page.locator(".slab").boundingBox())!.height;
  letGo();
  await expect(heading(page)).toHaveText(MATCHES);
  const after = (await page.locator(".slab").boundingBox())!.height;
  expect(Math.abs(after - before)).toBeLessThan(90);
});

test("whole page by keyboard", async ({ page }) => {
  await show(page, "math");
  await expect(panel(page).getByRole("button", { name: /Mark it right/ })).toBeVisible();
  const at = () => page.evaluate(() => {
    const e = document.activeElement as HTMLElement;
    return e.getAttribute("aria-label") ?? (e instanceof HTMLInputElement ? e.labels![0].textContent! : e.innerText);
  });
  const stops: string[] = [];
  for (let i = 0; i < 22; i++) {
    await tab(page);
    stops.push((await at()).split("\n")[0]);
    if (stops.at(-1) === "Blind vote in the Arena") break;
  }
  expect(stops.slice(6)).toEqual([
    "Any size", "Use this model", "Make it surer", "llama3.2:3b, question 7: wrong, answered 10000, expected 9800", "How sure is this?",
    "Full answer", "Score is wrong? Mark it right", "How answers are checked", "CSV", "Markdown", "JSON", "Compare two models", "Blind vote in the Arena"]);

  await page.locator("button.cell[tabindex='0']").focus();
  await page.keyboard.press("ArrowRight");
  expect(await at()).toContain("llama3.2:3b, question 8");
  await page.keyboard.press("ArrowDown");
  expect(await at()).toContain("mistral-nemo, question 8");
  await page.keyboard.press("Enter");
  await expect(panel(page).getByRole("heading")).toHaveText("mistral-nemo on question 8");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowLeft");
  expect(await at()).toContain("llama3.2:3b, question 7");
});

test("an unclear answer is a tile of its own, and can be settled in the panel", async ({ page }) => {
  await show(page, "waiting");
  await expect(heading(page)).toHaveText("Almost there. 2 answers need you.");
  await expect(page.locator(".map .reach")).toHaveCount(2);
  await tile(page, "llama3.2:3b", 9).click();
  await expect(panel(page).getByRole("heading")).toHaveText("llama3.2:3b on question 9");
  await expect(panel(page)).toContainText("The expected number is there, but another number comes after it.");
  await expect(panel(page).getByRole("button", { name: "Right" })).toBeVisible();
  await expect(panel(page).getByRole("button", { name: "Wrong" })).toBeVisible();
  await expect(page.locator(".cell.unk")).toHaveCount(2);
});

for (const [name, title] of [
  ["clear", "Pick llama3.2:3b. Nothing else came close."], ["below", "None of these is good enough yet."],
  ["nobody", "No local model finished."], ["one", MATCHES],
]) {
  test(`the ${name} run opens with its own sentence`, async ({ page }) => {
    await show(page, name);
    await expect(heading(page)).toHaveText(title);
    await expect(page.locator(".slab .b-pick")).toHaveCount(1);
    if (name === "nobody") await expect(page.getByRole("radio")).toHaveCount(0);
    if (name === "one") await expect(page.getByText("1 of 1").first()).toBeVisible();
  });
}

test("the quiet row downloads and leads on", async ({ page }) => {
  await show(page, "math");
  const more = page.getByRole("navigation", { name: "More from this run" });
  for (const [name, format] of [["CSV", "csv"], ["Markdown", "md"], ["JSON", "json"]]) {
    const wait = page.waitForEvent("download");
    await more.getByRole("link", { name }).click();
    expect((await wait).suggestedFilename()).toBe(`eval_run_${runId("math")}.${format}`);
  }
  await more.getByRole("link", { name: "Compare two models" }).click();
  await expect(page).toHaveURL(/\/compare$/);
});
