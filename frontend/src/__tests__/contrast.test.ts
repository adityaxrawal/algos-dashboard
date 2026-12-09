import { describe, expect, it } from "vitest";
import css from "../styles.css?raw";

/** Reads the real :root tokens from styles.css and checks WCAG 2.2 AA contrast (4.5:1 text) for the pairs the UI actually uses. */
const root = css.slice(css.indexOf(":root {"), css.indexOf("}", css.indexOf(":root {")));
const token = (name: string): string => {
  const m = new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`).exec(root);
  if (!m) throw new Error(`token --${name} is not a plain hex colour in :root`);
  return m[1];
};

function luminance(hex: string): number {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
export function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const SURFACES = ["bg-canvas", "bg-panel", "bg-elevated", "bg-hover"];
const TEXT = ["text-primary", "text-muted", "text-dim", "amber", "cyan", "pos", "neg", "violet"];

describe("colour tokens meet WCAG AA (4.5:1) on every surface", () => {
  for (const fg of TEXT) {
    for (const bg of SURFACES) {
      it(`--${fg} on --${bg}`, () => {
        expect(ratio(token(fg), token(bg))).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
  it("sanity: the checker itself (white on black = 21:1)", () => {
    expect(Math.round(ratio("#ffffff", "#000000"))).toBe(21);
  });
});

/** color-mix(in srgb, fg p%, bg) as the heatmap renders it (views/library/LibraryDetail.tsx). */
function mix(fg: string, bg: string, p: number): string {
  const ch = (h: string, i: number) => parseInt(h.slice(i, i + 2), 16);
  return "#" + [1, 3, 5].map((i) => Math.round(ch(fg, i) * p + ch(bg, i) * (1 - p)).toString(16).padStart(2, "0")).join("");
}

describe("M30 grid heatmap: cell text stays readable at the strongest tint", () => {
  for (const tint of ["pos", "neg"]) {
    it(`--text-primary on 55 % --${tint} over --bg-panel`, () => {
      expect(ratio(token("text-primary"), mix(token(tint), token("bg-panel"), 0.55))).toBeGreaterThanOrEqual(4.5);
    });
  }
});
