/** M33.5: F6 is split into tabs; the tab lives in the URL (`?f6=commands`) so deep links and reloads keep it. */
export const DATA_TABS = [
  { id: "health", label: "HEALTH" },
  { id: "commands", label: "COMMANDS" },
  { id: "explore", label: "EXPLORE" },
  { id: "integrity", label: "INTEGRITY" },
] as const;
export type DataTab = (typeof DATA_TABS)[number]["id"];
export const DATA_TAB_KEY = "f6";
export const DEFAULT_DATA_TAB: DataTab = "health";

/** An unknown or missing value reads as the default tab. */
export function parseDataTab(raw: string | null | undefined): DataTab {
  return DATA_TABS.some((t) => t.id === raw) ? (raw as DataTab) : DEFAULT_DATA_TAB;
}

/** The URL with the tab set (the default tab is left out of the URL). */
export function dataTabHref(href: string, tab: DataTab): string {
  const url = new URL(href);
  if (tab === DEFAULT_DATA_TAB) url.searchParams.delete(DATA_TAB_KEY);
  else url.searchParams.set(DATA_TAB_KEY, tab);
  return url.toString();
}

/** Switch the F6 tab from anywhere (the top-bar chips): rewrite the URL, then tell `useUrlState` listeners. */
export function openDataTab(tab: DataTab): void {
  window.history.replaceState(null, "", dataTabHref(window.location.href, tab));
  window.dispatchEvent(new PopStateEvent("popstate"));
}
