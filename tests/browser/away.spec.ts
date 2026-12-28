/** When the server of EvalBench does not answer, every page says so and goes on by itself when it is back. */
import { ADDRESSES, expect, open, test } from "./helpers";

test.use({ expectedErrors: /./ });
const AWAY = "EvalBench’s server does not answer";

for (const how of ["hangs", "is gone"] as const) {
  test(`a server that ${how} is said on every page, and the page goes on when it is back`, async ({ page }) => {
    test.setTimeout(90_000);
    let isAway = true;
    await page.route("**/api/**", (r) => (!isAway ? r.continue() : how === "hangs" ? undefined : r.abort()));
    await page.goto("/");
    const notice = page.getByRole("alert").filter({ hasText: AWAY });
    await expect(notice).toBeVisible({ timeout: 12_000 });
    await expect(notice).toContainText("npm run dev");
    for (const [name, title] of [["Runs", "Runs"], ["Models", "Models"], ["Settings", "Settings"], ["Home", null]] as const) {
      await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name, exact: true }).click();
      if (title) await expect(page.getByRole("heading", { level: 1 })).toHaveText(title);
      await expect(notice).toBeVisible();
    }
    isAway = false;
    await expect(notice).toHaveCount(0, { timeout: 15_000 });
    await expect(page.getByRole("heading", { level: 1 })).toContainText(/^For math, pick/, { timeout: 15_000 });
  });
}

test("a server that answers is never called away", async ({ page }) => {
  for (const address of ADDRESSES.slice(0, 4)) {
    await open(page, address);
    await expect(page.getByText(AWAY)).toHaveCount(0);
  }
});
