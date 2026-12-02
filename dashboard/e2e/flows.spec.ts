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
  // M8: position sizing is chosen in the UI and travels with the run
  await page.getByTestId("sizing-mode").selectOption("pct_equity");
  await page.getByTestId("sizing-value").fill("5");
  await page.getByTestId("fill-price").selectOption("close");
  await page.getByTestId("fill-latency").fill("1");
  // strategy params come from the STR-03 schema
  await expect(page.getByText("FAST", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "RUN BACKTEST" }).click();
  await expect(page.locator(".panel-head", { hasText: "RESULTS" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("IN-SAMPLE vs OUT-OF-SAMPLE")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".kpi-label").first()).toBeVisible();
  // history lists the run and compare/clone controls exist
  await expect(page.getByRole("button", { name: "CLONE" }).first()).toBeVisible();
  // M10 analytics: cost waterfall and rolling charts render for the finished run
  await expect(page.getByTestId("analytics")).toBeVisible();
  await expect(page.getByTestId("cost-table")).toBeVisible({ timeout: 20_000 });
  // Monte Carlo on the finished run (daily returns: a short fixture run may have < 2 trades)
  await page.getByTestId("monte-carlo").locator("select").nth(1).selectOption("daily");
  await page.getByRole("button", { name: "RUN MONTE CARLO" }).click();
  await expect(page.getByTestId("monte-carlo").getByText(/sims of/)).toBeVisible({ timeout: 20_000 });
  // clone restores the stored sizing config into the form
  await page.getByTestId("sizing-mode").selectOption("fixed_qty");
  await page.getByRole("button", { name: "CLONE" }).first().click();
  await expect(page.getByTestId("sizing-mode")).toHaveValue("pct_equity");
  await expect(page.getByTestId("sizing-value")).toHaveValue("5");
  await expect(page.getByTestId("fill-price")).toHaveValue("close");
  await expect(page.getByTestId("fill-latency")).toHaveValue("1");
});

test("F12: optimise a parameter, get overfitting statistics and a verdict", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F12");
  await expect(page.locator(".panel-head", { hasText: "RESEARCH" }).first()).toBeVisible();
  await page.getByPlaceholder("RELIANCE, TCS").fill("GOLD");
  const dates = page.locator('input[type="date"]');
  await dates.nth(0).fill("2025-01-01");
  await dates.nth(1).fill("2025-03-24");
  await page.getByText("ALLOW OVERNIGHT").locator("..").locator("input").check();
  await expect(page.getByRole("button", { name: "RUN OPTIMISATION" })).toBeDisabled(); // nothing selected to search yet
  await page.getByLabel("search fast").check();
  await expect(page.getByTestId("combos")).toContainText("combinations");
  await page.getByRole("button", { name: "RUN OPTIMISATION" }).click();
  await expect(page.getByTestId("optimize-results")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("verdict")).toBeVisible();
  await expect(page.getByText("DEFLATED SHARPE", { exact: true })).toBeVisible();
});

test("F1: create → start → pause → resume → stop a paper deployment", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await page.goto("/");
  await page.keyboard.press("F1"); // the app lands on Monitor
  await page.getByRole("button", { name: "+ NEW" }).click();
  await page.getByPlaceholder("RELIANCE").fill("GOLD");
  await page.getByRole("button", { name: /\+ GOLD/ }).click();
  await page.getByTestId("sizing-mode").selectOption("fixed_notional");
  await page.getByTestId("sizing-value").fill("25000");
  await page.getByRole("button", { name: "CREATE (PAPER)" }).click();
  const card = page.locator(".kpi-box", { hasText: "reference-sma" }).first();
  await expect(card.getByText("CREATED")).toBeVisible();
  const listed = await (await page.request.get("/api/v1/deployments")).json();
  const mine = (listed.items ?? listed).find((d: { strategy_id: string }) => d.strategy_id === "reference-sma");
  expect(mine.sizing).toMatchObject({ mode: "fixed_notional", value: 25000 });
  await card.getByRole("button", { name: "START" }).click();
  await expect(card.getByText("RUNNING")).toBeVisible({ timeout: 15_000 });
  await card.getByRole("button", { name: "PAUSE" }).click();
  await expect(card.getByText("PAUSED")).toBeVisible();
  await card.getByRole("button", { name: "RESUME" }).click();
  await expect(card.getByText("RUNNING")).toBeVisible();
  // P2: the Monitor cockpit lists it (state + P&L column) and a row click deep-links to its Fleet detail
  await page.keyboard.press("`");
  const mrow = page.locator(".monitor .term-table tr", { hasText: "reference-sma" }).first();
  await expect(mrow).toContainText("RUNNING");
  await expect(page.locator(".monitor .kpi-label", { hasText: "PAPER P&L" })).toBeVisible();
  await mrow.focus(); // P5: rows are keyboard-reachable — Enter activates like a click
  await page.keyboard.press("Enter");
  await expect(page.locator(".panel-head", { hasText: "DEPLOYMENTS" }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "POSITIONS", exact: true })).toBeVisible(); // detail opened by the deep link
  // detail tabs render with live data paths
  await card.click();
  for (const t of ["POSITIONS", "ORDERS", "PNL", "DRIFT", "LOGS", "OVERVIEW"]) {
    await page.getByRole("button", { name: t, exact: true }).click();
  }
  await page.getByRole("button", { name: "DRIFT", exact: true }).click();
  await expect(page.getByTestId("drift")).toBeVisible();
  await page.getByRole("button", { name: "LOGS", exact: true }).click();
  await expect(page.getByText(/state -> running/).first()).toBeVisible();
  // STOP always asks what to do with open positions (hold or square off) - the user must choose
  await card.getByRole("button", { name: "STOP", exact: true }).click();
  await page.getByRole("dialog", { name: "Stop deployment" }).getByRole("button", { name: "STOP & SQUARE OFF" }).click();
  await expect(card.getByText("STOPPED")).toBeVisible({ timeout: 15_000 });
});

test("F5: kill switch needs typed KILL / RELEASE; engage blocks starting", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F5");
  await page.getByPlaceholder("why?").fill("e2e drill");
  await page.getByRole("button", { name: "ENGAGE", exact: true }).click();
  const dlg = page.getByRole("dialog", { name: "ENGAGE KILL SWITCH" });
  await expect(dlg.getByRole("button", { name: "ENGAGE", exact: true })).toBeDisabled(); // phrase not typed yet
  await dlg.getByPlaceholder("KILL").fill("KILL");
  await dlg.getByRole("button", { name: "ENGAGE", exact: true }).click();
  await expect(page.locator(".panel-head", { hasText: "KILL SWITCH" }).getByText("ENGAGED")).toBeVisible();
  await expect(page.getByText(/KILL ENGAGE/)).toBeVisible();
  await page.keyboard.press("F1");
  await expect(page.getByText(/KILL SWITCH ENGAGED since/)).toBeVisible();
  await expect(page.locator(".kill-banner")).toContainText("KILL SWITCH ENGAGED"); // P1: visible on every screen

  // while engaged, going live fails pre-flight with remediation (never reaches the typed phrase)
  await page.getByRole("button", { name: "+ NEW" }).click();
  await page.getByLabel("MODE").selectOption("live").catch(async () => page.locator("select").filter({ hasText: "LIVE (real money)" }).selectOption("live"));
  await page.getByPlaceholder("RELIANCE").fill("HDFC");
  await page.getByRole("button", { name: /\+ HDFCBANK/ }).click();
  await page.getByRole("button", { name: "CREATE (LIVE)" }).click();
  const card = page.locator(".kpi-box", { hasText: "LIVE" }).filter({ hasText: "reference-sma" }).first();
  await card.getByRole("button", { name: "GO LIVE" }).click();
  const pre = page.getByRole("dialog", { name: "Live pre-flight" });
  await expect(pre.getByText(/Release the platform kill switch/)).toBeVisible({ timeout: 20_000 });
  await pre.getByRole("button", { name: "CLOSE" }).click();

  await page.keyboard.press("F5");
  await page.getByPlaceholder("why?").fill("drill over");
  await page.getByRole("button", { name: "RELEASE", exact: true }).click();
  const rel = page.getByRole("dialog", { name: "RELEASE KILL SWITCH" });
  await rel.getByPlaceholder("RELEASE").fill("RELEASE");
  await rel.getByRole("button", { name: "RELEASE", exact: true }).click();
  await expect(page.locator(".panel-head", { hasText: "KILL SWITCH" }).getByText("OFF")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".kill-banner")).toHaveCount(0);
});

test("F1: live deployment — pre-flight green, typed confirmation, start, stop & hold", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F1"); // the app lands on Monitor
  const card = page.locator(".kpi-box", { hasText: "LIVE" }).filter({ hasText: "reference-sma" }).first();
  await card.getByRole("button", { name: "GO LIVE" }).click();
  const dlg = page.getByRole("dialog", { name: /GO LIVE/ });
  await expect(dlg.getByText(/pre-flight checks passed/)).toBeVisible({ timeout: 30_000 });
  const go = dlg.getByRole("button", { name: "START LIVE TRADING" });
  await expect(go).toBeDisabled();
  await dlg.getByPlaceholder("reference-sma LIVE").fill("reference-sma LIVE");
  await go.click();
  await expect(card.getByText("RUNNING")).toBeVisible({ timeout: 20_000 });
  await expect(card.getByText("LIVE", { exact: true }).first()).toBeVisible();
  // P1: while a live deployment is active EVERY screen shows the red live banner
  await expect(page.locator(".live-banner")).toContainText("LIVE TRADING ACTIVE");
  await page.keyboard.press("F5");
  await expect(page.locator(".live-banner")).toBeVisible();
  await page.keyboard.press("F1");
  await card.getByRole("button", { name: "STOP" }).click();
  await page.getByRole("button", { name: /STOP & HOLD POSITIONS/ }).click();
  await expect(card.getByText("STOPPED")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".live-banner")).toHaveCount(0);
});

test("F2: presets CRUD and the promotion gate", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await page.goto("/");
  await page.keyboard.press("F2");
  await page.getByText("reference-sma", { exact: true }).first().click();
  await expect(page.getByText(/Qualifying paper sessions: 20\/20/)).toBeVisible();
  await expect(page.getByText("LIVE ALLOWED")).toBeVisible();
  // P4: the pipeline panel shows the five steps and mirrors the server's gate (seeded: 20/20 sessions + approved review)
  const pipe = page.getByLabel("Strategy pipeline");
  await expect(pipe.getByRole("listitem")).toHaveCount(5);
  await expect(pipe.getByLabel("PAPER: done")).toContainText("20/20 qualifying sessions");
  await expect(pipe.getByLabel("LIVE: done")).toBeVisible();
  await expect(pipe.getByText(/Gate passed/)).toBeVisible();
  await pipe.getByLabel("BACKTEST", { exact: false }).getByRole("button").click(); // GO/OPEN → Backtest lab, strategy pre-filled
  await expect(page.locator(".panel-head", { hasText: "BACKTEST LAB" }).first()).toBeVisible();
  await page.keyboard.press("F2");
  await page.getByText("reference-sma", { exact: true }).first().click();
  await page.getByLabel("preset name").fill("e2e-fast");
  await page.getByRole("button", { name: "SAVE AS" }).click();
  await expect(page.getByRole("option", { name: "e2e-fast" })).toHaveCount(1);
  await page.getByLabel("preset", { exact: true }).selectOption({ label: "e2e-fast" });
  await page.getByLabel("preset name").fill("e2e-renamed");
  await page.getByRole("button", { name: "RENAME" }).click();
  await expect(page.getByRole("option", { name: "e2e-renamed" })).toHaveCount(1);
  await page.getByRole("button", { name: "DELETE" }).click();
  await expect(page.getByRole("option", { name: "e2e-renamed" })).toHaveCount(0);
});

test("F8: defaults, cost model, calendar, alerts tabs", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await page.goto("/");
  await page.keyboard.press("F8");
  const cap = page.getByText("DEFAULT CAPITAL").locator("..").locator("input");
  await expect(cap).toHaveValue(/\d+/); // defaults loaded
  await cap.fill("750000");
  await page.getByRole("button", { name: "SAVE DEFAULTS" }).click();
  await expect(page.getByText("Defaults saved")).toBeVisible();
  await page.getByRole("button", { name: "COST MODEL" }).click();
  await expect(page.getByText(/Indicative modelled cost of a ₹10L/)).toBeVisible();
  const f = page.getByLabel("brokerage_cap_intraday");
  await f.fill("25");
  await page.locator(".panel", { hasText: "EQUITY INTRADAY" }).getByRole("button", { name: "SAVE" }).click();
  await expect(page.getByText("equity_intraday saved")).toBeVisible();
  await page.locator(".panel", { hasText: "EQUITY INTRADAY" }).getByRole("button", { name: "RESET" }).click();
  await expect(page.getByText("equity_intraday reset to defaults")).toBeVisible();
  await page.getByRole("button", { name: "CALENDAR" }).click();
  await expect(page.getByText(/NSE HOLIDAYS/)).toBeVisible();
  await page.getByRole("button", { name: "ALERTS" }).click();
  await expect(page.getByText(/SMTP/).first()).toBeVisible();
  await page.getByText("Order fills").locator("input").check();
  await page.getByRole("button", { name: "SAVE", exact: true }).click();
  await expect(page.getByText("Alert settings saved")).toBeVisible();
  // the new default pre-fills the Backtest Lab
  await page.keyboard.press("F4");
  await expect(page.getByText("INITIAL CAPITAL").locator("..").locator("input")).toHaveValue("750000");
});

test("F5: blotter filters live in the URL and survive a reload; F7 shows alert history", async ({ page }) => {
  await page.goto("/?status=filled&mode=paper");
  await page.keyboard.press("F5");
  await expect(page.getByLabel("status")).toHaveValue("filled");
  await expect(page.getByLabel("mode")).toHaveValue("paper");
  await page.getByLabel("symbol", { exact: true }).fill("GOLD");
  await page.reload();
  await page.keyboard.press("F5");
  await expect(page.getByLabel("symbol", { exact: true })).toHaveValue("GOLD");
  await page.keyboard.press("F7");
  await expect(page.locator(".panel-head", { hasText: "ALERT HISTORY" })).toBeVisible();
  await expect(page.getByText(/KILL SWITCH ENGAGED/).first()).toBeVisible({ timeout: 10_000 }); // from the kill drill above
});

test("F6: record a corporate action, store a universe, scan liquidity, and use it from the backtest form", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F6");
  await expect(page.getByTestId("data-integrity")).toBeVisible();

  // corporate action
  await page.getByTestId("ca-symbol").fill("GOLD");
  await page.getByTestId("ca-date").fill("2025-02-03");
  await page.getByTestId("ca-factor").fill("10");
  await page.getByTestId("ca-add").click();
  await expect(page.getByTestId("corp-actions").getByRole("cell", { name: "2025-02-03" })).toBeVisible();

  // universe
  await page.getByRole("button", { name: "UNIVERSES", exact: true }).click();
  await page.getByTestId("uni-name").fill("e2e-idx");
  await page.getByTestId("uni-csv").fill("symbol,valid_from,valid_to\nGOLD,2020-01-01,2030-01-01\n");
  await page.getByTestId("uni-save").click();
  await expect(page.getByTestId("universes").getByRole("cell", { name: "e2e-idx" })).toBeVisible();

  // liquidity scan (floor of ₹1 so the seeded GOLD bars pass; an unknown symbol is explained)
  await page.getByRole("button", { name: "LIQUIDITY SCAN", exact: true }).click();
  await page.getByTestId("scan-symbols").fill("GOLD, GHOST");
  await page.getByTestId("scan-run").click();
  await expect(page.getByTestId("scan-summary")).toContainText("eligible on");
  await expect(page.getByTestId("scan").getByText("no daily bars stored")).toBeVisible();

  // the stored universe is selectable in the backtest form
  await page.keyboard.press("F4");
  await expect(page.getByTestId("universe-name").locator("option", { hasText: "e2e-idx" })).toHaveCount(1);
  await expect(page.getByTestId("adjust-volume")).toBeChecked();
});

test("F8: F&O margins, lot-size and expiry tables; F4 F&O block enforces a matching timeframe", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F8");
  await page.getByRole("button", { name: "FNO", exact: true }).click();
  await expect(page.getByTestId("fno-margins")).toBeVisible();

  // margins persist (the inputs are disabled until the saved settings have loaded)
  await expect(page.getByTestId("m-short")).toHaveValue("15");
  await page.getByTestId("m-short").fill("20");
  await page.getByTestId("m-save").click();
  await page.reload();
  await page.keyboard.press("F8");
  await page.getByRole("button", { name: "FNO", exact: true }).click();
  await expect(page.getByTestId("m-short")).toHaveValue("20");

  // lot size entry
  await page.getByTestId("lot-symbol").fill("TESTX");
  await page.getByTestId("lot-date").fill("2024-01-01");
  await page.getByTestId("lot-size").fill("25");
  await page.getByTestId("lot-save").click();
  await expect(page.getByTestId("fno-lots").getByRole("cell", { name: "TESTX" })).toBeVisible();

  // generated expiry dates (seed rule: NIFTY weekly moves Thursday -> Tuesday from 2025-09-01)
  await page.getByTestId("prev-start").fill("2025-09-01");
  await page.getByTestId("prev-end").fill("2025-09-20");
  await page.getByTestId("prev-run").click();
  await expect(page.getByTestId("prev-out")).toContainText("2025-09-02 (Tue)");

  // F4: the F&O block validates that the timeframe matches the option interval
  await page.keyboard.press("F4");
  const dates = page.locator('input[type="date"]');
  await dates.nth(0).fill("2025-03-17");
  await dates.nth(1).fill("2025-03-21");
  await page.getByTestId("fno-enabled").check();
  await page.getByTestId("fno-add").click();
  await page.getByTestId("fno-sym-0").fill("NIFTY");
  await page.getByTestId("fno-sid-0").fill("13");
  await expect(page.getByText(/Timeframe must be 5m/)).toBeVisible();
  await expect(page.getByRole("button", { name: "RUN BACKTEST" })).toBeDisabled();
});


test("F5: portfolio limits (total capital, one-symbol concentration) save and persist", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F5");
  const cap = page.getByText("MAX TOTAL CAPITAL", { exact: false }).locator("..").locator("input");
  const conc = page.getByText("MAX % OF CAPITAL IN ONE SYMBOL", { exact: false }).locator("..").locator("input");
  await expect(cap).toBeVisible();
  await page.getByText("MAX DAILY LOSS", { exact: false }).first().locator("..").locator("input").fill("10000");
  await cap.fill("2000000");
  await conc.fill("30");
  await page.getByRole("button", { name: "SAVE LIMITS" }).click();
  await page.reload();
  await page.keyboard.press("F5");
  await expect(page.getByText("MAX TOTAL CAPITAL", { exact: false }).locator("..").locator("input")).toHaveValue("2000000");
  await expect(page.getByText("MAX % OF CAPITAL IN ONE SYMBOL", { exact: false }).locator("..").locator("input")).toHaveValue("30");
});


test("F2: previewing a new strategy shows the CLI command and generated files, and writes nothing", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F2");
  await expect(page.getByTestId("new-strategy")).toBeVisible();
  await expect(page.getByTestId("ns-preview")).toBeDisabled();
  await page.getByTestId("ns-name").fill("e2e-demo");
  await page.getByTestId("ns-kind").selectOption("momentum");
  await page.getByTestId("ns-preview").click();
  await expect(page.getByTestId("ns-command")).toHaveText("algod new-strategy e2e-demo --kind momentum");
  await expect(page.getByText("src/algo_dashboard/strategies/e2e_demo/strategy.py", { exact: true })).toBeVisible();
  await expect(page.getByText("tests/fixtures/golden_e2e_demo_expected.json", { exact: true })).toBeVisible();
});


test("F7: the report panel shows totals and queues an email once", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F7");
  await expect(page.getByTestId("report-panel")).toBeVisible();
  await expect(page.getByTestId("report-total")).toContainText("trades");
  await page.getByTestId("report-period").selectOption("weekly");
  await expect(page.getByTestId("report-total")).toContainText(" to ");
  await page.getByTestId("report-send").click();
  await expect(page.getByText(/Queued: Weekly report/)).toBeVisible();
});


test("F8 FNO: verify against the Dhan master reports a changed lot size", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F8");
  await page.getByRole("button", { name: "FNO", exact: true }).click();
  await page.getByTestId("fno-verify-btn").click();
  await expect(page.getByTestId("fno-verify-result")).toContainText("LOT CHANGED BANKNIFTY: 30 → 35");
});

test("F1: an F&O deployment needs its underlying among the instruments, and stores the F&O block + overnight opt-in", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F1"); // the app lands on Monitor
  await page.getByRole("button", { name: "+ NEW" }).click();
  await page.getByPlaceholder("RELIANCE").fill("GOLD");
  await page.getByRole("button", { name: /\+ GOLD/ }).click();
  await page.getByTestId("fno-enabled").check();
  await page.getByTestId("fno-add").click();
  await page.getByTestId("fno-sym-0").fill("NIFTY");
  await page.getByTestId("fno-sid-0").fill("13");
  // NIFTY is not among the picked instruments (only GOLD) -> blocked with a plain-language reason
  await expect(page.getByText(/Add NIFTY to the deployment's instruments too/)).toBeVisible();
  await expect(page.getByRole("button", { name: "CREATE (PAPER)" })).toBeDisabled();
  // pick the underlying as well: the F&O error clears and the form can be submitted
  await page.getByPlaceholder("RELIANCE").fill("NIFTY");
  await page.getByRole("button", { name: /\+ NIFTY/ }).first().click();
  await page.getByTestId("allow-overnight").check();
  await expect(page.getByRole("button", { name: "CREATE (PAPER)" })).toBeEnabled();
  await page.getByRole("button", { name: "CREATE (PAPER)" }).click();
  await expect(page.getByText(/Created dep-/)).toBeVisible();
  const items = (await (await page.request.get("/api/v1/deployments")).json()).items;
  const made = items.find((d: { fno?: { underlyings?: unknown[] } }) => d.fno?.underlyings?.length);
  expect(made.allow_overnight).toBe(true);
  expect(made.fno.underlyings[0].symbol).toBe("NIFTY");
});
