import type { Page } from "@playwright/test";
import { API, expect, quiet, test } from "./helpers";

let made = 0;
const fresh = (name: string) => `${name} ${Date.now()}-${++made}`;
const part = (page: Page, name: string) => page.getByRole("region", { name, exact: true });
const row = (page: Page, name: string) => page.getByRole("button", { name: new RegExp(`^${name.replace(/[()+.?]/g, "\\$&")}`) });
const item = (page: Page, name: string) => page.getByRole("listitem").filter({ has: row(page, name) });
const how = (page: Page, name: string) => page.getByRole("radio", { name: new RegExp(`^${name}`) });
const save = (page: Page) => page.getByRole("button", { name: /^Save/ });
const file = (page: Page, name: string, text: string) =>
  page.locator('input[type="file"]').setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

async function add(page: Page, way: "Write them" | "Import a file" = "Write them") {
  await page.goto("/datasets");
  await page.getByRole("button", { name: "Add your own" }).click();
  await expect(page.getByRole("heading", { name: "Add your own questions" })).toBeFocused();
  await page.getByRole("radio", { name: way }).check();
}
async function write(page: Page, pairs: [string, string][]) {
  for (const [i, [question, answer]] of pairs.entries()) {
    await page.getByRole("textbox", { name: `Question ${i + 1}`, exact: true }).fill(question);
    await page.getByRole("textbox", { name: `Expected answer ${i + 1}`, exact: true }).fill(answer);
  }
}
async function create(name: string, more: object = {}) {
  const made = await fetch(`${API}/datasets`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, items: [{ input: "What is 2 plus 5?", expectedOutput: "7" }], ...more }) });
  return made.json();
}

test("the built-in sets are listed by what they can tell", async ({ page }) => {
  await page.goto("/datasets");
  await expect(part(page, "These can name a pick").locator(".rowb")).toHaveCount(16);
  await expect(part(page, "These give scores only").locator(".rowb")).toHaveCount(4);
  await row(page, "Math word problems10").or(row(page, "Math word problems")).first().click();
  const open = part(page, "These can name a pick").locator("li").first();
  await expect(open).toContainText("Natalia sold clips");
  await expect(open).toContainText("A lead is clear when one model is right on at least 6 questions");
  await expect(open).toContainText("Taken fromGSM8K");
  await expect(open).toContainText("so it cannot be changed or deleted");
  await expect(open.getByRole("button", { name: "Delete" })).toHaveCount(0);
  await open.getByRole("link", { name: /^\d+ runs$/ }).click();
  await expect(page.getByText("Only runs of Math word problems.")).toBeVisible();
});

test("a set opens by address", async ({ page }) => {
  const sets: { id: number; title: string }[] = await (await fetch(`${API}/datasets`)).json();
  await page.goto(`/datasets/${sets.find((s) => s.title === "Spam or not spam")!.id}`);
  await expect(row(page, "Spam or not spam")).toHaveAttribute("aria-expanded", "true");
  await expect(row(page, "Spam or not spam")).toBeInViewport();
});

test.describe("from questions to a verdict @alone", () => {
  test.beforeEach(quiet);
  test.afterEach(quiet);

  test("write three questions, save, and start a run with them", async ({ page }) => {
    const name = fresh("Shop sums");
    await add(page);
    await page.getByRole("textbox", { name: "Name" }).fill(name);
    await write(page, [["How much is 3 plus 4?", "7"], ["How much is 5 plus 6?", "11"], ["How much is 9 minus 1?", "8"]]);
    await save(page).click();
    await expect(row(page, name)).toBeFocused();
    await expect(row(page, name)).toHaveAttribute("aria-expanded", "true");
    await expect(item(page, name)).toContainText("How much is 5 plus 6?");
    await item(page, name).getByRole("link", { name: "Start a run" }).click();
    await expect(page.getByRole("radio", { name: new RegExp(name) })).toBeChecked();
    await expect(page.locator(".side")).toContainText("at least 3 of 3 right");
    await page.getByRole("button", { name: "Start the run" }).click();
    await expect(page).toHaveURL(/\/runs\/\d+$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("None of these is good enough yet.", { timeout: 20_000 }); // the fake models do not know them
    await expect(page.getByText(`${name}, 3 questions.`)).toBeVisible();
  });
});

test("import a CSV and a JSON file", async ({ page }) => {
  const name = fresh("prices");
  await add(page, "Import a file");
  await expect(save(page)).toBeDisabled();
  await file(page, `${name}.csv`, 'question,answer\n"One, plus one?",2\nTwo plus two?,4\nThree plus three?,6\nFour plus four?,8');
  await expect(page.getByText("4 questions read. The first three:")).toBeVisible();
  await expect(page.locator("#add .qs li")).toHaveText([/One, plus one\?2/, /Two plus two\?4/, /Three plus three\?6/]);
  await expect(page.getByRole("textbox", { name: "Name" })).toHaveValue(name);
  await page.getByRole("button", { name: "Save 4 questions" }).click();
  await expect(item(page, name)).toContainText("Four plus four?");

  const other = fresh("towns");
  await add(page, "Import a file");
  await how(page, "A short fact").check();
  await file(page, `${other}.json`, JSON.stringify([{ question: "Capital of France?", answer: "Paris" }]));
  await page.getByRole("button", { name: "Save 1 question" }).click();
  await expect(row(page, other)).toContainText("Short facts");
});

test("questions can be pasted, and a set for finding text needs its candidates", async ({ page }) => {
  await add(page, "Import a file");
  await page.getByRole("textbox", { name: "Name" }).fill(fresh("Search"));
  await page.getByRole("button", { name: "paste it" }).click();
  await how(page, "The right text is found").check();
  await expect(page.getByRole("region", { name: "Example" })).toContainText("candidates");
  await page.getByRole("textbox", { name: "Paste your questions" }).fill('[{"question": "Japan?", "answer": "Tokyo is in Japan."}]');
  await expect(page.getByRole("alert").filter({ hasText: "JSON item 1 has no candidates." })).toBeVisible();
  await page.getByRole("textbox", { name: "Paste your questions" }).fill('[{"question": "Japan?", "answer": "Tokyo is in Japan.", "candidates": ["Tokyo is in Japan.", "Paris is in France."]}]');
  await page.getByRole("button", { name: "Save 1 question" }).click();
  await expect(page.getByText("Among: Tokyo is in Japan. / Paris is in France.")).toBeVisible();
});

test("a bad row is named", async ({ page }) => {
  await add(page, "Import a file");
  await file(page, "broken.csv", "question,answer\nOne plus one?,2\nTwo plus two?,");
  await expect(page.getByRole("alert").filter({ hasText: "broken.csv was not read. CSV row 3 has no expected answer." })).toBeVisible();
  await expect(save(page)).toBeDisabled();
  await page.getByRole("radio", { name: "Write them" }).check(); // the same for questions you write
  await page.getByRole("textbox", { name: "Question 1", exact: true }).fill("Alone?");
  await save(page).click();
  await expect(page.locator(".warn")).toHaveText("Question 1 has no expected answer.");
  await expect(page.getByRole("textbox", { name: "Expected answer 1" })).toBeFocused();
});
test.use({ expectedErrors: /status of 400/ });

test("answers that do not suit the check are warned about, not refused", async ({ page }) => {
  const name = fresh("Vague");
  await add(page);
  await page.getByRole("textbox", { name: "Name" }).fill(name);
  await write(page, [["How much is left?", "about half"]]);
  await save(page).click();
  await expect(page.locator("#add").getByRole("status")).toContainText("1 of 1 expected answers is not one number, such as “about half”.");
  await page.getByRole("button", { name: "Save anyway" }).click();
  await expect(row(page, name)).toBeVisible();
});

test("a document goes with its question, and answers without a check choose what they are for", async ({ page }) => {
  const name = fresh("Leaflets");
  await add(page);
  await page.getByRole("textbox", { name: "Name" }).fill(name);
  await how(page, "It cannot").check();
  await page.getByRole("radio", { name: "Chat", exact: true }).check();
  await expect(page.getByText("no lead can be called clear")).toHaveCount(0);
  await how(page, "Against a document").check();
  await write(page, [["When does the shop open?", "9"]]);
  await save(page).click();
  await expect(page.locator(".warn")).toHaveText("Question 1 has no document.");
  await page.getByRole("textbox", { name: "Document, question 1" }).fill("The shop opens at 9.");
  await save(page).click();
  await expect(item(page, name)).toContainText("The shop opens at 9.");
  await expect(row(page, name)).toContainText("Answers from documents");
});

for (const [set, more] of [["Common myths, multiple choice", null], ["Small Python functions", "Tests"], ["Match a query to its text", "Texts to choose from"]] as const) {
  test(`copy a built-in set and change it: ${set}`, async ({ page }) => {
    const sets: { id: number; title: string; task: string; itemCount: number }[] = await (await fetch(`${API}/datasets`)).json();
    const from = sets.find((s) => s.title === set)!, name = fresh("Mine");
    await page.goto(`/datasets/${from.id}`);
    await page.getByRole("button", { name: "Copy and edit" }).click();
    await expect(page.getByRole("textbox", { name: "Name" })).toHaveValue(`${set}, my copy`);
    await page.getByRole("textbox", { name: "Name" }).fill(name);
    if (more) await expect(page.getByRole("textbox", { name: new RegExp(`^${more}.*question 1$`) })).not.toBeEmpty();
    await page.getByRole("textbox", { name: "Question 1", exact: true }).fill("A question of my own?");
    await save(page).click();
    await expect(row(page, name)).toBeFocused();
    const copy = (await (await fetch(`${API}/datasets`)).json()).find((s: { name: string }) => s.name === name);
    expect([copy.task, copy.itemCount, copy.builtIn]).toEqual([from.task, from.itemCount, false]);
    // All else is as it was.
    const [before, after] = await Promise.all([from.id, copy.id].map(async (id) => (await (await fetch(`${API}/datasets/${id}`)).json()).items));
    const plain = (all: any[]) => all.map((i) => [i.input.trim(), i.expectedOutput.trim(), i.context && (i.context.startsWith("{") ? JSON.parse(i.context) : i.context)]);
    expect(plain(after).slice(1)).toEqual(plain(before).slice(1));
    expect(plain(after)[0][2]).toEqual(plain(before)[0][2]);
  });
}

test("a used set cannot be deleted and says why, and an unused one can", async ({ page }) => {
  await page.goto("/datasets");
  await row(page, "Adding numbers").click();
  await expect(item(page, "Adding numbers")).toContainText("It was used in 1 run, so it cannot be changed or deleted. Those runs would lose their questions.");
  await expect(item(page, "Adding numbers").getByRole("button", { name: "Delete" })).toHaveCount(0);

  const name = fresh("Short-lived");
  await create(name, { task: "reasoning" });
  await page.reload();
  await row(page, name).click();
  await item(page, name).getByRole("button", { name: "Delete" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("This cannot be undone.");
  await dialog.getByRole("button", { name: "Keep it" }).click();
  await expect(row(page, name)).toBeVisible();
  await item(page, name).getByRole("button", { name: "Delete" }).click();
  await dialog.getByRole("button", { name: "Delete 1 question" }).click();
  await expect(row(page, name)).toHaveCount(0);
});

test("fewer than 6 questions says no clear lead", async ({ page }) => {
  const name = fresh("Few");
  await add(page);
  await expect(page.getByText("With fewer than 6, no lead can be called clear.")).toBeVisible();
  await create(name, { task: "reasoning" });
  await page.reload();
  await expect(row(page, name)).toContainText("Too few for a clear lead");
  await row(page, name).click();
  await expect(item(page, name)).toContainText("With 1 question, no lead can be called clear.");
});

test("a set from before with no task asks for it", async ({ page }) => {
  const name = fresh("From before");
  await create(name);
  await page.goto("/datasets");
  await expect(row(page, name)).toContainText("Say how it is checked");
  await row(page, name).click();
  await how(page, "Against a document").check();
  await page.getByRole("button", { name: "Save how they are checked" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "Question 1 has no document." })).toBeVisible();
  await how(page, "A number").check();
  await page.getByRole("button", { name: "Save how they are checked" }).click();
  await expect(row(page, name)).toContainText("Math");
  await expect(row(page, name)).not.toContainText("Say how");
});

test("leaving unsaved work asks first", async ({ page }) => {
  await page.goto("/models");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Datasets" }).click();
  await page.getByRole("button", { name: "Add your own" }).click();
  await page.getByRole("button", { name: "Cancel" }).click(); // nothing is lost yet, so nothing is asked
  await expect(page.locator("#add")).toHaveCount(0);

  await page.getByRole("button", { name: "Add your own" }).click();
  await write(page, [["Do not lose me", "7"]]);
  const dialog = page.getByRole("dialog"), first = page.getByRole("textbox", { name: "Question 1", exact: true });
  const leaves: (() => Promise<unknown>)[] = [
    () => page.getByRole("button", { name: "Cancel" }).click(),
    () => page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Runs" }).click(),
    () => page.goBack(),
  ];
  for (const leave of leaves) {
    await leave();
    await expect(dialog).toContainText("Leave without saving?");
    await dialog.getByRole("button", { name: "Keep writing" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(first).toHaveValue("Do not lose me");
    await expect(page).toHaveURL(/\/datasets$/);
  }
  await page.goBack();
  await expect(dialog).toBeVisible();
  await page.goBack(); // pressed twice, it still asks
  await expect(dialog).toBeVisible();
  await expect(page).toHaveURL(/\/datasets$/);
  await dialog.getByRole("button", { name: "Leave without saving" }).click();
  await expect(page).toHaveURL(/\/models$/);
});

for (const width of [360, 820, 1440]) {
  test(`the form fits at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await add(page);
    await write(page, [["w".repeat(120), "v".repeat(80)]]);
    const over = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(await over()).toBeLessThanOrEqual(0);
    await page.getByRole("radio", { name: "Import a file" }).check();
    await how(page, "The right text is found").check();
    await file(page, "long.json", JSON.stringify([{ question: "w".repeat(200), answer: "x".repeat(90), candidates: ["x".repeat(90)] }]));
    await expect(page.getByText("1 question read.")).toBeVisible();
    expect(await over()).toBeLessThanOrEqual(0);
  });
}
