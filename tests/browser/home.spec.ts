import type { Page } from "@playwright/test";
import { API, expect, ollama, quiet, runId, test } from "./helpers";

type Run = { id: number; task: string; status: string; timestamp: string };
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const others = (page: Page) => page.getByRole("region", { name: /^(Other|Your) tasks$/ }).getByRole("listitem");
const slab = (page: Page) => page.locator(".slab");

/** Home as it is with only these runs, the newest first. What each run says comes from the server. */
async function homeWith(page: Page, names: string[], change: Record<string, object> = {}) {
  const all: Run[] = await (await fetch(`${API}/eval-runs/summaries`)).json();
  const runs = names.map((name) => ({ ...all.find((r) => r.id === runId(name))!, ...change[name] }));
  await page.route("**/api/eval-runs/summaries", (route) => route.fulfill({ json: runs }));
  await page.goto("/");
}

test("newest finished run decides the pick", async ({ page }) => {
  await homeWith(page, ["clear", "math"]);
  await expect(heading(page)).toHaveText("For math, pick llama3.2:3b. Nothing else came close.");
  await expect(slab(page).getByRole("link", { name: "See every answer" })).toHaveAttribute("href", `/runs/${runId("clear")}`);

  // The newest finished run speaks for the task, also when it has no pick and an older one had.
  await homeWith(page, ["below", "math"]);
  await expect(heading(page)).toHaveText("Find out which model to use.");
  await expect(others(page).first()).toContainText("No pick");

  // A run that was stopped or failed takes nothing away.
  await homeWith(page, ["nobody", "math"], { nobody: { status: "failed" } });
  await expect(heading(page)).toHaveText("For math, pick llama3.2:3b. It matches a model over three times its size.");
});

test("an old run never gives a pick", async ({ page }) => {
  await homeWith(page, ["old", "documents"]);
  await expect(heading(page)).toHaveText("Find out which model to use.");
  await expect(others(page)).toHaveText([/^MathNo pick yet\. Earlier runs had no bar\./, /^Answers from documentsNo pick yet\. Earlier scores were unreliable\./]);
  await expect(page.locator(".pickchip")).toHaveCount(0);
  await expect(others(page).last().getByRole("link", { name: "Run answers from documents again" })).toHaveAttribute("href", /^\/new\?task=rag&dataset=\d+$/);
});

test("a waiting run says what it needs", async ({ page }) => {
  await homeWith(page, ["waiting"]);
  await expect(heading(page)).toHaveText(/^For math, almost there\. \d answers need you\.$/);
  await expect(slab(page).getByRole("link", { name: "Settle them" })).toHaveAttribute("href", `/runs/${runId("waiting")}`);

  await homeWith(page, ["waiting", "translation", "chat"], { translation: { task: "knowledge", verdict: await verdictOf("math"), models: await modelsOf("math") } });
  await expect(heading(page)).toContainText("For knowledge, pick"); // a pick comes before a run that waits
  await expect(others(page)).toHaveText([/^Math\d answers need you/, /^ChatScores only/]);
});
const summary = async (name: string) => (await (await fetch(`${API}/eval-runs/summaries`)).json()).find((r: Run) => r.id === runId(name));
const verdictOf = async (name: string) => (await summary(name)).verdict;
const modelsOf = async (name: string) => (await summary(name)).models;

test("a run in progress is linked", async ({ page }) => {
  await homeWith(page, ["clear", "math"], { clear: { status: "running" } });
  const line = page.getByRole("link", { name: "See how it is going" });
  await expect(page.getByText("A math run is going.")).toBeVisible();
  await expect(line).toHaveAttribute("href", `/runs/${runId("clear")}`);
  await expect(heading(page)).toHaveText("For math, pick llama3.2:3b. It matches a model over three times its size."); // still the finished one
});

test("tasks not tried yet are plain links", async ({ page }) => {
  await homeWith(page, ["clear"]);
  const more = page.getByRole("navigation", { name: "Tasks not tried yet" });
  await expect(more.getByRole("link")).toHaveCount(10);
  await more.getByRole("link", { name: "Finding text" }).click();
  await expect(page.getByRole("radio", { name: /^Finding text/ })).toBeChecked();
});

test("runs that cannot be read say so", async ({ page }) => {
  await page.route("**/api/eval-runs/summaries", (route) => route.fulfill({ status: 500, body: "" }));
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText("could not read your runs");
  await page.unroute("**/api/eval-runs/summaries");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.locator(".slab h1")).toContainText("For ");
});
test.use({ expectedErrors: /status of 500/ });

test.describe("first visit @alone", () => {
  test.beforeEach(quiet);
  test.afterEach(quiet);

  test("first visit leads to a run", async ({ page }) => {
    await homeWith(page, []);
    await expect(heading(page)).toHaveText("Find out which model to use.");
    const ready = page.getByRole("region", { name: "Ready to go" });
    await expect(ready).toContainText("Running. 7 models found on this computer.");
    await expect(ready).toContainText("10 math word problems are included");
    await page.getByRole("link", { name: "Start your first run" }).click();
    await page.getByRole("button", { name: "Start the run" }).click();
    await expect(page).toHaveURL(/\/runs\/\d+$/);
    await expect(heading(page)).toContainText("Pick ", { timeout: 25_000 });
  });

  test("first visit without Ollama, and without models", async ({ page }) => {
    await ollama({ off: true });
    await homeWith(page, []);
    await expect(page.getByRole("alert")).toContainText("Ollama is not running.");
    await expect(page.getByRole("button", { name: "Start Ollama" })).toBeVisible();
    await ollama({ off: false, installed: [] });
    await page.reload();
    await expect(page.getByText("ollama pull qwen3:1.7b")).toBeVisible();
  });

  test("the very first start, before there is any model, tells off from empty", async ({ page }) => {
    await page.route("**/api/models", (r) => r.fulfill({ json: [] }));
    await ollama({ off: true });
    for (const address of ["/", "/new", "/models", "/arena"]) {
      if (address === "/") await homeWith(page, []); else await page.goto(address);
      if (address === "/arena") await page.route("**/api/arena/models", (r) => r.fulfill({ json: [] }));
      await expect(page.getByRole("alert").filter({ hasText: "Ollama is not running." }), address).toBeVisible();
      await expect(page.getByText("it has no models"), address).toHaveCount(0);
    }
    await ollama({ off: false });
    await homeWith(page, []);
    await expect(page.getByText("Ollama is running, but it has no models.")).toBeVisible();
  });
});
