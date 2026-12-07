import { MODES, type Mode, type ModeId } from "./navConfig";
import type { WorkspaceId } from "./types/terminal";
import { WORKSPACES } from "./workspaces";

export function modeOf(ws: WorkspaceId): Mode {
  return MODES.find((m) => m.screens.includes(ws)) ?? MODES[0];
}

export function screensOf(mode: ModeId): WorkspaceId[] {
  return MODES.find((m) => m.id === mode)?.screens ?? [];
}

export function fkeyOf(ws: WorkspaceId): string {
  return WORKSPACES.find((w) => w.id === ws)?.fkey ?? "";
}

/** F1..F12 and ` → the workspace they have always opened. */
export function keyToWorkspace(key: string): WorkspaceId | null {
  return WORKSPACES.find((w) => w.fkey === key)?.id ?? null;
}

/** `?ws=F5_BLOTTER` → that workspace (a shareable deep link); anything else → null (the app then opens on Monitor). */
export function workspaceFromSearch(search: string): WorkspaceId | null {
  const v = new URLSearchParams(search).get("ws");
  return WORKSPACES.find((w) => w.id === v)?.id ?? null;
}

/** The query string with `ws` set to the workspace (removed for the default Monitor landing), other filters untouched. */
export function searchWithWorkspace(search: string, ws: WorkspaceId): string {
  const params = new URLSearchParams(search);
  params.delete("ws");
  if (ws !== "MONITOR") params.set("ws", ws);
  const q = params.toString();
  return q ? `?${q}` : "";
}
