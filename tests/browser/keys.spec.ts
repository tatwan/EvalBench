/** Keys, the models of each company, and the judge. The browser is told what companies say; no company is ever called. */
import type { Page } from "@playwright/test";
import type { Company } from "@/lib/api";
import { cloudModel, companies } from "./fixtures";
import { API, expect, open, runId, test } from "./helpers";

const INVENTED = "sk-invented-key-for-tests";
type Saved = { key: string; value: string | null; isSet: boolean };
const settings = async (): Promise<Saved[]> => (await fetch(`${API}/settings`)).json();
const kept = async (key: string) => (await settings()).find((s) => s.key === key)?.value;
const put = (key: string, value: string) => fetch(`${API}/settings/${key}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value }) });
const company = (page: Page, name: string) => page.locator("details.co").filter({ has: page.locator("summary b", { hasText: new RegExp(`^${name}$`) }) });

const MODELS = [cloudModel("openai::writer-9", { label: "Writer 9", created: 1.79e9 }), cloudModel("openai::writer-8", { created: 1.76e9 }), cloudModel("openai::finder-1", { capabilities: ["embedding"] })];

/** What the companies say. Without this, the server would ask them. */
async function told(page: Page, say: (id: string) => Partial<Company>) {
  const known = async () => companies(Object.fromEntries((await settings()).filter((s) => s.isSet && s.key.endsWith("_api_key")).map((s) => [s.key.replace("_api_key", ""), say(s.key.replace("_api_key", ""))])));
  await page.route("**/api/settings/providers", async (r) => r.fulfill({ json: await known() }));
  await page.route("**/api/settings/providers/*/check*", async (r) => r.fulfill({ json: (await known()).find((c) => r.request().url().includes(`/${c.id}/`)) }));
}

test.describe("saving @alone", () => {
  test.afterEach(async () => { for (const { key } of await settings()) await put(key, ""); });

  test("a key is saved, checked, explained and removed, and never shown", async ({ page }) => {
    let state: Partial<Company> = { state: "refused", message: "OpenAI refused this key. It may be mistyped.", said: "Incorrect API key provided.", readAt: null };
    await told(page, () => state);
    const sent: string[] = [];
    page.on("response", async (r) => { if (r.url().includes("/api/")) sent.push(await r.text().catch(() => "")); });
    await open(page, "/settings");
    const openai = company(page, "OpenAI");
    await openai.locator("summary").click();
    await openai.getByLabel("OpenAI key").fill(INVENTED);
    await openai.getByRole("button", { name: "Save and check" }).click();
    await expect(openai.locator("summary")).toContainText("Refused");
    await expect(openai).toContainText("OpenAI refused this key. It may be mistyped. OpenAI said: “Incorrect API key provided.”");
    await expect(openai.getByLabel("OpenAI key")).toHaveValue("");
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: /^Settings ?, a key needs you$/ })).toBeVisible();

    state = { models: MODELS };
    await openai.getByRole("button", { name: "Check the key" }).click();
    await expect(openai.locator("summary")).toContainText("Works3 models");
    await expect(openai).toContainText("The key works. OpenAI listed 3 models. This check is free, so it cannot see whether you have credit.");
    await expect(page.getByRole("link", { name: /a key needs you/ })).toHaveCount(0);
    expect(await page.content()).not.toContain(INVENTED);
    expect(sent.join("")).not.toContain(INVENTED);

    await openai.getByRole("button", { name: "Remove the OpenAI key" }).click();
    await expect(openai.locator("summary")).toContainText("No key");
    await expect(openai.getByLabel("OpenAI key")).toBeFocused();
    expect((await settings()).find((s) => s.key === "openai_api_key")!.isSet).toBe(false);
  });

  test("models are searched and chosen, and a choice is saved at once", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    await told(page, () => ({ models: MODELS }));
    await open(page, "/settings/keys");
    const openai = company(page, "OpenAI"), list = openai.getByRole("group", { name: "Models of OpenAI" });
    await openai.locator("summary").click();
    await expect(openai).toContainText(/Read from OpenAI on 20 November at \d\d:\d\d, newest first/);
    await expect(openai).toContainText("All are offered in New run.");
    await openai.getByLabel("Search the models of OpenAI").fill("writer 9");
    await expect(list.getByRole("checkbox")).toHaveCount(1);
    await list.getByRole("checkbox", { name: /Writer 9/ }).check();
    await expect(openai).toContainText("1 of 3 are offered in New run.");
    await openai.getByLabel("Search the models of OpenAI").fill("no such thing");
    await expect(openai).toContainText("No model has that in its name.");
    await expect.poll(async () => JSON.parse((await kept("allowed_eval_models")) || "{}")).toEqual({ openai: ["openai::writer-9"] });
    await openai.getByLabel("Offer its models in New run").uncheck();
    await expect.poll(async () => JSON.parse((await kept("allowed_eval_providers")) || "[]")).toEqual(["anthropic", "gemini", "grok", "groq", "openrouter"]);
    await company(page, "OpenRouter").locator("summary").click();
    await page.getByLabel("Only use companies that do not keep my questions").uncheck();
    await expect.poll(() => kept("openrouter_private")).toBe("false");
  });

  test("without a connection the last list stays, with its date", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    await told(page, () => ({ state: "offline", message: "EvalBench could not reach OpenAI. Check your internet connection.", models: MODELS }));
    await open(page, "/settings");
    const openai = company(page, "OpenAI");
    await openai.locator("summary").click();
    await expect(openai).toContainText("EvalBench could not reach OpenAI.");
    await expect(openai.getByRole("checkbox", { name: /Writer 9/ })).toBeVisible();
    await expect(openai).toContainText("on 20 November");
  });

  test("the judge is chosen, and its test shows a real score or why there is none", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    await told(page, () => ({ models: MODELS }));
    let answer: object = { target: "judge", ok: true, message: "The judge works.", details: null, sample: "The cat sat.", score: 5, reason: "Natural and correct." };
    const asked: object[] = [];
    await page.route("**/api/settings/test-connection", (r) => { asked.push(r.request().postDataJSON()); return r.fulfill({ json: answer }); });
    await open(page, "/settings/judge");
    await page.getByLabel("Let a judge score answers").check();
    await expect(page.getByLabel("Judge model").getByRole("option")).toHaveText(["None chosen", "Writer 9", "writer-8"]);
    await page.getByLabel("Judge model").selectOption("openai::writer-9");
    await expect(page.getByText("It is a real request to OpenAI, so it costs a little")).toBeVisible();
    await expect.poll(() => kept("judge_model")).toBe("openai::writer-9");
    expect(asked).toEqual([]); // nothing is paid before the button
    await page.getByRole("button", { name: "Test the judge" }).click();
    await expect(page.getByText("It gave 5 of 5 and said: “Natural and correct.”")).toBeVisible();
    expect(asked).toEqual([{ target: "judge", judgeModel: "openai::writer-9" }]);
    answer = { target: "judge", ok: false, message: "OpenAI says this account has no credit left.", details: "Your balance is 0.", sample: null, score: null, reason: null };
    await page.getByRole("button", { name: "Test the judge" }).click();
    await expect(page.getByText("The judge could not score. OpenAI says this account has no credit left. It said: “Your balance is 0.”")).toBeVisible();
    await open(page, "/settings/judge");
    await expect(page.getByLabel("Judge model")).toHaveValue("openai::writer-9");
    await expect(page.getByLabel("Let a judge score answers")).toBeChecked();
  });

  test("Refresh never saves what is half typed", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    await told(page, () => ({ models: MODELS }));
    await open(page, "/settings");
    const saves: string[] = [];
    page.on("request", (r) => { if (r.method() === "PUT") saves.push(r.url()); });
    const openai = company(page, "OpenAI");
    await openai.locator("summary").click();
    await openai.getByLabel("OpenAI key").fill("sk-half");
    await openai.getByRole("button", { name: "Refresh the models of OpenAI" }).click();
    await expect(openai.getByRole("button", { name: "Refresh the models of OpenAI" })).toBeVisible();
    await expect(openai.getByLabel("OpenAI key")).toHaveValue("sk-half");
    expect(saves).toEqual([]);
  });

  test("a key that was repaired is ready in New run at once", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    let state: Partial<Company> = { state: "refused", message: "OpenAI refused this key." };
    await told(page, () => state);
    await page.route("**/api/eval-runs/facts", (r) => r.fulfill({ json: { codeProblem: null, judge: { model: "writer-9", ref: "openai::writer-9", provider: "openai", problem: null },
      judgedTasks: ["reasoning"], judgeRequests: { reasoning: 1 }, summariesDownload: false } }));
    await open(page, "/new");
    await expect(page.getByText("OpenAI refused this key.")).toBeVisible();
    await page.getByRole("link", { name: "Fix the key" }).click();
    state = { models: MODELS };
    await company(page, "OpenAI").getByRole("button", { name: "Check the key" }).click();
    await expect(company(page, "OpenAI")).toContainText("The key works.");
    await page.getByRole("link", { name: "New run" }).click();
    await expect(page.getByText("Its key works.")).toBeVisible();
    state = { state: "busy", message: "OpenAI has a problem of its own just now." };
    await open(page, "/new");
    await expect(page.getByText("Its key could not be checked now.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Start the run" })).toBeVisible(); // the real try comes at the start
  });

  test("a test is about the judge that was asked", async ({ page }) => {
    await put("openai_api_key", INVENTED);
    await told(page, () => ({ models: MODELS }));
    await put("judge_model", "openai::writer-9");
    let let_go = () => {};
    const held = new Promise<void>((done) => { let_go = done; });
    let asked = 0;
    await page.route("**/api/settings/test-connection", async (r) => { asked++; await held; await r.fulfill({ json: { target: "judge", ok: true, message: "The judge works.", details: null, sample: "x", score: 5, reason: "Good." } }); });
    await open(page, "/settings/judge");
    await page.getByRole("button", { name: "Test the judge" }).click();
    await page.getByLabel("Judge model").selectOption("openai::writer-8");
    await page.getByRole("button", { name: "Testing" }).click({ force: true }); // nothing is paid twice
    let_go();
    await expect(page.getByRole("button", { name: "Test the judge" })).toBeVisible();
    await expect(page.getByText("The judge works.")).toHaveCount(0);
    expect(asked).toBe(1);
  });

  test("the address of Ollama is saved and checked together", async ({ page }) => {
    const said = (await (await fetch(`${API}/settings/test-connection`, { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"target":"ollama"}' })).json()).message;
    const host = /at (http\S+)\. It/.exec(said)![1];
    await open(page, "/settings/ollama");
    await page.getByLabel("Address of Ollama").fill(`${host}/`);
    await page.getByRole("button", { name: "Save and check" }).click();
    await expect(page.getByText(/^Saved\. Ollama answers at .* It has \d+ models\./)).toBeVisible();
    expect(await kept("ollama_host")).toBe(`${host}/`);
  });
});

// ── The judge on the page of a run ────────────────────────

test("a judge's scores and reasons are beside the answers", async ({ page }) => {
  await open(page, `/runs/${runId("judged")}`);
  const table = page.getByRole("region", { name: "Scores by the judge" });
  await expect(table.getByRole("row", { name: /Keeps to the source/ })).toContainText("5.02.0");
  await expect(page.getByText("by invented-writer")).toBeVisible();
  await expect(page.getByRole("region", { name: "Table of scores" })).not.toContainText("Judge");
  const said = page.getByRole("group", { name: "The judge" }).first();
  await expect(said).toContainText("Keeps to the source 5 of 5");
  await expect(said).toContainText("Keeps to the source: An invented reason about faithfulness.");
  await expect(said.getByText("An invented reason about coherence.")).toBeHidden();
  await said.getByText("Its other 2 reasons").click();
  await expect(said.getByText("An invented reason about coherence.")).toBeVisible();
});

test("a judge that failed says why, and can judge the saved answers", async ({ page }) => {
  const id = runId("unjudged"), sheet = await (await fetch(`${API}/eval-runs/${id}/sheet`)).json();
  let judge = { ...sheet.judge, whyNot: "OpenAI refused this key.", now: null };
  await page.route(`**/api/eval-runs/${id}/sheet`, (r) => r.fulfill({ json: { ...sheet, judge } }));
  await open(page, `/runs/${id}`);
  const alert = page.getByRole("alert").filter({ hasText: "judge" });
  await expect(alert).toContainText("There are no judge scores. OpenAI refused this key.");
  await expect(alert.getByRole("link", { name: "Fix it in Settings" })).toHaveAttribute("href", "/settings/keys");

  judge = { ...judge, whyNot: null, now: "invented-writer", provider: "openai" };
  await open(page, `/runs/${id}`);
  await expect(alert).toContainText("10 answers are saved. invented-writer can score them now, and your models are not asked again. That takes about 30 small requests to OpenAI, and costs money.");
  const asked: string[] = [];
  await page.route(`**/api/eval-runs/${id}/judge`, (r) => {
    asked.push(r.request().method());
    judge = { ...judge, state: "going", done: 12, asking: 30 };
    return r.fulfill({ status: 202, json: {} });
  });
  await alert.getByRole("button", { name: "Judge the saved answers" }).click();
  await expect(page.getByText("12 of 30 scores are in.")).toBeVisible();
  expect(asked).toEqual(["POST"]);
  await page.route(`**/api/eval-runs/${id}/judge`, (r) => r.fulfill({ json: {} }));
  await page.getByRole("button", { name: "Stop the judge" }).click();
  await expect(page.getByText("It stops after the score it is working on.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Stopping" })).toBeVisible();
  // Its reasons appear beside the answers that are open already.
  await page.route(`**/api/eval-runs/${id}/items/*`, async (r) => {
    const item = await (await r.fetch()).json();
    await r.fulfill({ json: { ...item, answers: item.answers.map((a: object) => ({ ...a, judged: [{ key: "llm_coherence", label: "Judge: hangs together", score: 4, reason: "A new reason." }] })) } });
  });
  const done = await (await fetch(`${API}/eval-runs/${runId("judged")}/sheet`)).json();
  judge = done.judge;
  await expect(page.getByRole("heading", { name: "What the judge thought" })).toBeFocused();
  await expect(page.getByText("A new reason.").first()).toBeVisible();
});
