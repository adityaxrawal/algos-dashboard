export type Density = "comfortable" | "compact";
export const DENSITY_KEY = "algod.density";

interface StorageLike {
  getItem(k: string): string | null;
  setItem(k: string, v: string): void;
}

export function parseDensity(raw: unknown): Density {
  return raw === "compact" ? "compact" : "comfortable";
}

export function nextDensity(d: Density): Density {
  return d === "compact" ? "comfortable" : "compact";
}

const defaultStorage = (): StorageLike | null => {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
};

export function loadDensity(storage: StorageLike | null = defaultStorage()): Density {
  try {
    return parseDensity(storage?.getItem(DENSITY_KEY));
  } catch {
    return "comfortable";
  }
}

export function saveDensity(d: Density, storage: StorageLike | null = defaultStorage()): void {
  try {
    storage?.setItem(DENSITY_KEY, d);
  } catch {
    // storage blocked: the choice just lasts for this session
  }
}
