import type { Page } from "@playwright/test";
import { expect, runId, tab, test } from "./helpers";

// Each test settles answers in a run of its own: settle-0, settle-1 and so on. llama3.2:3b and mistral-nemo
// both have 6 right and 2 unclear, on questions 7 and 8, and the bar is 7 of 10.
const show = async (page: Page, n: number) => {
  await page.goto(`/runs/${runId(`settle-${n}`)}`);
  await expect(heading(page)).toHaveText("Almost there. 4 answers need you.");
};
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const card = (page: Page) => page.getByRole("region", { name: /Is this answer right|You settled/ });
const asks = (page: Page, model: string, question: number) => expect(card(page).locator(".settle"))
  .toContainText(new RegExp(`Question ${question} of 10[\\s\\S]*${model.replace(".", "\\.")} said`));
const press = (page: Page, name: "Right" | "Wrong" | "Skip for now") => card(page).getByRole("button", { name, exact: true }).click();
const PICKED = "Pick llama3.2:3b, but only just.";

test("two decisions settle four answers", async ({ page }) => {
  await show(page, 0);
  await expect(page.locator(".map .reach")).toHaveCount(2);
  await expect(card(page)).toContainText("4 left at most");
  await asks(page, "llama3.2:3b", 7);
  await expect(card(page)).toContainText("The expected number is there, but another number comes after it.");
  await expect(card(page).locator("mark")).toHaveText("9800");
  await page.getByRole("button", { name: "Show me the first one" }).click();
  await expect(card(page).getByRole("heading", { name: "Is this answer right?" })).toBeFocused();

  await press(page, "Right");
  await expect(heading(page)).toHaveText("Almost there. 3 answers need you.");
  await asks(page, "llama3.2:3b", 8);
  await expect(card(page).getByRole("heading", { name: "Is this answer right?" })).toBeFocused();
  await press(page, "Right");
  await expect(heading(page)).toHaveText(PICKED);
  await expect(heading(page)).toBeFocused();
  await expect(page.locator(".slab.land")).toHaveCount(1);
  await expect(page.locator(".map .reach")).toHaveCount(0);
  await expect(page.locator(".pt.best")).toContainText("llama3.2:3b");
  await expect(card(page)).toContainText("You settled 2 answers");
  await expect(card(page)).toContainText("2 more are unclear, but they cannot change this pick. You can still open them below.");
  await expect(page.locator(".cell.unk")).toHaveCount(2);
});

test("undo returns to waiting", async ({ page }) => {
  await show(page, 1);
  await press(page, "Right");
  await asks(page, "llama3.2:3b", 8);
  await press(page, "Right");
  await expect(heading(page)).toHaveText(PICKED);
  await card(page).getByRole("button", { name: "Undo llama3.2:3b on question 8" }).click();
  await expect(heading(page)).toHaveText("Almost there. 3 answers need you.");
  await asks(page, "llama3.2:3b", 8);
  await expect(page.getByRole("status")).toContainText("Undone. Almost there.");
  await expect(card(page).getByRole("list", { name: "Your decisions" }).getByRole("listitem")).toHaveText([/Right.*llama3\.2:3b on question 7/]);
  await page.reload(); // what you decided is kept
  await expect(heading(page)).toHaveText("Almost there. 3 answers need you.");
  await expect(card(page).getByRole("listitem")).toHaveCount(1);
});

test("a second decision counts while the first is still being read back", async ({ page }) => {
  await show(page, 9);
  let letGo = () => {}, isHeld = false;
  const saved = new Promise<void>((done) => { letGo = done; });
  // The grid as it was after the first decision arrives only when the second one is saved.
  await page.route("**/sheet", async (route) => {
    const response = await route.fetch();
    if (!isHeld) { isHeld = true; await saved; }
    await route.fulfill({ response });
  });
  await press(page, "Right");
  await asks(page, "llama3.2:3b", 8);
  const second = page.waitForResponse((r) => r.url().endsWith("/decision"));
  await press(page, "Right");
  await second;
  await page.waitForTimeout(300); // time to ask for the grid again, or to wrongly make do with the old one
  letGo();
  await expect(heading(page)).toHaveText(PICKED);
  await expect(card(page)).toContainText("You settled 2 answers");
  await expect(card(page).getByRole("button", { name: "Undo llama3.2:3b on question 8" })).toBeVisible();
  await expect(page.locator(".cell.unk")).toHaveCount(2);
});

test("skipped answers come last", async ({ page }) => {
  await show(page, 2);
  await press(page, "Skip for now");
  await asks(page, "llama3.2:3b", 8);
  await press(page, "Skip for now");
  await asks(page, "mistral-nemo", 7);
  await press(page, "Skip for now");
  await asks(page, "mistral-nemo", 8);
  await press(page, "Skip for now");
  await asks(page, "llama3.2:3b", 7); // the one skipped first
  await expect(heading(page)).toHaveText("Almost there. 4 answers need you."); // skipping decides nothing
  await expect(card(page)).toContainText("4 left at most");
});

test("a smaller size asks only about models that fit", async ({ page }) => {
  await show(page, 3);
  await page.getByRole("radio", { name: "Up to 4 GB" }).check();
  await expect(heading(page)).toHaveText("Almost there. 2 answers need you.");
  await expect(card(page)).toContainText("2 left at most");
  await press(page, "Right");
  await expect(heading(page)).toHaveText(PICKED); // at 7 it clears the bar, and nothing else this small comes near
  await page.getByRole("radio", { name: "Any size" }).check();
  await expect(heading(page)).toHaveText("Almost there. 3 answers need you."); // the bigger one can still win
});

test("only the keyboard", async ({ page }) => {
  await show(page, 4);
  await page.getByRole("button", { name: "Show me the first one" }).focus();
  await page.keyboard.press("Enter");
  const name = () => page.evaluate(() => { const e = document.activeElement as HTMLElement; return e.getAttribute("aria-label") ?? e.innerText.trim(); });
  for (const question of [7, 8]) {
    await asks(page, "llama3.2:3b", question);
    await expect(card(page).getByRole("heading", { name: "Is this answer right?" })).toBeFocused();
    await tab(page);
    expect(await name()).toBe("The answer in full");
    await tab(page);
    expect(await name()).toBe("Right");
    await page.keyboard.press("Enter");
  }
  await expect(heading(page)).toHaveText(PICKED);
  await expect(heading(page)).toBeFocused();
});

test("the next question is announced", async ({ page }) => {
  await show(page, 5);
  await press(page, "Wrong");
  const status = page.getByRole("status");
  await expect(status).toContainText("Marked wrong. Almost there. 3 answers need you.");
  await expect(status).toContainText("Next: llama3.2:3b on question 8. Mark has a garden");
  await press(page, "Skip for now");
  await expect(status).toContainText("Skipped. Next: mistral-nemo on question 7. A library has a collection");
});

test.describe("when a decision cannot be saved", () => {
  test.use({ expectedErrors: /500/ });
  test("a decision that fails to save says so and changes nothing", async ({ page }) => {
    await page.route("**/api/answers/**", (route) => route.fulfill({ status: 500, body: "{}" }));
    await show(page, 6);
    await press(page, "Right");
    await expect(card(page).getByRole("alert")).toContainText("Your decision was not saved. Nothing changed; you can try it again.");
    await expect(heading(page)).toHaveText("Almost there. 4 answers need you.");
    await expect(card(page).getByRole("button", { name: "Right", exact: true })).toBeFocused();
    await expect(page.locator(".cell.unk")).toHaveCount(4);
  });
});

test("answers settled in the panel count too", async ({ page }) => {
  await show(page, 7);
  const panel = page.getByRole("complementary", { name: "One answer" });
  for (const question of [7, 8]) {
    await page.getByRole("button", { name: new RegExp(`^llama3\\.2:3b, question ${question}: unclear`) }).click();
    await expect(panel.getByRole("heading")).toHaveText(`llama3.2:3b on question ${question}`);
    await panel.getByRole("button", { name: "Right", exact: true }).click();
    await expect(card(page).getByRole("listitem")).toHaveCount(question - 6);
  }
  await expect(heading(page)).toHaveText(PICKED);
  await expect(heading(page)).toBeFocused();
});

test("when no answer is right enough, the last decision says so", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await show(page, 8);
  for (const [model, question] of [["llama3.2:3b", 7], ["llama3.2:3b", 8], ["mistral-nemo", 7], ["mistral-nemo", 8]] as const) {
    await asks(page, model, question);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await press(page, "Wrong");
  }
  await expect(heading(page)).toHaveText("None of these is good enough yet.");
  await expect(card(page)).toContainText("You settled 4 answers");
});
