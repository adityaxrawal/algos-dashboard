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
