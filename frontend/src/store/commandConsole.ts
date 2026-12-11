import { create } from "zustand";

/** M33.6/M33.7: what the F6 COMMANDS tab shows — the selected command or recipe, a prefill from a HEALTH shortcut, and
 *  the run in the console. Shared so HEALTH can open COMMANDS on the right command or run. */
export type Selection = { kind: "command" | "recipe"; name: string } | null;

interface CommandConsoleState {
  selection: Selection;
  prefill: Record<string, unknown> | null;
  /** Bumped on every `open`, so the form re-reads the prefill even for the same command. */
  prefillNonce: number;
  runId: string | null;
  open: (sel: NonNullable<Selection>, prefill?: Record<string, unknown>) => void;
  showRun: (id: string | null) => void;
}

export const useCommandConsole = create<CommandConsoleState>((set) => ({
  selection: null,
  prefill: null,
  prefillNonce: 0,
  runId: null,
  open: (selection, prefill) => set((s) => ({ selection, prefill: prefill ?? null, prefillNonce: s.prefillNonce + 1 })),
  showRun: (runId) => set({ runId }),
}));
