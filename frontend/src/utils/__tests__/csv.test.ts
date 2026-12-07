import { describe, expect, it, vi } from "vitest";
import { downloadCsv } from "../csv";

describe("downloadCsv", () => {
  it("does nothing for empty rows", () => {
    const spy = vi.spyOn(URL, "createObjectURL");
    downloadCsv("empty.csv", []);
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  it("escapes quotes, commas, newlines, nulls, and objects", async () => {
    let capturedBlob: Blob | null = null;
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    const origDoc = globalThis.document;
    const click = vi.fn();
    const anchor = { href: "", download: "", click };

    URL.createObjectURL = vi.fn((blob: Blob) => {
      capturedBlob = blob;
      return "blob:test";
    });
    URL.revokeObjectURL = vi.fn();
    globalThis.document = { createElement: vi.fn(() => anchor) } as unknown as Document;

    try {
      downloadCsv("test.csv", [
        { a: 'hello "world"', b: "x,y", c: "line1\nline2", d: null, e: { k: 1 } },
      ]);
      expect(anchor.download).toBe("test.csv");
      expect(click).toHaveBeenCalledTimes(1);
      expect(capturedBlob).not.toBeNull();
      const text = await capturedBlob!.text();
      expect(text).toBe('a,b,c,d,e\n"hello ""world""","x,y","line1\nline2",,"{""k"":1}"');
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
      globalThis.document = origDoc;
    }
  });
});
