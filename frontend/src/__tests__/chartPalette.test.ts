import { describe, expect, it } from "vitest";
import css from "../styles.css?raw";
import { CHART_COLORS } from "../components/charts/chartPalette";

const root = css.slice(css.indexOf(":root {"), css.indexOf("}", css.indexOf(":root {")));
const token = (name: string) => new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`).exec(root)?.[1].toLowerCase();

describe("chart palette mirrors the CSS tokens (lightweight-charts needs literal hex, so it is copied — this stops drift)", () => {
  const pairs: [keyof typeof CHART_COLORS, string][] = [
    ["bg", "bg-canvas"], ["text", "text-muted"], ["grid", "bg-hover"], ["border", "border"],
    ["up", "pos"], ["down", "neg"], ["accent", "amber"], ["cyan", "cyan"],
  ];
  for (const [key, tok] of pairs) {
    it(`${key} = --${tok}`, () => expect(CHART_COLORS[key].toLowerCase()).toBe(token(tok)));
  }
});
