import { describe, expect, it } from "vitest";
import { decCmp, decSign, sumDec } from "../decimal";
import { fmtDec } from "../decimalFormat";

describe("sumDec (money is never float)", () => {
  it("is exact where float addition is not", () => {
    expect(0.1 + 0.2).not.toBe(0.3); // the bug this helper exists to avoid
    expect(sumDec(["0.1", "0.2"])).toBe("0.3");
    expect(sumDec(["1234567.89", "-0.01", "0.02"])).toBe("1234567.9");
  });
  it("ignores null/undefined/garbage and returns 0 for empty", () => {
    expect(sumDec([null, undefined, "abc", "5"])).toBe("5");
    expect(sumDec([])).toBe("0");
  });
  it("accepts exponent notation emitted by Python's Decimal", () => {
    expect(sumDec(["1E+3", "2.5E-1"])).toBe("1000.25");
  });
  it("keeps sign and trims trailing zeros", () => {
    expect(sumDec(["-10.50", "0.50"])).toBe("-10");
    expect(sumDec(["-0.5", "0.5"])).toBe("0");
  });
});

describe("decSign / decCmp", () => {
  it("signs", () => {
    expect(decSign("-0.0001")).toBe(-1);
    expect(decSign("0.00")).toBe(0);
    expect(decSign("12")).toBe(1);
    expect(decSign(null)).toBeNull();
    expect(decSign("x")).toBeNull();
  });
  it("compares", () => {
    expect(decCmp("10.5", "10.49")).toBe(1);
    expect(decCmp("-1", "1")).toBe(-1);
    expect(decCmp("2.0", "2")).toBe(0);
  });
});

describe("fmtDec", () => {
  it("groups in Indian lakh/crore style without going through float", () => {
    expect(fmtDec("1234567.891", { dp: 2 })).toBe("12,34,567.89");
    expect(fmtDec("100", { dp: 0 })).toBe("100");
    expect(fmtDec("99999999999999999.5", { dp: 1 })).toBe("99,99,99,99,99,99,99,999.5");
  });
  it("rounds half away from zero on the decimal string", () => {
    expect(fmtDec("2.345", { dp: 2 })).toBe("2.35");
    expect(fmtDec("-2.345", { dp: 2 })).toBe("-2.35");
  });
  it("prefixes explicit sign and currency", () => {
    expect(fmtDec("5", { dp: 0, sign: true })).toBe("+5");
    expect(fmtDec("0", { dp: 0, sign: true })).toBe("0");
    expect(fmtDec("-1500", { dp: 0, inr: true })).toBe("-₹1,500");
  });
  it("renders a dash for missing values", () => {
    expect(fmtDec(null)).toBe("—");
    expect(fmtDec("nope")).toBe("—");
  });
});
