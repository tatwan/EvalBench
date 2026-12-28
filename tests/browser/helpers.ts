import { expect, test as base, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";

const slot = Number(process.env.EVALBENCH_TEST_SLOT ?? 0); // as in playwright.config.ts
export const API = `http://localhost:${8011 + slot}/api`;

/** The runs that seed.py made, by name. */
export function runId(name: string): number {
  return JSON.parse(readFileSync(path.join(process.env.EVALBENCH_TEST_DIR!, "runs.json"), "utf8"))[name];
}

export async function ollama(change: Record<string, unknown>) {
  await fetch(`http://127.0.0.1:${11999 - slot}/control`, { method: "POST", body: JSON.stringify(change) });
}

/** Puts the fake Ollama back as it was, and lets every run that is still going finish. It would take the next test's turns. */
export async function quiet() {
  await ollama({ reset: true });
  const runs = async (): Promise<{ status: string }[]> => (await fetch(`${API}/eval-runs`)).json();
  await expect.poll(async () => (await runs()).filter((r) => !["completed", "failed", "cancelled"].includes(r.status)).length, { timeout: 20_000 }).toBe(0);
}

/** Every test fails on a console error, except one it says it expects. */
export const test = base.extend<{ expectedErrors: RegExp | null }>({
  expectedErrors: [null, { option: true }],
  page: async ({ page, expectedErrors }, use) => {
    const errors: string[] = [];
    page.on("console", (m) => m.type() === "error" && errors.push(`${m.text()} ${m.location().url}`));
    page.on("pageerror", (e) => errors.push(String(e)));
    await use(page);
    expect(errors.filter((e) => !expectedErrors?.test(e))).toEqual([]);
  },
});

export { expect };

export const ADDRESSES = [
  "/", "/new", "/runs", "/runs/1", "/compare", "/models", "/models/2", "/datasets", "/datasets/11", "/settings", "/settings/judge", "/settings/ollama", "/settings/look", "/settings/data", "/arena", "/arena/leaderboard", "/guide",
];

/** The next thing on the page. In Safari, Tab alone passes over links and buttons unless a setting is on; with Option it stops at all. */
export const tab = (page: Page) => page.keyboard.press(page.context().browser()!.browserType().name() === "webkit" ? "Alt+Tab" : "Tab");

export async function open(page: Page, address: string) {
  await page.goto(address);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  await page.waitForLoadState("networkidle");
}
