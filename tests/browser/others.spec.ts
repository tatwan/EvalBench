import type { Page } from "@playwright/test";
import { API, expect, ollama, open, runId, tab, test } from "./helpers";

const INVENTED = "sk-invented-key-for-tests";
type Saved = { key: string; value: string | null; isSet: boolean };
const settings = async (): Promise<Saved[]> => (await fetch(`${API}/settings`)).json();
const put = (key: string, value: string) => fetch(`${API}/settings/${key}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value }) });
const save = (page: Page) => page.getByRole("button", { name: "Save settings" }).click();
const provider = (page: Page, name: string) => page.getByRole("group", { name, exact: true });

/** The lists that providers send. Without this, the server would ask the internet. */
async function withLists(page: Page) {
  const models = [{ id: "gpt-5.4-nano", label: "GPT-5.4 nano", capabilities: ["text"] }, { id: "gpt-5.4", label: "GPT-5.4", capabilities: ["text"] }];
  for (const list of ["judge-models", "eval-models"]) {
    await page.route(`**/api/settings/${list}`, async (r) => {
      const has = (await settings()).some((s) => s.key === "openai_api_key" && s.isSet);
      await r.fulfill({ json: { openai: has ? models : [], anthropic: [], gemini: [], groq: [], grok: [] } });
    });
  }
}

test.describe("saving settings @alone", () => {
  let host = "";
  test.beforeEach(async ({ page }) => {
    host = /at (http\S+)\. It/.exec((await (await fetch(`${API}/settings/test-connection`, { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"target":"ollama"}' })).json()).message)![1];
    await withLists(page);
  });
  test.afterEach(async () => { for (const { key } of await settings()) await put(key, ""); });

  test("every setting still saves and loads", async ({ page }) => {
    await open(page, "/settings");
    const address = page.getByLabel("Address of Ollama");
    await address.fill(`${host}/`);
    await page.getByRole("button", { name: "Test Ollama" }).click();
    await expect(page.getByText(/^Ollama answers at .* It has \d+ models\./)).toBeVisible();
    for (const [name, key] of [["OpenAI", INVENTED], ["Anthropic", "sk-ant-invented"], ["Google Gemini", "AIza-invented"], ["Groq", "gsk_invented"], ["xAI Grok", "xai-invented"]]) {
      await provider(page, name).getByLabel("Key").fill(key);
    }
    await provider(page, "Groq").getByLabel("Offer its models in New run").uncheck();
    await save(page);
    await expect(page.getByText("Saved.", { exact: true })).toBeVisible();

    // With a key, the provider's own list of models arrives.
    await provider(page, "OpenAI").getByText("Offer only some of its models").click();
    await provider(page, "OpenAI").getByLabel("GPT-5.4 nano").check();
    await page.getByLabel("Let a judge score answers").check();
    await page.getByLabel("Judge model").selectOption("gpt-5.4");
    await save(page);
    await expect(page.getByText("Saved.", { exact: true })).toBeVisible();

    await open(page, "/settings");
    await expect(address).toHaveValue(`${host}/`);
    await expect(provider(page, "Groq").getByLabel("Offer its models in New run")).not.toBeChecked();
    await expect(provider(page, "OpenAI").getByLabel("Offer its models in New run")).toBeChecked();
    await expect(provider(page, "OpenAI").getByText("1 of 2 models offered")).toBeVisible();
    await expect(page.getByLabel("Let a judge score answers")).toBeChecked();
    await expect(page.getByLabel("Judge model")).toHaveValue("gpt-5.4");
    for (const name of ["OpenAI", "Anthropic", "Google Gemini", "Groq", "xAI Grok"]) await expect(provider(page, name).getByText("A key is saved.")).toBeVisible();
    const kept = Object.fromEntries((await settings()).map((s) => [s.key, s.value]));
    expect(JSON.parse(kept.allowed_eval_providers!).sort()).toEqual(["anthropic", "gemini", "grok", "openai"]);
    expect(JSON.parse(kept.allowed_eval_models!)).toEqual({ openai: ["gpt-5.4-nano"] });
    expect([kept.judge_enabled, kept.judge_model]).toEqual(["true", "gpt-5.4"]);
  });

  test("a saved key is not on the page", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    const sent: string[] = [];
    page.on("response", async (r) => { if (r.url().includes("/api/")) sent.push(await r.text().catch(() => "")); });
    await open(page, "/settings");
    const openai = provider(page, "OpenAI");
    await expect(openai.getByText("A key is saved.")).toBeVisible();
    await expect(openai.getByLabel("Key")).toHaveValue("");
    expect(await page.content()).not.toContain(INVENTED);
    expect(sent.join("")).not.toContain(INVENTED);

    // Saving something else keeps it, and it can be tested without typing it again.
    await provider(page, "Groq").getByLabel("Offer its models in New run").uncheck();
    await save(page);
    await expect(page.getByText("Saved.", { exact: true })).toBeVisible();
    await openai.getByRole("button", { name: "Test" }).click();
    await expect(openai.getByText("The OpenAI key looks right.")).toBeVisible();

    await openai.getByRole("button", { name: "Remove" }).click();
    await expect(openai.getByText("A key is saved.")).toBeHidden();
    expect((await settings()).find((s) => s.key === "openai_api_key")!.isSet).toBe(false);
  });
});

test("the theme choice is remembered", async ({ page }) => {
  const theme = () => page.evaluate(() => document.documentElement.dataset.theme);
  await open(page, "/settings");
  await expect(page.getByRole("radio", { name: "Same as this computer" })).toBeChecked();
  await page.getByRole("radio", { name: "Dark" }).check();
  expect(await theme()).toBe("dark");
  await open(page, "/");
  expect(await theme()).toBe("dark");
  await open(page, "/settings");
  await expect(page.getByRole("radio", { name: "Dark" })).toBeChecked();
  await page.getByRole("radio", { name: "Same as this computer" }).check();
  expect(await theme()).toBe("light");
});

test("deleting all results asks first and says what goes", async ({ page }) => {
  let asked = 0;
  await page.route("**/api/settings/wipe-data", (r) => { asked++; return r.fulfill({ json: { message: "" } }); });
  await open(page, "/settings");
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
  await page.getByRole("button", { name: "Delete all results" }).click();
  await page.getByRole("button", { name: "Delete them" }).click();
  await expect(page.getByText("All results are deleted.")).toBeVisible();
  await page.route(`**/api/eval-runs/${runId("clear")}/sheet`, () => {}); // the server takes its time
  await page.getByRole("link", { name: "Runs" }).click();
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
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Arena ranking");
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
