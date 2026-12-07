import { expect, test, type ConsoleMessage } from "@playwright/test";

const PAGES: { key: string; label: string }[] = [
  { key: "`", label: "DEPLOYMENTS" },
  { key: "F1", label: "DEPLOYMENTS" }, { key: "F2", label: "STRATEGY LIBRARY" }, { key: "F3", label: "INSTRUMENT" },
  { key: "F4", label: "BACKTEST LAB" }, { key: "F5", label: "KILL SWITCH" }, { key: "F6", label: "" }, { key: "F7", label: "" },
  { key: "F8", label: "" }, { key: "F9", label: "" }, { key: "F10", label: "" }, { key: "F11", label: "" },
  { key: "F12", label: "RESEARCH" },
];

test("every workspace renders without console/page errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m: ConsoleMessage) => {
    // 4xx/5xx responses from expected "not configured yet" states are logged by the browser itself
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console: ${m.text()}`);
  });
  await page.goto("/");
  for (const p of PAGES) {
    await page.keyboard.press(p.key);
    if (p.label) await expect(page.locator(".panel-head", { hasText: p.label }).first()).toBeVisible();
    await page.waitForTimeout(400);
  }
  expect(errors).toEqual([]);
});

test("P1: trading strip, index strip and status bar are on every workspace; ? opens the key help", async ({ page }) => {
  await page.goto("/");
  for (const key of ["F1", "F4", "F5", "F8", "F10", "F11"]) {
    await page.keyboard.press(key);
    const bar = page.locator(".term-topbar");
    await expect(bar).toContainText("PAPER P&L");
    await expect(bar).toContainText("KILL");
    await expect(bar).toContainText("RISK");
    await expect(page.locator(".index-strip")).toContainText("NIFTY"); // MKT-01 via the fake Dhan
    await expect(page.locator(".term-footer")).toContainText("API");
  }
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toHaveCount(0);
});

test("P3: four modes with numbered screens; digits switch screen, F-keys still work, typing is not hijacked", async ({ page }) => {
  await page.goto("/");
  const tab = (name: string) => page.getByRole("tab", { name, exact: false });
  await expect(page.getByRole("tab", { name: "MONITOR", exact: true })).toHaveAttribute("aria-selected", "true");
  // mode click opens that mode's first screen
  await page.getByRole("tab", { name: "BUILD", exact: true }).click();
  await expect(tab("STRATEGIES")).toHaveAttribute("aria-selected", "true");
  // digits pick the screen inside the mode: 2 = Backtest lab
  await page.keyboard.press("2");
  await expect(page.locator(".panel-head", { hasText: "BACKTEST LAB" }).first()).toBeVisible();
  await expect(tab("BACKTEST LAB")).toHaveAttribute("aria-selected", "true");
  // F-keys are aliases that also switch the mode: F5 = Blotter, inside MONITOR
  await page.keyboard.press("F5");
  await expect(page.getByRole("tab", { name: "MONITOR", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(tab("BLOTTER & RISK")).toHaveAttribute("aria-selected", "true");
  // a digit typed into a form control must not switch screen
  await page.getByLabel("symbol", { exact: true }).fill("12");
  await expect(page.getByLabel("symbol", { exact: true })).toHaveValue("12");
  await expect(tab("BLOTTER & RISK")).toHaveAttribute("aria-selected", "true");
  // screen titles follow the screen
  await expect(page).toHaveTitle(/BLOTTER & RISK · ALGOD/);
});

test("P5: density toggle applies, persists across reload, and toggles back", async ({ page }) => {
  await page.goto("/");
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-density", "comfortable");
  await page.getByRole("button", { name: /^SYS/ }).click();
  await page.getByRole("button", { name: "COMFORTABLE" }).click();
  await expect(html).toHaveAttribute("data-density", "compact");
  await page.reload();
  await expect(html).toHaveAttribute("data-density", "compact");
  await page.getByRole("button", { name: /^SYS/ }).click();
  await page.getByRole("button", { name: "COMPACT" }).click();
  await expect(html).toHaveAttribute("data-density", "comfortable");
});

test("deep links: ?ws= opens that screen, keeps other filters, survives reload; plain / lands on Monitor", async ({ page }) => {
  await page.goto("/?ws=F2_STRATEGY&lib=reference-sma"); // a shared strategy-screen link keeps working
  await expect(page.locator(".panel-head", { hasText: "STRATEGY LIBRARY" })).toBeVisible();
  await expect(page.getByLabel("Strategy pipeline")).toBeVisible();
  await page.keyboard.press("F5");
  await expect(page).toHaveURL(/ws=F5_BLOTTER/);
  await expect(page).toHaveURL(/lib=reference-sma/); // other filters untouched
  await page.reload();
  await expect(page.getByRole("tab", { name: "BLOTTER & RISK" })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("`");
  await expect(page).not.toHaveURL(/ws=/); // Monitor is the default, so it needs no param
  await page.goto("/");
  await expect(page.getByRole("tab", { name: "COCKPIT" })).toHaveAttribute("aria-selected", "true");
});

test("P5: Monitor cockpit on a phone — one column, full-width panels, no page-level horizontal scroll", async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await ctx.newPage();
  await page.goto("/");
  await expect(page.getByRole("tab", { name: "COCKPIT" })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(".monitor .kpi-label", { hasText: "COMBINED P&L" })).toBeVisible();
  const m = await page.evaluate(() => {
    const panels = [...document.querySelectorAll(".monitor .hgrid .panel")].map((e) => e.getBoundingClientRect());
    return {
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      widths: panels.map((r) => Math.round(r.width)),
      lefts: panels.map((r) => Math.round(r.left)),
    };
  });
  expect(m.overflow).toBeLessThanOrEqual(0);
  // the index strip scrolls sideways on a phone instead of clipping its last symbol
  const strip = page.locator(".index-strip");
  // retrying assertion: IndexStrip swaps its loading <div> for the loaded one, and a one-shot read can land on the
  // detached element (getComputedStyle then returns "")
  await expect(strip).toHaveCSS("overflow-x", "auto");
  await expect(strip.locator(".idx-item").nth(2)).toBeAttached(); // the quotes load asynchronously; scroll only once they are in
  await strip.evaluate((e) => { e.scrollLeft = e.scrollWidth; });
  const lastIdx = strip.locator(".idx-item").last();
  await expect(lastIdx).toBeInViewport({ ratio: 0.99 });
  expect(m.widths.length).toBeGreaterThanOrEqual(5);
  expect(new Set(m.widths).size).toBe(1); // every panel spans the column, none shrink to their content
  expect(new Set(m.lefts).size).toBe(1); // and they stack in a single column
  // "needs attention" is hoisted above the tables; the risk gauges are still reachable by scrolling
  const top = (name: string) => page.locator(".monitor .hgrid .panel", { has: page.locator(".panel-head", { hasText: name }) })
    .first().evaluate((e) => e.getBoundingClientRect().top + window.scrollY);
  expect(await top("NEEDS ATTENTION")).toBeLessThan(await top("DEPLOYMENTS")); // visual order (CSS `order`), not DOM order
  await page.locator(".monitor .hgrid .panel-head", { hasText: "RISK HEADROOM" }).scrollIntoViewIfNeeded();
  await expect(page.locator(".monitor .hgrid .panel-head", { hasText: "RISK HEADROOM" })).toBeInViewport();
  await ctx.close();
});

test("grid panels keep their content visible: no table or panel body collapsed to its header on any screen", async ({ page }) => {
  await page.goto("/");
  for (const key of ["`", "F1", "F5", "F11", "F9", "F2", "F4", "F12", "F3", "F6", "F7", "F10", "F8"]) {
    await page.keyboard.press(key);
    await page.waitForTimeout(500);
    const collapsed = await page.evaluate(() =>
      [...document.querySelectorAll(".term-main .table-wrap, .term-main .panel-body")]
        .filter((e) => {
          const el = e as HTMLElement;
          const hasContent = (el.textContent ?? "").trim().length > 0 || el.querySelector("tbody tr");
          return hasContent && el.getBoundingClientRect().height < 20; // a body that is only padding, or a table squeezed away
        })
        .map((e) => `${(e as HTMLElement).className}: ${(e.textContent ?? "").slice(0, 30)}`),
    );
    expect(collapsed, `screen ${key}`).toEqual([]);
  }
});
