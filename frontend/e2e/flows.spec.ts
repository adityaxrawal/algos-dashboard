import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

test("F4: run a backtest end to end (schema form → queue → results incl. IS/OOS)", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F4");
  await expect(page.locator(".panel-head", { hasText: "BACKTEST LAB" })).toBeVisible();
  // the first listed strategy is whichever sorts first (equity-sleeve since M20); this flow needs the SMA reference
  await page.getByRole("combobox", { name: "STRATEGY" }).selectOption({ label: "reference-sma v1.0.0" });
  await page.getByPlaceholder("RELIANCE, NIFTY, TCS").fill("GOLD");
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
  await page.getByRole("combobox", { name: "STRATEGY" }).selectOption({ label: "reference-sma v1.0.0" });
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
  await page.getByRole("combobox", { name: "STRATEGY", exact: true }).selectOption({ label: "reference-sma v1.0.0" });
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
  // M23.3: pause / resume / size / stop each ask for a written reason (journal + audit)
  await card.getByRole("button", { name: "PAUSE" }).click();
  const pauseDlg = page.getByRole("dialog", { name: "PAUSE deployment" });
  await expect(pauseDlg.getByRole("button", { name: "CONFIRM PAUSE" })).toBeDisabled();
  await pauseDlg.getByLabel("Reason").fill("e2e: news at 14:00");
  await pauseDlg.getByRole("button", { name: "CONFIRM PAUSE" }).click();
  await expect(card.getByText("PAUSED")).toBeVisible();
  await card.getByRole("button", { name: "RESUME" }).click();
  const resumeDlg = page.getByRole("dialog", { name: "RESUME deployment" });
  await resumeDlg.getByLabel("Reason").fill("e2e: news passed");
  await resumeDlg.getByRole("button", { name: "CONFIRM RESUME" }).click();
  await expect(card.getByText("RUNNING")).toBeVisible();
  await card.getByRole("button", { name: /SIZE ×1/ }).click();
  const sizeDlg = page.getByRole("dialog", { name: "SIZE deployment" });
  await sizeDlg.getByLabel("Size factor").selectOption("0.5");
  await sizeDlg.getByLabel("Reason").fill("e2e: halve while testing");
  await sizeDlg.getByRole("button", { name: "CONFIRM SIZE" }).click();
  await expect(card.getByText("SIZE ×0.5").first()).toBeVisible();
  // P2: the Monitor cockpit lists it (state + P&L column) and a row click deep-links to its Fleet detail
  await page.keyboard.press("`");
  const mrow = page.locator(".monitor .term-table tr", { hasText: "reference-sma" }).first();
  await expect(mrow).toContainText("RUNNING");
  await expect(page.locator(".monitor .kpi-label", { hasText: "PAPER P&L" })).toBeVisible();
  await mrow.focus(); // P5: rows are keyboard-reachable — Enter activates like a click
  await page.keyboard.press("Enter");
  await expect(page.locator(".panel-head", { hasText: "DEPLOYMENTS" }).first()).toBeVisible();
  const detail = page.getByTestId("dep-detail");
  await expect(detail).toBeVisible(); // detail opened by the deep link
  // the former tabs are now panels of one grid: all visible together, no tab buttons
  await card.click();
  for (const t of ["P&L", "OVERVIEW", "POSITIONS", "ORDERS", "DRIFT", "LOGS"]) {
    await expect(detail.locator(".panel-head", { hasText: t }).first()).toBeVisible();
  }
  await expect(detail.getByRole("button", { name: "POSITIONS", exact: true })).toHaveCount(0);
  await expect(page.getByTestId("drift")).toBeVisible();
  await expect(detail.getByText(/state -> running/).first()).toBeVisible({ timeout: 12_000 }); // logs poll every 5 s now that the panel is mounted from the start
  // STOP always asks what to do with open positions (hold or square off) - the user must choose
  await card.getByRole("button", { name: "STOP", exact: true }).click();
  const stopDlg = page.getByRole("dialog", { name: "Stop deployment" });
  await stopDlg.getByLabel("Reason").fill("e2e: end of the flow");
  await stopDlg.getByRole("button", { name: "STOP & SQUARE OFF" }).click();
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
  await page.getByRole("combobox", { name: "STRATEGY", exact: true }).selectOption({ label: "reference-sma v1.0.0" });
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
  await page.getByRole("dialog", { name: "Stop deployment" }).getByLabel("Reason").fill("e2e: live test over");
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

test("F8: defaults, cost model, calendar and alerts share one grid (no tabs)", async ({ page }) => {
  page.on("dialog", (d) => void d.accept());
  await page.goto("/");
  await page.keyboard.press("F8");
  const cap = page.getByText("DEFAULT CAPITAL").locator("..").locator("input");
  await expect(cap).toHaveValue(/\d+/); // defaults loaded
  await cap.fill("750000");
  await page.getByRole("button", { name: "SAVE DEFAULTS" }).click();
  await expect(page.getByText("Defaults saved")).toBeVisible();
  await expect(page.getByText(/Indicative modelled cost of a ₹10L/)).toBeVisible();
  const f = page.getByLabel("brokerage_cap_intraday");
  await f.fill("25");
  await page.locator(".panel", { hasText: "EQUITY INTRADAY" }).getByRole("button", { name: "SAVE" }).click();
  await expect(page.getByText("equity_intraday saved")).toBeVisible();
  await page.locator(".panel", { hasText: "EQUITY INTRADAY" }).getByRole("button", { name: "RESET" }).click();
  await expect(page.getByText("equity_intraday reset to defaults")).toBeVisible();
  await expect(page.getByText(/NSE HOLIDAYS/)).toBeVisible();
  await expect(page.getByText(/SMTP/).first()).toBeVisible();
  await page.getByText("Order fills").locator("input").check();
  await page.locator(".panel", { hasText: "EMAIL ALERTS" }).getByRole("button", { name: "SAVE", exact: true }).click();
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
  await page.getByRole("tab", { name: /INTEGRITY/ }).click(); // M33.5: F6 is in tabs
  await expect(page.getByTestId("data-integrity")).toBeVisible();

  // corporate action
  await page.getByTestId("ca-symbol").fill("GOLD");
  await page.getByTestId("ca-date").fill("2025-02-03");
  await page.getByTestId("ca-factor").fill("10");
  await page.getByTestId("ca-add").click();
  await expect(page.getByTestId("corp-actions").getByRole("cell", { name: "2025-02-03" })).toBeVisible();

  // universe
  await page.getByTestId("uni-name").fill("e2e-idx");
  await page.getByTestId("uni-csv").fill("symbol,valid_from,valid_to\nGOLD,2020-01-01,2030-01-01\n");
  await page.getByTestId("uni-save").click();
  await expect(page.getByTestId("universes").getByRole("cell", { name: "e2e-idx" })).toBeVisible();
  // PRC-3: a generated universe is locked: marked, versioned, no DEL, and its name cannot be saved over
  const generated = page.getByTestId("universes").getByRole("row", { name: /e2e-generated/ });
  await expect(page.getByTestId("uni-lock-e2e-generated")).toBeVisible();
  await expect(generated.getByRole("button", { name: "DEL" })).toHaveCount(0);
  await expect(generated).toContainText(/[0-9a-f]{8}/);
  await page.getByTestId("uni-name").fill("e2e-generated");
  await expect(page.getByTestId("uni-save")).toBeDisabled();
  await page.getByTestId("uni-name").fill("e2e-idx");

  // liquidity scan (floor of ₹1 so the seeded GOLD bars pass; an unknown symbol is explained)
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
  await expect(page.getByTestId("fno-margins")).toBeVisible();

  // margins persist (the inputs are disabled until the saved settings have loaded)
  await expect(page.getByTestId("m-short")).toHaveValue("15");
  await page.getByTestId("m-short").fill("20");
  // OPS-2: a measured spread per underlying; blank = the global value
  await expect(page.getByTestId("m-spread-nifty")).toHaveValue("");
  await page.getByTestId("m-spread-nifty").fill("8");
  await page.getByTestId("m-spread-banknifty").fill("55");
  await page.getByTestId("m-save").click();
  await page.reload();
  await page.keyboard.press("F8");
  await expect(page.getByTestId("m-short")).toHaveValue("20");
  await expect(page.getByTestId("m-spread-nifty")).toHaveValue("8");
  await expect(page.getByTestId("m-spread-banknifty")).toHaveValue("55");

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
  await page.getByTestId("fno-verify-btn").click();
  await expect(page.getByTestId("fno-verify-result")).toContainText("LOT CHANGED BANKNIFTY: 30 → 35");
});

test("F1: an F&O deployment needs its underlying among the instruments, and stores the F&O block + overnight opt-in", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F1"); // the app lands on Monitor
  await page.getByRole("button", { name: "+ NEW" }).click();
  await page.getByRole("combobox", { name: "STRATEGY", exact: true }).selectOption({ label: "reference-sma v1.0.0" });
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

test("F4: cloning a run keeps its parameters even when the strategy schema loads late (BUG-7)", async ({ page }) => {
  const fillSetup = async () => {
    await page.getByRole("combobox", { name: "STRATEGY" }).selectOption({ label: "reference-sma v1.0.0" });
    await page.getByPlaceholder("RELIANCE, NIFTY, TCS").fill("GOLD");
    const dates = page.locator('input[type="date"]');
    await dates.nth(0).fill("2025-01-01");
    await dates.nth(1).fill("2025-03-24");
    await page.getByText("ALLOW OVERNIGHT").locator("..").locator("input").check();
  };
  const fast = () => page.getByText("FAST", { exact: true }).locator("..").locator("input");

  // 1. a run with a non-default parameter (the schema default is 5)
  await page.goto("/");
  await page.keyboard.press("F4");
  await fillSetup();
  await expect(fast()).toBeVisible();
  await fast().fill("9");
  await page.getByRole("button", { name: "RUN BACKTEST" }).click();
  await expect(page.locator(".panel-head", { hasText: "RESULTS" })).toBeVisible({ timeout: 30_000 });

  // 2. fresh page, schema responses delayed well past the old 400 ms timer
  await page.route("**/api/v1/strategies/*/schema", async (route) => {
    await new Promise((r) => setTimeout(r, 1500));
    await route.continue();
  });
  await page.goto("/");
  await page.keyboard.press("F4");
  await expect(page.getByRole("button", { name: "CLONE" }).first()).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "CLONE" }).first().click();
  await expect(fast()).toBeVisible({ timeout: 15_000 }); // the delayed schema has now arrived
  await expect(fast()).toHaveValue("9"); // …and did not overwrite the cloned value with the default
  await page.waitForTimeout(1000);
  await expect(fast()).toHaveValue("9");

  // 3. the request that runs carries the cloned parameter
  const req = page.waitForRequest((r) => r.method() === "POST" && /\/api\/v1\/backtests$/.test(r.url()));
  await page.getByRole("button", { name: "RUN BACKTEST" }).click();
  expect((await req).postDataJSON().params.fast).toBe(9);
});

test("F4: a run over a locked hold-out is refused with the reason; a normal run shows what it will count (PRC-1/2)", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F4");
  await page.getByRole("combobox", { name: "STRATEGY" }).selectOption({ label: "reference-sma v1.0.0" });
  await page.getByPlaceholder("RELIANCE, NIFTY, TCS").fill("GOLD");
  const dates = page.locator('input[type="date"]');
  await dates.nth(0).fill("2025-01-01");
  await dates.nth(1).fill("2025-03-24");
  await page.getByText("ALLOW OVERNIGHT").locator("..").locator("input").check();

  // inside the research window: the notice says how many trials the run adds to the prereg
  const notice = page.getByTestId("research-notice");
  await expect(notice).toContainText("Pre-registered as e2e-prereg", { timeout: 10_000 });
  await expect(notice).toContainText("new trial");
  await expect(page.getByRole("button", { name: "RUN BACKTEST" })).toBeEnabled();

  // the TO picker is capped the day before the lock
  await expect(dates.nth(1)).toHaveAttribute("max", "2025-11-30");

  // reaching the locked window: the server's reason is shown and RUN is disabled
  await dates.nth(1).fill("2026-01-15");
  await expect(notice).toContainText("locked", { timeout: 10_000 });
  await expect(notice).toContainText("2025-12-01");
  await expect(page.getByRole("button", { name: "RUN BACKTEST" })).toBeDisabled();

  // and the API itself refuses it (the UI is not the only guard)
  const res = await page.request.post("/api/v1/backtests", {
    data: { strategy_id: "reference-sma", symbols: [{ symbol: "GOLD", segment: "NSE_EQ", instrument: "EQUITY" }], timeframe: "daily",
      from: "2025-01-01", to: "2026-01-15", initial_capital: "100000", slippage_bps: 0, params: {} },
  });
  expect(res.status()).toBe(409);
  expect(await res.text()).toContain("HOLDOUT_LOCKED");
});

test("F6: data health shows every dataset with its lag, a coverage drill-down, the nightly and token cards, and the top-bar indicator (MIS-1/MIS-5)", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F6");
  const panel = page.getByTestId("data-health");
  await expect(panel).toBeVisible();
  // the seeded Dhan daily store ends long ago -> stale; a dataset nothing was ingested for reads as "no data", not red
  await expect(page.getByTestId("health-dhan_daily")).toHaveAttribute("data-status", "red");
  await expect(page.getByTestId("health-bhavcopy")).toHaveAttribute("data-status", "missing");
  await expect(page.getByTestId("nightly-card")).toBeVisible();
  await expect(page.getByTestId("token-card")).toBeVisible();

  // NSE datasets drill down into a coverage calendar; Dhan bar stores do not
  await expect(page.getByTestId("health-dhan_daily").getByRole("button", { name: "COVERAGE" })).toHaveCount(0);
  await page.getByTestId("health-bhavcopy").getByRole("button", { name: "COVERAGE" }).click();
  await expect(page.getByTestId("drill-bhavcopy")).toContainText("Last 60 days");

  // the top bar says something is stale (amber, per the plan) and links here
  await expect(page.getByTestId("data-health-dot")).toContainText("STALE");
});

test("BUG-9: the market-hours panel is driven by the server calendar, not the weekday rules", async ({ page }) => {
  await page.goto("/");
  const reason = page.getByTestId("session-reason");
  await expect(reason).toBeVisible();
  await expect(reason).not.toContainText("Calendar unavailable");
  await expect(reason).not.toContainText("Loading calendar");
});

test("F8: the event calendar can be edited, imported, saved, and survives a reload (PAR-7)", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F8");
  const panel = page.getByTestId("events-panel");
  await expect(panel).toContainText(/\d+ saved/); // loaded
  const before = await panel.getByTestId("event-row").count();

  // an incomplete row blocks SAVE and says why
  await panel.getByTestId("event-add").click();
  await expect(panel.getByTestId("event-save")).toBeDisabled();
  const row = panel.getByTestId("event-row").last();
  await expect(row).toContainText("date must be YYYY-MM-DD");
  await row.getByLabel("Event date").fill("2031-02-01");
  await row.getByLabel("Event type").selectOption("budget");
  await row.getByLabel("Event description").fill("Union Budget (e2e)");
  await expect(panel.getByTestId("event-save")).toBeEnabled();

  // pasted CSV is added to the table, not written
  await panel.getByTestId("event-csv").fill("date,label\n2031-03-19,FOMC\n");
  await panel.getByTestId("event-import").click();
  await expect(panel.getByTestId("event-row")).toHaveCount(before + 2);

  await panel.getByTestId("event-save").click();
  await expect(page.getByText(/Saved \d+ events/)).toBeVisible();
  await page.reload();
  await page.keyboard.press("F8");
  await expect(panel.getByTestId("event-row")).toHaveCount(before + 2);
  await expect(panel.locator('input[value="Union Budget (e2e)"]')).toHaveCount(1);
  // the legacy two-column import got its type from the label
  await expect(panel.locator('select[aria-label="Event type"]').last()).toHaveValue(/fomc|budget/);
});

test("F8: the F&O verification results show pass/fail with what differs, and the measured option spreads with their date (MIS-3)", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("F8");
  const panel = page.getByTestId("fno-checks");
  await expect(panel).toBeVisible();
  const ref = panel.getByTestId("check-fo_reference");
  await expect(ref).toHaveAttribute("data-status", "fail");
  await expect(ref).toContainText("BANKNIFTY: 2 settled expiries NSE lists but our rules do not generate");
  await expect(ref).toContainText("2022-01-06");
  await expect(panel.getByTestId("check-fno_expiry:NIFTY")).toHaveAttribute("data-status", "pass");
  const sp = panel.getByTestId("check-spreads");
  await expect(sp).toContainText("2026-12-04");
  await expect(sp.getByRole("row", { name: /ATM/ })).toContainText("2");
});

test("F12: the research pipeline shows prereg outcomes, the hold-out lock and the register, and opens a report safely (MIS-2)", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("dialog", (d) => { errors.push(`dialog: ${d.message()}`); void d.dismiss(); });
  await page.goto("/");
  await page.keyboard.press("F12");
  const pipe = page.getByTestId("pipeline");
  await expect(pipe).toBeVisible();

  // hold-out banner: the bound strategy, its lock date and state
  const hold = pipe.getByTestId("holdout-reference-sma");
  await expect(hold).toContainText("e2e-prereg");
  await expect(hold).toContainText("2025-12-01");
  await expect(hold).toContainText("LOCKED");

  // cards: a passed+accepted signal and an open strategy prereg
  await expect(pipe.getByTestId("prereg-e2e-signal")).toHaveAttribute("data-outcome", "accepted");
  await expect(pipe.getByTestId("prereg-e2e-prereg")).toHaveAttribute("data-outcome", "open");
  await expect(pipe.getByTestId("register")).toContainText("seed-signal");

  // the ledger of a prereg and a rendered report; the <script> in the prereg text is shown as text, never run
  await pipe.getByTestId("prereg-e2e-signal").getByRole("button", { name: /LEDGER/ }).click();
  await expect(pipe.getByTestId("ledger-e2e-signal")).toContainText("first run");
  await pipe.getByTestId("prereg-e2e-signal").getByRole("button", { name: "PREREG" }).click();
  const viewer = pipe.getByTestId("doc-viewer");
  await expect(viewer).toContainText("<script>alert(1)</script>");
  await expect(viewer.locator("script")).toHaveCount(0);
  await expect(viewer.locator("strong")).toContainText("for the e2e run");
  expect(errors).toEqual([]);
});

test("F13: the library lists every plugin, shows the seeded gate batch, and opens a gate run with every section (M30)", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/?ws=F13_LIBRARY");
  const table = page.getByTestId("library-table");
  await expect(table).toContainText("reference-sma");
  // a bound prereg without a gate-spec cannot be batched: its checkbox is disabled and says why
  await expect(page.getByRole("checkbox", { name: /Select reference-sma.*prereg does not load/ })).toBeDisabled();
  // M31.2/M31.3 funnel columns: a line that failed §6.2 offers neither the hold-out run nor paper
  await expect(table.getByRole("columnheader", { name: "HOLD-OUT" })).toBeVisible();
  await expect(table.getByRole("columnheader", { name: "PAPER" })).toBeVisible();
  await expect(table.getByRole("button", { name: /Run the hold-out of reference-sma/ })).toHaveCount(0);
  await expect(table.getByRole("button", { name: /Create the paper deployment of reference-sma/ })).toHaveCount(0);

  const runs = page.getByTestId("batch-runs");
  await expect(runs).toContainText("reference-sma");
  await runs.getByRole("button", { name: /Open gate run/ }).first().click();

  const detail = page.locator("[aria-label^='Gate run ']");
  await expect(detail.getByTestId("gate-checks")).toContainText("OOS net Sharpe");
  await expect(detail.getByTestId("gate-checks")).toContainText("≥ 0.8");
  await expect(detail.getByTestId("gate-folds")).toContainText("2024-07-01");
  await expect(detail.getByTestId("gate-heatmap")).toContainText("◆");
  await expect(detail.getByRole("img", { name: "Equity curve" })).toBeVisible();
  await expect(detail.getByTestId("gate-costs")).toContainText("NET ₹1,020");
  await expect(detail.getByTestId("gate-trades")).toContainText("GOLD");
  await expect(detail.getByTestId("gate-warnings")).toContainText("survivor-only");
  await expect(detail.getByTestId("gate-prereg")).toContainText("the reference strategy is profitable");
  // no gate-spec, so the run cannot be rebuilt as a backtest: OPEN IN F4 is disabled
  await expect(detail.getByRole("button", { name: "OPEN IN F4" })).toBeDisabled();
  expect(errors).toEqual([]);
});

// Last in this file: it releases the F&O breaker that backend/scripts/e2e_server.py seeds as tripped.
test("F5: a tripped drawdown breaker is shown in the top bar and Monitor, and release needs the typed phrase and a reason (MIS-4)", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("BREAKER TRIPPED", { exact: true })).toBeVisible(); // top-bar risk strip
  await expect(page.getByText(/F&O SLEEVE drawdown breaker tripped \(22\.00% ≥ 20%\)/)).toBeVisible(); // Monitor attention
  await page.keyboard.press("F5");
  const panel = page.getByTestId("drawdown-breakers");
  await expect(panel.getByText("TRIPPED", { exact: true })).toBeVisible();
  await panel.getByRole("button", { name: "RELEASE F&O SLEEVE BREAKER" }).click();
  const dlg = page.getByRole("dialog", { name: "RELEASE F&O SLEEVE BREAKER" });
  const go = dlg.getByRole("button", { name: "RELEASE BREAKER" });
  await dlg.getByPlaceholder("RELEASE-FNO").fill("RELEASE-FNO");
  await expect(go).toBeDisabled(); // phrase alone is not enough: a reason of >= 10 characters is required
  await dlg.getByPlaceholder(/Reason/).fill("short");
  await expect(go).toBeDisabled();
  await dlg.getByPlaceholder(/Reason/).fill("reviewed the spreads and halved size");
  await go.click();
  await expect(panel.getByText("TRIPPED", { exact: true })).toHaveCount(0);
  await expect(page.getByText("BREAKER TRIPPED", { exact: true })).toHaveCount(0);
});

test("F6: the sync chip shows failed tasks; the sync panel retries one and pauses / resumes the sync (M32.27)", async ({ page }) => {
  await page.goto("/");
  const chip = page.getByTestId("sync-chip");
  await expect(chip).toHaveAttribute("data-state", "error");
  await expect(chip).toContainText("SYNC 2 FAILED");
  await chip.click();
  const panel = page.getByTestId("sync-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("REBASES");
  const failed = page.getByRole("table", { name: "Failed sync tasks" });
  await expect(failed).toContainText("DH-905: no data");
  await failed.getByRole("button", { name: "Retry SYNCFAIL daily" }).click();
  await expect(failed).not.toContainText("SYNCFAIL");
  await expect(failed).toContainText("SYNCKEEP");

  await page.getByRole("button", { name: "PAUSE" }).click();
  await expect(chip).toHaveAttribute("data-state", "paused");
  await expect(page.getByLabel("Data sync").getByRole("button", { name: "RUN NOW" })).toBeDisabled(); // the nightly card has one too (M33.7)
  await page.getByRole("button", { name: "RESUME" }).click();
  await expect(chip).not.toHaveAttribute("data-state", "paused");

  // settings: both switches start OFF; a field change is saved as a partial update and survives a reload
  const settings = page.getByTestId("sync-settings");
  await expect(settings.getByRole("button", { name: "AUTO-SYNC OFF" })).toHaveAttribute("aria-pressed", "false");
  await expect(settings.getByRole("button", { name: "LIVE CAPTURE OFF" })).toBeVisible();
  const cap = settings.getByLabel("BACKFILLS / DAY");
  await cap.fill("7");
  await settings.getByRole("button", { name: "SAVE" }).click();
  await expect(settings.getByRole("button", { name: "SAVE" })).toBeDisabled();
  await page.reload();
  await page.keyboard.press("F6");
  await expect(page.getByTestId("sync-settings").getByLabel("BACKFILLS / DAY")).toHaveValue("7");
});

test("F6 tabs: the tab lives in the URL and survives a reload; the top-bar chips open HEALTH (M33.5)", async ({ page }) => {
  await page.goto("/?ws=F6_DATA&f6=integrity");
  await expect(page.getByTestId("data-integrity")).toBeVisible();
  await page.getByRole("tab", { name: /COMMANDS/ }).click();
  await expect(page).toHaveURL(/f6=commands/);
  await page.reload();
  await expect(page.getByTestId("commands-tab")).toBeVisible();
  await page.getByTestId("sync-chip").click();
  await expect(page.getByTestId("data-health")).toBeVisible();
  await expect(page).not.toHaveURL(/f6=/);
});

test("F6 COMMANDS: run a check and see its log and exit 0; cancel a long run (M33.6)", async ({ page }) => {
  await page.goto("/?ws=F6_DATA&f6=commands");
  await page.getByTestId("cmd-data-status").click();
  await page.getByLabel("--json").check();
  await expect(page.getByTestId("argv-preview")).toHaveText("algod data-status --json");
  await page.getByTestId("run-command").click();
  const consoleBox = page.getByTestId("run-console");
  await expect(consoleBox).toHaveAttribute("data-status", "completed", { timeout: 20_000 });
  await expect(page.getByTestId("run-exit")).toContainText("exit 0");
  await expect(page.getByTestId("run-log")).toContainText("fake algod: data-status --json");
  await expect(page.getByRole("table", { name: "Dashboard command runs" })).toContainText("data-status");

  await page.getByTestId("cmd-bars-backfill").click();
  await page.getByLabel(/--universe/).fill("nifty500-pit");
  await expect(page.getByTestId("dry-run-command")).toBeVisible();
  await page.getByTestId("run-command").click();
  await expect(consoleBox).toHaveAttribute("data-status", "running", { timeout: 20_000 });
  await expect(page.getByTestId("run-log")).toContainText("working");
  await page.getByTestId("cancel-run").click();
  await expect(consoleBox).toHaveAttribute("data-status", "cancelled", { timeout: 30_000 });
});

test("F6 COMMANDS: a risky command needs its typed name; FIX on a stale dataset opens the prefilled command (M33.6/M33.7)", async ({ page }) => {
  await page.goto("/?ws=F6_DATA&f6=commands");
  await page.getByTestId("cmd-universe-lock").click();
  await page.getByLabel(/<name>/).fill("e2e-idx");
  await expect(page.getByTestId("run-command")).toBeDisabled();
  await page.getByTestId("confirm-input").fill("universe-lock");
  await expect(page.getByTestId("run-command")).toBeEnabled();

  await page.getByRole("tab", { name: /HEALTH/ }).click();
  await page.getByTestId("fix-dhan_daily").click();
  await expect(page).toHaveURL(/f6=commands/);
  await expect(page.getByTestId("argv-preview")).toHaveText("algod data-sync --once --timeframes daily");
});
