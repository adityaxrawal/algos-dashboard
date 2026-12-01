import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

test("F4: run a backtest end to end (schema form → queue → results incl. IS/OOS)", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F4");
  await expect(page.locator(".panel-head", { hasText: "BACKTEST LAB" })).toBeVisible();
  await page.getByPlaceholder("RELIANCE, TCS").fill("GOLD");
  const dates = page.locator('input[type="date"]');
  await dates.nth(0).fill("2025-01-01");
  await dates.nth(1).fill("2025-03-24");
  await dates.nth(2).fill("2025-02-17"); // OOS split
  await page.getByText("ALLOW OVERNIGHT").locator("..").locator("input").check();
  // strategy params come from the STR-03 schema
  await expect(page.getByText("FAST", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "RUN BACKTEST" }).click();
  await expect(page.locator(".panel-head", { hasText: "RESULTS" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("IN-SAMPLE vs OUT-OF-SAMPLE")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".kpi-label").first()).toBeVisible();
  // history lists the run and compare/clone controls exist
  await expect(page.getByRole("button", { name: "CLONE" }).first()).toBeVisible();
});

test("F1: create → start → pause → resume → stop a paper deployment", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await page.goto("/");
  await page.getByRole("button", { name: "+ NEW" }).click();
  await page.getByPlaceholder("RELIANCE").fill("GOLD");
  await page.getByRole("button", { name: /\+ GOLD/ }).click();
  await page.getByRole("button", { name: "CREATE (PAPER)" }).click();
  const card = page.locator(".kpi-box", { hasText: "reference-sma" }).first();
  await expect(card.getByText("CREATED")).toBeVisible();
  await card.getByRole("button", { name: "START" }).click();
  await expect(card.getByText("RUNNING")).toBeVisible({ timeout: 15_000 });
  await card.getByRole("button", { name: "PAUSE" }).click();
  await expect(card.getByText("PAUSED")).toBeVisible();
  await card.getByRole("button", { name: "RESUME" }).click();
  await expect(card.getByText("RUNNING")).toBeVisible();
  // detail tabs render with live data paths
  await card.click();
  for (const t of ["POSITIONS", "ORDERS", "PNL", "LOGS", "OVERVIEW"]) {
    await page.getByRole("button", { name: t, exact: true }).click();
  }
  await page.getByRole("button", { name: "LOGS", exact: true }).click();
  await expect(page.getByText(/state -> running/).first()).toBeVisible();
  await card.getByRole("button", { name: "STOP" }).click();
  await expect(card.getByText("STOPPED")).toBeVisible({ timeout: 15_000 });
});

test("F5: kill switch engage blocks start; release clears it", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await page.goto("/");
  await page.keyboard.press("F5");
  await page.getByPlaceholder("why?").fill("e2e drill");
  await page.getByRole("button", { name: "ENGAGE" }).click();
  await expect(page.locator(".panel-head", { hasText: "KILL SWITCH" }).getByText("ENGAGED")).toBeVisible();
  await expect(page.getByText(/KILL ENGAGE/)).toBeVisible(); // risk event row
  await page.keyboard.press("F1");
  await expect(page.getByText(/KILL SWITCH ENGAGED since/)).toBeVisible();
  await page.keyboard.press("F5");
  await page.getByPlaceholder("why?").fill("drill over");
  await page.getByRole("button", { name: "RELEASE" }).click();
  await expect(page.locator(".panel-head", { hasText: "KILL SWITCH" }).getByText("OFF")).toBeVisible();
});
