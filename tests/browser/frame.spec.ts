import { ADDRESSES, expect, open, tab, test } from "./helpers";

test("no request leaves the machine", async ({ page }) => {
  const outside: string[] = [];
  page.on("request", (r) => {
    const { protocol, hostname } = new URL(r.url());
    if (!["data:", "blob:"].includes(protocol) && !["localhost", "127.0.0.1"].includes(hostname)) outside.push(r.url());
  });
  for (const address of ADDRESSES) await open(page, address);
  expect(outside).toEqual([]);
});

test("the fonts come with the app", async ({ page }) => {
  await open(page, "/");
  const loaded = await page.evaluate(async () => {
    const names = ["Outfit Variable", "Onest Variable", "JetBrains Mono Variable"];
    const found = await Promise.all(names.map((name) => document.fonts.load(`700 20px "${name}"`)));
    return found.map((faces) => faces.length > 0);
  });
  expect(loaded).toEqual([true, true, true]);
  expect(await page.evaluate(() => getComputedStyle(document.body).fontFamily)).toContain("Onest");
});

for (const [from, to] of [
  ["/evaluate?dataset=3", "/new?dataset=3"], ["/evaluate/1?from=old", "/runs/1?from=old"], ["/history", "/runs"],
  ["/learn?score=bleu", "/guide?score=bleu"], ["/leaderboard", "/arena/leaderboard"],
]) {
  test(`old addresses redirect: ${from}`, async ({ page }) => {
    await page.goto(from);
    await expect(page).toHaveURL(new RegExp(to.replace("?", "\\?") + "$"));
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  });
}

test("theme follows the system", async ({ page }) => {
  const ground = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await open(page, "/");
  expect(await ground()).toBe("rgb(247, 245, 255)");
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(await ground()).toBe("rgb(13, 9, 24)");
});

for (const width of [360, 390, 820, 1100, 1440]) {
  test(`no sideways scroll at ${width}`, async ({ page }) => {
    test.setTimeout(60_000);
    await page.setViewportSize({ width, height: 900 });
    const wide: string[] = [];
    for (const address of ADDRESSES) {
      await open(page, address);
      const over = await page.evaluate(() => {
        // A page may clip what does not fit. Clipped text is as lost as text off the side.
        const main = document.querySelector("main")!;
        const edge = document.documentElement.clientWidth;
        return Math.max(document.documentElement.scrollWidth - edge, main.scrollWidth - main.clientWidth);
      });
      if (over > 0) wide.push(`${address} by ${over}px`);
    }
    expect(wide).toEqual([]);
  });
}

for (const width of [360, 1440]) {
  test(`keyboard reaches every link and shows focus at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await open(page, "/");
    const seen: string[] = [];
    for (let i = 0; i < 6; i++) {
      await tab(page);
      const at = await page.evaluate(() => {
        const e = document.activeElement as HTMLElement, box = e.getBoundingClientRect();
        return {
          name: e.getAttribute("aria-label") ?? e.innerText, outline: getComputedStyle(e).outlineStyle,
          inside: box.left >= 0 && box.right <= innerWidth, tall: box.height,
        };
      });
      expect(at.outline, at.name).toBe("solid");
      expect(at.inside, at.name).toBe(true);
      expect(at.tall, at.name).toBeGreaterThanOrEqual(24);
      seen.push(at.name);
    }
    expect(seen.sort()).toEqual(["Datasets", "Home", "Models", "New run", "Runs", "Settings"]);
  });
}

test("the current page is marked, and links work", async ({ page }) => {
  await open(page, "/");
  const nav = page.getByRole("navigation", { name: "Main" });
  for (const [name, address] of [["Runs", "/runs"], ["Models", "/models"], ["Datasets", "/datasets"], ["Settings", "/settings"], ["Home", "/"]]) {
    await nav.getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(address + "$"));
    await expect(nav.locator("[aria-current=page]")).toHaveText(name);
  }
});
