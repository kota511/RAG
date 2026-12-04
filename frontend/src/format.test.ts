import { describe, expect, it } from "vitest";
import { inDays, parseAnswer, typeLabel } from "./format";
import { quoteItems } from "./components/PdfViewer";
import type { DocumentSummary } from "./types";

describe("parseAnswer", () => {
  it("makes paragraphs, bullet lists, numbered lists and bold", () => {
    expect(parseAnswer("Intro with **a term**\n\n- one\n- two\n\n3. three\n4. four")).toEqual([
      { kind: "p", parts: [{ text: "Intro with ", bold: false }, { text: "a term", bold: true }] },
      { kind: "ul", start: 1, items: [[{ text: "one", bold: false }], [{ text: "two", bold: false }]] },
      { kind: "ol", start: 3, items: [[{ text: "three", bold: false }], [{ text: "four", bold: false }]] },
    ]);
  });

  it("keeps HTML from the model as plain text", () => {
    expect(parseAnswer("<img src=x onerror=alert(1)>")).toEqual([
      { kind: "p", parts: [{ text: "<img src=x onerror=alert(1)>", bold: false }] },
    ]);
  });
});

describe("typeLabel", () => {
  const doc = (filename: string, content_type: string): DocumentSummary =>
    ({ document_id: "d", filename, content_type, size_bytes: 0, character_count: 0, chunk_count: 0, topics: [], has_file: false });

  it("names each kind of source", () => {
    expect(typeLabel(doc("book.pdf", "application/pdf"))).toBe("PDF");
    expect(typeLabel(doc("https://youtu.be/abc", "text/plain"))).toBe("YouTube");
    expect(typeLabel(doc("https://en.wikipedia.org/wiki/X", "text/html"))).toBe("Web");
    expect(typeLabel(doc("notes.txt", "text/plain"))).toBe("Text");
  });
});

describe("inDays", () => {
  it("says within a day or the number of days", () => {
    const now = Date.parse("2026-12-03T12:00:00Z");
    expect(inDays("2026-12-04T06:00:00Z", now)).toBe("within a day");
    expect(inDays("2026-12-06T12:00:00Z", now)).toBe("in 3 days");
  });
});

describe("quoteItems", () => {
  it("finds the PDF text pieces that hold a quote, ignoring spaces and case", () => {
    const items = [{ str: "Plants make" }, { str: " Oxy" }, { str: "gen from" }, { str: " water." }];
    expect(quoteItems("make oxygen", items)).toEqual([0, 1, 2]);
    expect(quoteItems("not on this page", items)).toEqual([]);
  });
});
