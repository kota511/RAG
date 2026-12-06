import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Library, PdfTarget } from "./library";
import { installFakes, removeFakes, wrapper } from "./test/pdfFake";

// 24.59 a zoom change keeps the reading place: the scroll offsets of the page area
// are multiplied by new zoom / old zoom.

let PdfViewer: typeof import("./components/PdfViewer").PdfViewer;
let LibraryContext: typeof import("./library").LibraryContext;
async function freshModules() {
  vi.resetModules();
  ({ PdfViewer } = await import("./components/PdfViewer"));
  ({ LibraryContext } = await import("./library"));
}

const LIBRARY: Library = {
  documents: [], progress: [], dueCount: null,
  reload: async () => undefined, loadProgress: async () => {}, openPdf: () => {},
};

let seq = 0;
const target = (): PdfTarget => ({ documentId: `zoom-place-doc-${++seq}`, page: 1, quote: "" });

async function open() {
  render(<LibraryContext.Provider value={LIBRARY}><PdfViewer target={target()} onClose={vi.fn()} /></LibraryContext.Provider>);
  await waitFor(() => expect(wrapper(1)).not.toBeNull());
}

/** The page area: the scrolling element that holds the page stack. */
const scrollArea = () => wrapper(1)!.parentElement!.parentElement!;
const percentValue = () => Number(screen.getByText(/^\d+%$/).textContent!.replace("%", ""));
const setScroll = (top: number, left: number) => { scrollArea().scrollTop = top; scrollArea().scrollLeft = left; };
const click = (name: "Zoom in" | "Zoom out") => userEvent.click(screen.getByRole("button", { name }));

/**
 * The zoom is only shown as a rounded percent, so the expected offset has the rounding of both
 * percents as extra room (never more than a few px for these offsets), plus the 1 px that is allowed.
 */
async function expectKept(top: number, left: number, before: number) {
  const after = percentValue();
  const ratio = after / before;
  const room = (offset: number) => 1 + offset * (0.5 / before + 0.5 / after);
  await waitFor(() => {
    expect(Math.abs(scrollArea().scrollTop - top * ratio)).toBeLessThanOrEqual(room(top));
    expect(Math.abs(scrollArea().scrollLeft - left * ratio)).toBeLessThanOrEqual(room(left));
  });
}

beforeEach(async () => { installFakes(); await freshModules(); });
afterEach(removeFakes);

describe("24.59 the PDF zoom keeps the reading place", () => {
  it("the page area holds scroll offsets in this test set-up", async () => {  // guards the test set-up
    await open();
    setScroll(321, 45);
    expect(scrollArea().scrollTop).toBe(321);
    expect(scrollArea().scrollLeft).toBe(45);
  });

  it.each([[600, 100], [240, 0], [180, 60]])("Zoom in multiplies the offsets (top %i, left %i)", async (top, left) => {
    await open();
    setScroll(top, left);
    const before = percentValue();
    await click("Zoom in");
    expect(percentValue()).toBeGreaterThan(before);
    await expectKept(top, left, before);
  });

  it.each([[600, 100], [240, 80]])("Zoom out multiplies the offsets (top %i, left %i)", async (top, left) => {
    await open();
    setScroll(top, left);
    const before = percentValue();
    await click("Zoom out");
    expect(percentValue()).toBeLessThan(before);
    await expectKept(top, left, before);
  });

  it("two Zoom in steps in a row keep the place each time, and Zoom out after them too", async () => {
    await open();
    setScroll(400, 90);
    let before = percentValue();
    await click("Zoom in");
    await expectKept(400, 90, before);
    const top1 = scrollArea().scrollTop;
    const left1 = scrollArea().scrollLeft;
    before = percentValue();
    await click("Zoom in");
    await expectKept(top1, left1, before);
    const top2 = scrollArea().scrollTop;
    const left2 = scrollArea().scrollLeft;
    before = percentValue();
    await click("Zoom out");
    await expectKept(top2, left2, before);
  });

  it.each([[-100, 500, 60], [-60, 300, 0], [100, 450, 80]])("Ctrl + wheel (deltaY %i) keeps the place (top %i, left %i)", async (deltaY, top, left) => {
    await open();
    setScroll(top, left);
    const before = percentValue();
    fireEvent.wheel(wrapper(1)!, { ctrlKey: true, deltaY });
    expect(percentValue()).not.toBe(before);
    await expectKept(top, left, before);
  });
});
