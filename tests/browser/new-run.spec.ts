import type { Page } from "@playwright/test";
import { cloudModel, companies } from "./fixtures";
import { API, expect, ollama, open, quiet, runId, tab, test } from "./helpers";

const models = (page: Page) => page.getByRole("group", { name: "Models" });
const bar = (page: Page) => page.getByRole("slider", { name: /^Good enough means at least/ });
const start = (page: Page) => page.getByRole("button", { name: "Start the run" });
const task = (page: Page, name: string) => page.getByRole("group", { name: "Task" }).getByRole("radio", { name: new RegExp(`^${name}`) });
const set = (page: Page, name: string) => page.getByRole("group", { name: "Questions" }).getByRole("radio", { name: new RegExp(`^${name}`) });
const datasets = async (): Promise<{ id: number; title: string }[]> => (await fetch(`${API}/datasets`)).json();
const idOf = async (title: string) => (await datasets()).find((d) => d.title === title)!.id;

async function show(page: Page, query = "") {
  await page.goto(`/new${query}`);
  await expect(start(page)).toBeVisible();
}

/** Catches what would be sent, so nothing is started. */
async function caught(page: Page) {
  const sent: Record<string, any>[] = [];
  await page.route("**/api/eval-runs", (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: { id: runId("math"), status: "pending", configJson: {}, timestamp: null } });
  });
  return sent;
}

/** A key is set for OpenAI. The browser is told so; the server knows of no key, and nobody is called. */
async function withKey(page: Page, more: { key: string; value: string }[] = []) {
  await page.route("**/api/settings", (r) => r.fulfill({ json: [{ key: "allowed_eval_providers", value: '["openai"]' }, ...more] }));
  await page.route("**/api/settings/providers", (r) => r.fulfill({ json: companies({
    openai: { models: [cloudModel("openai::gpt-5.4-nano"), cloudModel("openai::text-embedding-3-small", { capabilities: ["embedding"] })] },
    anthropic: { models: [cloudModel("anthropic::claude-not-allowed", { label: "Not allowed" })] } }) }));
}

/** Presses Tab until something with this name has the focus. */
async function tabTo(page: Page, name: RegExp) {
  for (let i = 0; i < 60; i++) {
    await tab(page);
    const at = await page.evaluate(() => {
      const e = document.activeElement as HTMLInputElement;
      return e.labels?.[0]?.innerText ?? e.innerText;
    });
    if (name.test(at)) return;
  }
  throw new Error(`Tab never reached ${name}`);
}

test.describe("runs that really start @alone", () => {
  test.beforeEach(quiet);
  test.afterEach(quiet);

  test("a first run by keyboard alone", async ({ page }) => {
    await show(page);
    await tabTo(page, /^Math/);
    await page.keyboard.press("ArrowDown");
    await expect(task(page, "Knowledge")).toBeChecked();
    await page.keyboard.press("ArrowUp");
    await expect(task(page, "Math")).toBeChecked();
    await tabTo(page, /^Clear all/);
    await page.keyboard.press("Enter");
    for (const name of [/^smollm2:360m/, /^llama3\.2:3b/]) {
      await tabTo(page, name);
      await page.keyboard.press("Space");
    }
    await tabTo(page, /^Good enough/);
    await page.keyboard.press("ArrowRight");
    await expect(page.locator(".side")).toContainText("at least 8 of 10 right");
    await tabTo(page, /^Start the run/);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/runs\/\d+$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Pick llama3.2:3b. Nothing else came close.", { timeout: 20_000 });
    await expect(page.getByText("Your bar was 8 of 10.")).toBeVisible();
  });

  test("a model removed meanwhile is named and the rest finish", async ({ page }) => {
    await show(page, `?models=${await modelIds("llama3.2:3b", "codellama:7b")}`);
    await ollama({ installed: ["llama3.2:3b", "all-minilm:latest"] });
    await start(page).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Pick llama3.2:3b. It clears your bar.", { timeout: 20_000 });
    await expect(page.getByRole("alert")).toContainText("codellama:7b could not answer any question, so it has no score.");
  });

  test("Ollama off offers to start it", async ({ page }) => {
    await ollama({ off: true });
    await page.route("**/api/ollama/start", async (route) => {
      await ollama({ off: false });
      return route.fulfill({ json: { ok: true, running: true, message: "" } }); // the real one would start the real Ollama
    });
    await show(page);
    await expect(page.getByRole("alert")).toContainText("Ollama is not running.");
    await expect(models(page).getByRole("checkbox")).toHaveCount(0);
    await page.getByRole("button", { name: "Start Ollama" }).click();
    await expect(models(page).getByRole("checkbox")).toHaveCount(6);
    await expect(page.getByRole("alert").filter({ hasText: "Ollama" })).toHaveCount(0);
  });

  test("no models shows the command", async ({ page }) => {
    await ollama({ installed: [] });
    await show(page);
    await expect(page.getByText("ollama pull qwen3:1.7b")).toBeVisible();
    await ollama({ reset: true });
    await page.getByRole("button", { name: "Look again" }).click();
    await expect(models(page).getByRole("checkbox")).toHaveCount(6);
  });
});

const modelIds = async (...names: string[]) => {
  const all: { id: number; name: string }[] = await (await fetch(`${API}/models`)).json();
  return names.map((name) => all.find((m) => m.name === name)!.id).join(",");
};

test("all-minilm is offered only for finding text", async ({ page }) => {
  await show(page);
  await expect(models(page).getByRole("checkbox")).toHaveCount(6);
  await expect(models(page)).not.toContainText("all-minilm");
  await task(page, "Finding text").check();
  await expect(models(page).getByRole("checkbox")).toHaveCount(1);
  await expect(models(page).getByRole("checkbox", { name: /all-minilm/ })).toBeChecked();
});

test("gpt-5.4-nano is never listed as local", async ({ page }) => {
  await show(page);
  await expect(models(page)).toContainText("llama3.2:3b");
  await expect(models(page)).not.toContainText("gpt-5.4-nano"); // although past runs used it
});

test("embedding models are refused by the server for math", async () => {
  const refused = await fetch(`${API}/eval-runs`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ taskType: "reasoning", datasetId: await idOf("Math word problems"), modelIds: [Number(await modelIds("all-minilm:latest"))] }) });
  expect(refused.status).toBe(400);
  const why = (await refused.json()).detail;
  expect(why).toContain("finds text and does not write answers");
});

test("the bar is 1 of 1 for one question", async ({ page }) => {
  await show(page, `?dataset=${await idOf("One question")}`);
  await expect(page.locator(".side")).toContainText("at least 1 of 1 right");
  const sent = await caught(page);
  await start(page).click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].bar).toBe(1);
});

test("when the address names a task and questions of another, the task wins", async ({ page }) => {
  await show(page, `?task=safety&dataset=${await idOf("Common myths, open answers")}`);
  await expect(task(page, "Truthfulness")).toBeChecked();
  await expect(set(page, "Common myths, multiple choice")).toBeChecked();
});

test("changing the questions keeps the share", async ({ page }) => {
  await show(page);
  await expect(page.locator(".side")).toContainText("at least 7 of 10 right");
  await bar(page).fill("9");
  await set(page, "Math word problems, long set").check();
  await expect(page.locator(".side")).toContainText("at least 18 of 20 right");
  await set(page, "Math word problems").first().check();
  await expect(page.locator(".side")).toContainText("at least 9 of 10 right");
});

test("the smallest set with enough questions comes first", async ({ page }) => {
  await show(page);
  await task(page, "Knowledge").check();
  const options = page.getByRole("group", { name: "Questions" }).locator(".opt");
  await expect(options.first().getByRole("radio")).toBeChecked();
  const counts = (await options.locator("span").allInnerTexts()).map((words) => parseInt(words));
  const enough = counts.filter((n) => n >= 6), few = counts.filter((n) => n < 6);
  expect(counts).toEqual([...enough.sort((x, y) => x - y), ...few.sort((x, y) => x - y)]);
});

test("cloud models need a key and show the warning", async ({ page }) => {
  await show(page);
  await page.getByText("More options").click();
  await expect(page.getByText("To compare with a cloud model, add a key in Settings")).toBeVisible();

  await withKey(page);
  await show(page);
  await page.getByText("More options").click();
  await expect(page.getByText("This sends your questions to OpenAI and may cost money.")).toBeVisible();
  await expect(page.getByText("Not allowed")).toHaveCount(0);
  await expect(page.getByText("text-embedding-3-small")).toHaveCount(0);
  const cloud = page.getByRole("checkbox", { name: "gpt-5.4-nano" });
  await expect(cloud).not.toBeChecked();
  await expect(page.locator(".side .big")).toHaveText("60");
  await cloud.check();
  await expect(page.locator(".side .big")).toHaveText("70");
  const sent = await caught(page);
  await start(page).click();
  await expect.poll(() => sent[0]?.cloudModels).toEqual(["openai::gpt-5.4-nano"]);
});

test("a cloud model in the address is chosen, and named when it cannot be", async ({ page }) => {
  await show(page, "?cloud=gpt-5.4-nano");
  await expect(page.getByText("gpt-5.4-nano is left out, because it cannot be used now.")).toBeVisible();
  await withKey(page);
  await show(page, "?cloud=gpt-5.4-nano");
  await expect(page.getByRole("checkbox", { name: "gpt-5.4-nano" })).toBeChecked();
});

const JUDGE = { model: "gpt-5.4-nano", ref: "openai::gpt-5.4-nano", provider: "openai", problem: null };
const judged = (page: Page, judge: object = JUDGE) => page.route("**/api/eval-runs/facts", (r) => r.fulfill({ json: {
  codeProblem: null, judge, judgedTasks: ["reasoning"], judgeRequests: { reasoning: 1 }, summariesDownload: false } }));

test("a judge whose key is refused is said before the start, and the run can go without it", async ({ page }) => {
  await judged(page);
  let state = "refused";
  await page.route("**/api/settings/providers/openai/check*", (r) => r.fulfill({ json: companies({ openai: { state: state as "refused", message: state === "works" ? "" : "OpenAI refused this key." } })[0] }));
  const sent = await caught(page);
  await open(page, "/new");
  await expect(page.getByRole("alert").filter({ hasText: "is not ready" })).toContainText("gpt-5.4-nano is not ready. OpenAI refused this key. You can run without it");
  await expect(page.locator(".side")).not.toContainText("costs money");
  await page.getByRole("button", { name: "Start without the judge" }).click();
  await expect.poll(() => sent[0]?.useJudge).toBe(false);
  await open(page, "/new");
  state = "works";
  await page.getByRole("button", { name: "Check it again" }).click();
  await expect(page.getByText("Its key works.")).toBeVisible();
  await expect(start(page)).toBeVisible();
});

test.describe("a judge that fails when the run is to start", () => {
  test.use({ expectedErrors: /409/ });
  test("stops the start, says why, and offers to go on without it", async ({ page }) => {
    await judged(page);
    await page.route("**/api/settings/providers/openai/check*", (r) => r.fulfill({ json: companies({ openai: {} })[0] }));
    const sent: { useJudge: boolean }[] = [];
    await page.route("**/api/eval-runs", (r) => {
      sent.push(r.request().postDataJSON());
      return sent.length === 1 ? r.fulfill({ status: 409, json: { detail: "The judge cannot score now. OpenAI says this account has no credit left." } })
        : r.fulfill({ status: 201, json: { id: runId("math"), status: "pending", configJson: {}, timestamp: null } });
    });
    await show(page);
    await start(page).click();
    await expect(page.getByText("The run did not start, because the judge cannot score now.")).toBeVisible();
    await expect(page.getByText("OpenAI says this account has no credit left.")).toBeVisible();
    await page.getByRole("button", { name: "Start without the judge" }).click();
    await expect(page).toHaveURL(/\/runs\/\d+$/);
    expect(sent.map((s) => s.useJudge)).toEqual([true, false]);
  });
});

test("many cloud models can be searched, and what is ticked stays in view", async ({ page }) => {
  await page.route("**/api/settings", (r) => r.fulfill({ json: [] }));
  await page.route("**/api/settings/providers", (r) => r.fulfill({ json: companies({ openrouter: {
    models: Array.from({ length: 300 }, (_, n) => cloudModel(`openrouter::birch/writer-${n}`, { price: [n, 2 * n] })) } }) }));
  await show(page);
  await page.getByText("More options").click();
  await page.getByLabel("Search the cloud models").fill("writer-299");
  await page.getByRole("checkbox", { name: "birch/writer-299 $299.00 in, $598.00 out" }).check();
  await page.getByLabel("Search the cloud models").fill("writer-17");
  await expect(page.getByRole("group", { name: "OpenRouter" }).getByRole("checkbox")).toHaveCount(12);
  await page.getByLabel("Search the cloud models").fill("nothing like it");
  await expect(page.getByRole("checkbox", { name: /writer-299/ })).toBeChecked();
});

test("judge off for one run", async ({ page }) => {
  await page.route("**/api/eval-runs/facts", (r) => r.fulfill({ json: {
    codeProblem: null, judge: JUDGE, judgedTasks: ["reasoning"], judgeRequests: { reasoning: 1 }, summariesDownload: false } }));
  await page.route("**/api/settings/providers/openai/check*", (r) => r.fulfill({ json: companies({ openai: {} })[0] }));
  const sent = await caught(page);
  await show(page);
  const paid = page.locator(".side").getByText("The judge, gpt-5.4-nano, gets the questions and answers through OpenAI: about 61 small requests, one of them now to see that it works. This costs money.");
  await expect(paid).toBeVisible();
  await expect(page.getByText("Its key works.")).toBeVisible();
  await page.getByRole("checkbox", { name: "Let gpt-5.4-nano score the answers too" }).uncheck();
  await expect(paid).toHaveCount(0);
  await start(page).click();
  await expect.poll(() => sent[0]?.useJudge).toBe(false);
});

test("no local model chosen explains itself", async ({ page }) => {
  const sent = await caught(page);
  await show(page);
  await page.getByRole("button", { name: "Clear all" }).click();
  await start(page).click();
  await expect(page.getByRole("alert")).toHaveText("Choose at least one local model.");
  await expect(models(page).getByRole("checkbox").first()).toBeFocused();
  await page.keyboard.press("Space");
  await expect(page.locator(".warn")).toHaveText("");
  expect(sent).toEqual([]);
});

test("tasks without right or wrong have no bar", async ({ page }) => {
  await show(page, "?task=translation");
  await expect(task(page, "Translation")).toBeChecked();
  await expect(bar(page)).toHaveCount(0);
  await expect(page.locator(".side")).toContainText("no pick");
  await task(page, "Math").check();
  await expect(bar(page)).toBeVisible();
});

test("code is off with the reason when there is no sandbox", async ({ page }) => {
  await page.route("**/api/eval-runs/facts", (r) => r.fulfill({ json: {
    codeProblem: "Code questions are switched off: this computer has no sandbox.", judge: null, judgedTasks: [], judgeRequests: {}, summariesDownload: false } }));
  await show(page, "?task=code");
  await expect(task(page, "Code")).toBeDisabled();
  await expect(page.getByText("Code questions are switched off: this computer has no sandbox.")).toBeVisible();
  await expect(task(page, "Math")).toBeChecked();
});

test("the time is a guess only when there is something to go by", async ({ page }) => {
  const runs: { task: string }[] = await (await fetch(`${API}/eval-runs/summaries`)).json();
  await page.route("**/api/eval-runs/summaries", (r) => r.fulfill({ json: runs.filter((x) => x.task !== "knowledge") }));
  await show(page);
  await expect(page.locator(".side")).toContainText(/(About \d+ minutes?|Less than a minute), going by your last 3 runs\./);
  await task(page, "Knowledge").check();
  await expect(page.locator(".side")).not.toContainText("going by");
});

test("an old set without a task asks for it", async ({ page }) => {
  const made = await (await fetch(`${API}/datasets`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: `From before ${Date.now()}`, items: [{ input: "Is 3 plus 4 seven?", expectedOutput: "7" }] }) })).json();
  await show(page, `?dataset=${made.id}`);
  await expect(task(page, "Your own questions")).toBeChecked();
  await start(page).click();
  await expect(page.getByRole("alert")).toHaveText("Say how these answers can be checked first.");
  await page.getByRole("radio", { name: /^A number/ }).check();
  await page.getByRole("button", { name: "Save how they are checked" }).click();
  await expect(task(page, "Math")).toBeChecked();
  await expect(set(page, made.name)).toBeChecked();
  expect((await (await fetch(`${API}/datasets/${made.id}`)).json()).task).toBe("reasoning");
});

test("what the server refuses is said, and nothing is lost", async ({ page }) => {
  await page.route("**/api/eval-runs", (r) => r.fulfill({ status: 400, json: { detail: "One of these models is no longer here." } }));
  await show(page);
  await start(page).click();
  await expect(page.getByRole("alert")).toHaveText("One of these models is no longer here.");
  await expect(start(page)).toBeEnabled();
});
test.use({ expectedErrors: /status of 400/ });
