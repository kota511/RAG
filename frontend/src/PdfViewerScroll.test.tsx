import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Library, PdfTarget } from "./library";
import { clearScrolls, drawnPages, installFakes, pdf, removeFakes, scrolledPages, visible, wrapper } from "./test/pdfFake";

// Every test gets a fresh copy of the viewer module: a fresh page session (like a page reload).
// The library module is loaded again too, so the viewer and the test share one context.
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

// Each test uses its own document id: the viewer may keep loaded documents between opens.
let seq = 0;
const newId = () => `scroll-doc-${++seq}`;
const target = (over: Partial<PdfTarget> = {}): PdfTarget => ({ documentId: newId(), page: 1, quote: "", ...over });

function ui(t: PdfTarget, onClose: () => void) {
  return <LibraryContext.Provider value={LIBRARY}><PdfViewer target={t} onClose={onClose} /></LibraryContext.Provider>;
}

/** Open the viewer and wait until its pages are in the page. */
async function open(t: PdfTarget = target(), waitForPages = true) {
  const onClose = vi.fn();
  const view = render(ui(t, onClose));
  if (waitForPages) await waitFor(() => expect(wrapper(1)).not.toBeNull());
  return { ...view, onClose, show: (next: PdfTarget) => view.rerender(ui(next, onClose)) };
}

const pageBox = () => screen.getByLabelText("Page number") as HTMLInputElement;
const percent = () => screen.getByText(/^\d+%$/).textContent!;
const percentValue = () => Number(percent().replace("%", ""));

beforeEach(async () => { installFakes(); await freshModules(); });
afterEach(removeFakes);

describe("24.4 click outside closes the viewer", () => {
  /** The dark area: the outermost layer around the Close button, inside the test container (or the body, for a portal). */
  function darkArea(container: HTMLElement) {
    let el: HTMLElement = screen.getByRole("button", { name: "Close" });
    while (el.parentElement && el.parentElement !== container && el.parentElement !== document.body) el = el.parentElement;
    return el;
  }

  it("a click on the dark area closes it", async () => {
    const { onClose, container } = await open(target(), false);
    await userEvent.click(darkArea(container));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a click inside the panel does not close it (title, page, toolbar)", async () => {
    const { onClose } = await open(target(), false);
    await userEvent.click(document.getElementById("viewer-title")!);
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("a click on a page or on the page number box does not close it", async () => {
    const { onClose } = await open();
    await userEvent.click(wrapper(1)!);
    await userEvent.click(pageBox());
    expect(onClose).not.toHaveBeenCalled();
  });

  it("Escape closes it", async () => {  // guards old behaviour
    const { onClose } = await open(target(), false);
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("the Close button closes it, once", async () => {  // guards old behaviour
    const { onClose } = await open(target(), false);
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("24.5 one scroll area, pages drawn only near the screen", () => {
  it("shows every page as a stacked wrapper in the same scroll area", async () => {
    pdf.numPages = 200;
    await open(target({ page: 100 }));
    await waitFor(() => expect(document.querySelectorAll("[data-page]")).toHaveLength(200));
    expect(wrapper(1)!.parentElement).toBe(wrapper(200)!.parentElement);
    expect(wrapper(1)!.parentElement).toBe(wrapper(100)!.parentElement);
  });

  it("opening a 200-page file at page 100 draws at most 5 pages, around page 100", async () => {
    pdf.numPages = 200;
    await open(target({ page: 100 }));
    await visible({ 99: 0.3, 100: 1, 101: 0.2 });
    await waitFor(() => expect(drawnPages()).toContain(100));
    expect(drawnPages().length).toBeLessThanOrEqual(5);
    expect(drawnPages()).not.toContain(1);
    expect(drawnPages()).not.toContain(200);
  });

  it("draws the pages that come on screen and no others", async () => {
    pdf.numPages = 30;
    await open(target({ page: 15 }));
    await visible({ 14: 0.5, 15: 1 });
    await waitFor(() => expect(drawnPages()).toEqual(expect.arrayContaining([14, 15])));
    await visible({ 15: 0.4, 16: 0.9 });
    await waitFor(() => expect(drawnPages()).toContain(16));
    expect(drawnPages()).not.toContain(1);
    expect(drawnPages()).not.toContain(30);
    expect(drawnPages()).not.toContain(25);
  });

  it("cancels the drawing of a page that leaves the screen before it ends", async () => {
    pdf.manual = true;
    await open();
    await visible({ 3: 1 });
    await waitFor(() => expect(pdf.renders.filter((r) => r.page === 3)).toHaveLength(1));
    const render3 = pdf.renders.find((r) => r.page === 3)!;
    expect(render3.cancel).not.toHaveBeenCalled();
    await visible({ 3: 0 });
    await waitFor(() => expect(render3.cancel).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("cancels only the page that left, not the one still on screen", async () => {
    pdf.manual = true;
    await open();
    await visible({ 5: 0.6, 6: 0.4 });
    await waitFor(() => expect(drawnPages()).toEqual(expect.arrayContaining([5, 6])));
    await visible({ 5: 0 });
    const render5 = pdf.renders.find((r) => r.page === 5)!;
    const render6 = pdf.renders.find((r) => r.page === 6)!;
    await waitFor(() => expect(render5.cancel).toHaveBeenCalledTimes(1));
    expect(render6.cancel).not.toHaveBeenCalled();
  });

  it("does not cancel a drawing that already ended", async () => {
    await open();
    await visible({ 4: 1 });
    await waitFor(() => expect(wrapper(4)!.querySelector(".textLayer")).not.toBeNull());
    await visible({ 4: 0 });
    expect(pdf.renders.find((r) => r.page === 4)!.cancel).not.toHaveBeenCalled();
  });

  it("draws a page again when it comes back on screen after a cancel", async () => {
    pdf.manual = true;
    await open();
    await visible({ 8: 1 });
    await waitFor(() => expect(pdf.renders.filter((r) => r.page === 8)).toHaveLength(1));
    await visible({ 8: 0 });
    await waitFor(() => expect(pdf.renders[0].cancel).toHaveBeenCalled());
    await visible({ 8: 1 });
    await waitFor(() => expect(pdf.renders.filter((r) => r.page === 8)).toHaveLength(2));
  });
});

describe("24.6 opens at the target page", () => {
  it.each([[100, 200], [7, 12], [1, 3]])("scrolls page %i of %i into view", async (page, numPages) => {
    pdf.numPages = numPages;
    await open(target({ page }));
    await waitFor(() => expect(scrolledPages()).toContain(page));
    expect(scrolledPages()).not.toContain(page === 1 ? 2 : 1);
  });

  it("marks the quote on that page", async () => {
    pdf.items = () => ["alpha beta", "gamma delta", "epsilon"];  // the same words on every page
    await open(target({ page: 5, quote: "Gamma  DELTA" }));
    await visible({ 4: 0.3, 5: 1 });
    await waitFor(() => expect(wrapper(5)!.querySelectorAll(".hl")).toHaveLength(1));
    await waitFor(() => expect(wrapper(4)!.querySelector(".textLayer")).not.toBeNull());
    expect(wrapper(4)!.querySelectorAll(".hl")).toHaveLength(0);  // the quote belongs to the target page only
  });

  it("marks every text item the quote touches, and nothing when the quote is not on the page", async () => {
    pdf.items = () => ["alpha beta", "gamma delta", "epsilon"];
    const first = await open(target({ page: 2, quote: "beta gamma" }));
    await visible({ 2: 1 });
    await waitFor(() => expect(wrapper(2)!.querySelectorAll(".hl")).toHaveLength(2));
    first.unmount();
    await open(target({ page: 2, quote: "zeta omega" }));
    await visible({ 2: 1 });
    await waitFor(() => expect(drawnPages()).toContain(2));
    await waitFor(() => expect(wrapper(2)!.querySelector(".textLayer")).not.toBeNull());
    expect(wrapper(2)!.querySelectorAll(".hl")).toHaveLength(0);
  });

  it("a new target in the open viewer scrolls to its page", async () => {
    const t = target({ page: 3 });
    const view = await open(t);
    await waitFor(() => expect(scrolledPages()).toContain(3));
    clearScrolls();
    view.show({ ...t, page: 9, quote: "other" });
    await waitFor(() => expect(scrolledPages()).toContain(9));
  });
});

describe("24.7 page number box", () => {
  it("shows the page that is most on screen, with 'of N'", async () => {
    pdf.numPages = 40;
    await open(target({ page: 5 }));
    await visible({ 4: 0.2, 5: 0.8 });
    await waitFor(() => expect(pageBox().value).toBe("5"));
    expect(screen.getAllByText((_, el) => !!el && el.children.length === 0 && el.textContent!.trim() === "of 40")).not.toHaveLength(0);
    await visible({ 4: 0.9, 5: 0.1 });
    await waitFor(() => expect(pageBox().value).toBe("4"));
    await visible({ 4: 0, 5: 0 , 6: 0.5 });
    await waitFor(() => expect(pageBox().value).toBe("6"));
  });

  it("the number of pages in 'of N' follows the document", async () => {
    pdf.numPages = 7;
    await open();
    expect(screen.getAllByText((_, el) => !!el && el.children.length === 0 && el.textContent!.trim() === "of 7")).not.toHaveLength(0);
  });

  it.each([7, 1, 12])("typing %i and Enter scrolls to that page", async (page) => {
    await open(target({ page: 4 }));
    await visible({ 4: 1 });
    await waitFor(() => expect(pageBox().value).toBe("4"));
    clearScrolls();
    await userEvent.clear(pageBox());
    await userEvent.type(pageBox(), `${page}{Enter}`);
    await waitFor(() => expect(scrolledPages()).toContain(page));
  });

  it.each(["0", "13", "-3", "2.5", "abc", "7x", ""])("the input %j restores the shown page and scrolls nowhere", async (text) => {
    await open(target({ page: 4 }));
    await visible({ 4: 1 });
    await waitFor(() => expect(pageBox().value).toBe("4"));
    clearScrolls();
    await userEvent.clear(pageBox());
    if (text) await userEvent.type(pageBox(), text);
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(pageBox().value).toBe("4"));
    expect(scrolledPages()).toEqual([]);
  });

  it("restores the page that is shown now, not the first one", async () => {
    await open(target({ page: 9 }));
    await visible({ 9: 1 });
    await waitFor(() => expect(pageBox().value).toBe("9"));
    await userEvent.clear(pageBox());
    await userEvent.type(pageBox(), "99{Enter}");
    await waitFor(() => expect(pageBox().value).toBe("9"));
  });
});

describe("24.8 page buttons and keys", () => {
  async function openAt(page: number) {
    pdf.numPages = 12;
    await open(target({ page }));
    await visible({ [page]: 1 });
    await waitFor(() => expect(pageBox().value).toBe(String(page)));
    clearScrolls();
  }

  it.each([[5, 6], [8, 9]])("Next page from %i scrolls to %i", async (from, to) => {
    await openAt(from);
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(scrolledPages()).toEqual([to]);
  });

  it.each([[5, 4], [8, 7]])("Previous page from %i scrolls to %i", async (from, to) => {
    await openAt(from);
    await userEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(scrolledPages()).toEqual([to]);
  });

  it.each([
    ["{ArrowRight}", 5, 6], ["{PageDown}", 5, 6], ["{ArrowRight}", 8, 9], ["{PageDown}", 8, 9],
    ["{ArrowLeft}", 5, 4], ["{PageUp}", 5, 4], ["{ArrowLeft}", 8, 7], ["{PageUp}", 8, 7],
    ["{Home}", 5, 1], ["{Home}", 8, 1], ["{End}", 5, 12], ["{End}", 8, 12],
  ])("key %s on page %i goes to page %i", async (key, from, to) => {
    await openAt(from);
    await userEvent.keyboard(key);
    expect(scrolledPages()).toEqual([to]);
  });

  it("does not go before page 1 or after the last page", async () => {
    await openAt(1);
    await userEvent.keyboard("{ArrowLeft}{PageUp}");
    await userEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(scrolledPages()).toEqual([]);
    await visible({ 1: 0, 12: 1 });
    await waitFor(() => expect(pageBox().value).toBe("12"));
    clearScrolls();
    await userEvent.keyboard("{ArrowRight}{PageDown}");
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(scrolledPages()).toEqual([]);
  });

  it("with the focus in the number box, the keys do not change the page", async () => {
    await openAt(5);
    await userEvent.click(pageBox());
    await userEvent.keyboard("{ArrowLeft}{ArrowRight}{PageUp}{PageDown}{Home}{End}");
    expect(scrolledPages()).toEqual([]);
  });
});

describe("24.9 the loaded document is kept", () => {
  it("opening the same document again calls getDocument once", async () => {
    const t = target();
    const first = await open(t);
    first.unmount();
    await open(t);
    await waitFor(() => expect(document.querySelectorAll("[data-page]")).toHaveLength(12));
    expect(pdf.getDocumentCalls).toHaveLength(1);
  });

  it("a new target of the same document does not load it again", async () => {
    const t = target();
    const view = await open(t);
    view.show({ ...t, page: 6 });
    await waitFor(() => expect(scrolledPages()).toContain(6));
    expect(pdf.getDocumentCalls).toHaveLength(1);
  });

  it("another document is loaded on its own", async () => {
    (await open()).unmount();
    await open();
    expect(pdf.getDocumentCalls).toHaveLength(2);
  });

  it("keeps at most 2 documents: the oldest is loaded again", async () => {
    const [a, b, c] = [target(), target(), target()];
    for (const t of [a, b, c]) (await open(t)).unmount();
    expect(pdf.getDocumentCalls).toHaveLength(3);
    (await open(c)).unmount();
    (await open(b)).unmount();
    expect(pdf.getDocumentCalls).toHaveLength(3);
    (await open(a)).unmount();
    expect(pdf.getDocumentCalls).toHaveLength(4);
  });

  it("uses window.pdfjsLib when it is set and adds no script tag", async () => {
    await open();
    expect(document.querySelectorAll("script[src*='pdfjs']")).toHaveLength(0);
    expect(pdf.getDocumentCalls).toHaveLength(1);
  });
});

describe("24.10 focus rules", () => {
  function Harness() {
    const [shown, setShown] = useState(false);
    return (
      <LibraryContext.Provider value={LIBRARY}>
        <button type="button" onClick={() => setShown(true)}>Open it</button>
        {shown && <PdfViewer target={{ documentId: "focus-doc", page: 1, quote: "" }} onClose={() => setShown(false)} />}
      </LibraryContext.Provider>
    );
  }
  const dialog = () => screen.getByRole("dialog");

  it("moves the focus into the viewer on open", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Open it" }));
    expect(dialog().contains(document.activeElement)).toBe(true);
  });

  it("keeps Tab and Shift+Tab inside the viewer", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Open it" }));
    for (let i = 0; i < 15; i++) {
      await userEvent.tab();
      expect(dialog().contains(document.activeElement), `Tab ${i + 1}`).toBe(true);
    }
    for (let i = 0; i < 15; i++) {
      await userEvent.tab({ shift: true });
      expect(dialog().contains(document.activeElement), `Shift+Tab ${i + 1}`).toBe(true);
    }
  });

  it.each(["Escape", "Close button"])("returns the focus to the opener on close (%s)", async (how) => {
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open it" });
    await userEvent.click(opener);
    if (how === "Escape") await userEvent.keyboard("{Escape}");
    else await userEvent.click(within(dialog()).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });
});

describe("24.33 text layer", () => {
  it("each drawn page has a text layer with one span per text item", async () => {
    pdf.items = (n) => Array.from({ length: n + 1 }, (_, i) => `T${n}-${i}`);
    await open();
    await visible({ 3: 0.6, 4: 0.4 });
    for (const page of [3, 4]) {
      await waitFor(() => expect(wrapper(page)!.querySelectorAll(".textLayer span")).toHaveLength(page + 1));
      const layer = wrapper(page)!.querySelector(".textLayer")!;
      expect([...layer.querySelectorAll("span")].map((s) => s.textContent)).toEqual(pdf.items(page));
    }
  });

  it("a page with no text items has no spans", async () => {
    pdf.items = (n) => (n === 7 ? [] : ["some text"]);
    await open();
    await visible({ 7: 1, 8: 0.5 });
    await waitFor(() => expect(wrapper(8)!.querySelectorAll(".textLayer span")).toHaveLength(1));
    expect(wrapper(7)!.querySelectorAll(".textLayer span")).toHaveLength(0);
  });

  it("the text layer sits inside the page wrapper, not in another page", async () => {
    pdf.items = (n) => [`only-on-${n}`];
    await open();
    await visible({ 2: 1, 3: 0.2 });
    await waitFor(() => expect(wrapper(3)!.querySelector(".textLayer")).not.toBeNull());
    expect(wrapper(2)!.textContent).toContain("only-on-2");
    expect(wrapper(2)!.textContent).not.toContain("only-on-3");
    expect(document.querySelectorAll(".textLayer")).toHaveLength(2);
  });

  it("zoom does not double the spans", async () => {
    pdf.items = () => ["one", "two", "three"];
    await open();
    await visible({ 2: 1 });
    await waitFor(() => expect(wrapper(2)!.querySelectorAll(".textLayer span")).toHaveLength(3));
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await waitFor(() => expect(percentValue()).toBeGreaterThan(100));
    await new Promise((r) => setTimeout(r, 50));
    expect(wrapper(2)!.querySelectorAll(".textLayer span")).toHaveLength(3);
  });
});

describe("24.34 zoom percent", () => {
  it("starts at 100%, grows with Zoom in and shrinks with Zoom out", async () => {
    await open();
    expect(percent()).toBe("100%");
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    const bigger = percentValue();
    expect(bigger).toBeGreaterThan(100);
    await userEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    await userEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(percentValue()).toBeLessThan(100);
    expect(percentValue()).toBeLessThan(bigger);
  });

  it("stays the same when another citation opens in the same viewer", async () => {
    const t = target({ page: 2 });
    const view = await open(t);
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    const zoomed = percent();
    expect(zoomed).not.toBe("100%");
    view.show({ ...t, page: 6, quote: "another" });
    await waitFor(() => expect(scrolledPages()).toContain(6));
    expect(percent()).toBe(zoomed);
    view.show({ documentId: newId(), page: 3, quote: "" });
    await waitFor(() => expect(wrapper(1)).not.toBeNull());
    expect(percent()).toBe(zoomed);
  });

  it("stays the same after the viewer is closed and opened again with another citation", async () => {
    const first = await open();
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    const zoomed = percent();
    expect(zoomed).not.toBe("100%");
    first.unmount();  // the parent stops rendering the viewer
    const same = await open(target({ page: 4, quote: "again" }));
    expect(percent()).toBe(zoomed);
    same.unmount();
    await open(target());  // another document
    expect(percent()).toBe(zoomed);
  });

  it("stays the same after two Zoom in clicks, close and open again", async () => {
    const t = target();
    const first = await open(t);
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    const zoomed = percent();
    expect(percentValue()).toBeGreaterThan(125);
    first.unmount();
    const second = await open({ ...t, page: 5 });
    expect(percent()).toBe(zoomed);
    second.unmount();
    await open(target());
    expect(percent()).toBe(zoomed);
  });

  it("a page reload (a fresh module) starts at 100% again", async () => {
    const first = await open();
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(percent()).not.toBe("100%");
    first.unmount();
    await freshModules();
    await open();
    expect(percent()).toBe("100%");
  });

  it("Ctrl + wheel zooms in (wheel up) and out (wheel down) and is not left to scroll", async () => {
    await open();
    const page = wrapper(1)!;
    const start = percentValue();
    expect(fireEvent.wheel(page, { ctrlKey: true, deltaY: -100 })).toBe(false);  // false = default prevented
    const zoomedIn = percentValue();
    expect(zoomedIn).toBeGreaterThan(start);
    expect(fireEvent.wheel(page, { ctrlKey: true, deltaY: 100 })).toBe(false);
    expect(percentValue()).toBeLessThan(zoomedIn);
    fireEvent.wheel(page, { ctrlKey: true, deltaY: 100 });
    expect(percentValue()).toBeLessThan(start);
  });

  it("a wheel without Ctrl scrolls as usual and does not zoom", async () => {
    await open();
    const before = percent();
    expect(fireEvent.wheel(wrapper(1)!, { deltaY: -100 })).toBe(true);
    expect(fireEvent.wheel(wrapper(1)!, { deltaY: 100 })).toBe(true);
    expect(percent()).toBe(before);
  });
});

describe("24.35 the file does not load", () => {
  const tryAgain = () => screen.queryByRole("button", { name: "Try again" });

  it("shows the error and a Try again button that loads it again", async () => {
    pdf.failures = [new Error("The disk is on fire")];
    render(ui(target(), vi.fn()));
    expect(await screen.findByText(/The disk is on fire/)).toBeInTheDocument();
    expect(tryAgain()).not.toBeNull();
    expect(pdf.getDocumentCalls).toHaveLength(1);
    expect(wrapper(1)).toBeNull();
    await userEvent.click(tryAgain()!);
    await waitFor(() => expect(wrapper(1)).not.toBeNull());
    expect(pdf.getDocumentCalls).toHaveLength(2);
    expect(screen.queryByText(/The disk is on fire/)).toBeNull();
    expect(tryAgain()).toBeNull();
  });

  it("if it fails again, shows the new error and the button again", async () => {
    pdf.failures = [new Error("first failure"), new Error("second failure")];
    render(ui(target(), vi.fn()));
    await screen.findByText(/first failure/);
    await userEvent.click(tryAgain()!);
    expect(await screen.findByText(/second failure/)).toBeInTheDocument();
    expect(tryAgain()).not.toBeNull();
    await userEvent.click(tryAgain()!);
    await waitFor(() => expect(wrapper(1)).not.toBeNull());
    expect(pdf.getDocumentCalls).toHaveLength(3);
  });

  it("a failed load is not kept: opening the document again loads it again", async () => {
    const t = target();
    pdf.failures = [new Error("no network")];
    const first = render(ui(t, vi.fn()));
    await screen.findByText(/no network/);
    first.unmount();
    render(ui(t, vi.fn()));
    await waitFor(() => expect(wrapper(1)).not.toBeNull());
    expect(pdf.getDocumentCalls).toHaveLength(2);
  });

  it("shows no Try again button when the file loads", async () => {
    await open();
    expect(tryAgain()).toBeNull();
  });
});

/** Collects every error the page would show as a crash: console.error, window errors, unhandled rejections. */
function watchErrors() {
  const seen: string[] = [];
  const spy = vi.spyOn(console, "error").mockImplementation((...args) => { seen.push(`console.error: ${args.map(String).join(" ")}`); });
  const onError = (event: ErrorEvent) => { event.preventDefault(); seen.push(`error: ${event.message}`); };
  const onRejection = (reason: unknown) => { seen.push(`unhandled rejection: ${String(reason)}`); };
  window.addEventListener("error", onError);
  process.on("unhandledRejection", onRejection);
  return {
    seen,
    /** Lets late promises and timers run, so a late error has a chance to show. */
    async flush() { for (let i = 0; i < 5; i++) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)); }); },
    stop() {
      window.removeEventListener("error", onError);
      process.off("unhandledRejection", onRejection);
      spy.mockRestore();
    },
  };
}

describe("24.52 no error when drawn pages meet another document or a failed draw", () => {
  it("another document after pages were drawn: no error, and the new document's pages show", async () => {
    const view = await open();
    await visible({ 1: 1, 2: 0.5 });
    await waitFor(() => expect(drawnPages()).toEqual(expect.arrayContaining([1, 2])));
    const watch = watchErrors();
    try {
      const calls = pdf.getDocumentCalls.length;
      view.show(target());
      await waitFor(() => expect(pdf.getDocumentCalls.length).toBe(calls + 1));
      await waitFor(() => expect(wrapper(1)).not.toBeNull());
      await visible({ 1: 1 });
      await waitFor(() => expect(wrapper(1)!.querySelector("canvas")).not.toBeNull());
      await watch.flush();
      expect(watch.seen).toEqual([]);
      expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    } finally { watch.stop(); }
  });

  it("another document while a page is still being drawn: the late draw ends with no error", async () => {
    pdf.manual = true;
    const view = await open();
    await visible({ 1: 1, 2: 0.5 });
    await waitFor(() => expect(drawnPages()).toEqual(expect.arrayContaining([1, 2])));
    const watch = watchErrors();
    try {
      view.show(target());
      await waitFor(() => expect(wrapper(1)).not.toBeNull());
      for (const render of pdf.renders) render.resolve();  // the old draws end late
      await watch.flush();
      expect(watch.seen).toEqual([]);
      expect(wrapper(1)).not.toBeNull();
    } finally { watch.stop(); }
  });

  it("two changes of document in a row: no error", async () => {
    const view = await open();
    await visible({ 1: 1, 2: 0.5 });
    await waitFor(() => expect(drawnPages()).toEqual(expect.arrayContaining([1, 2])));
    const watch = watchErrors();
    try {
      view.show(target());
      view.show(target());
      await waitFor(() => expect(wrapper(1)).not.toBeNull());
      await watch.flush();
      expect(watch.seen).toEqual([]);
    } finally { watch.stop(); }
  });

  it("a page draw that fails after pages were drawn shows the Try again state and throws nothing", async () => {
    await open();
    await visible({ 1: 1, 2: 0.5 });
    await waitFor(() => expect(drawnPages()).toEqual(expect.arrayContaining([1, 2])));
    const watch = watchErrors();
    try {
      pdf.renderFailures = [new Error("The page broke")];
      await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));  // draws the pages again
      expect(await screen.findByText(/The page broke/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
      await watch.flush();
      expect(watch.seen).toEqual([]);
    } finally { watch.stop(); }
  });

  it("the Try again button after a failed draw loads the file again and shows the pages (guard of 24.35)", async () => {
    await open();
    await visible({ 1: 1 });
    await waitFor(() => expect(drawnPages()).toContain(1));
    pdf.renderFailures = [new Error("The page broke")];
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(wrapper(1)).not.toBeNull());
    expect(screen.queryByText(/The page broke/)).toBeNull();
  });
});

describe("24.53 the page box keeps its page when it is one of the most visible", () => {
  const FIVE = () => { pdf.numPages = 5; };
  const scrollArea = () => wrapper(1)!.parentElement!.parentElement!;

  it.each([
    ["the End key", async () => { await userEvent.keyboard("{End}"); }],
    ["the page box and Enter", async () => { await userEvent.clear(pageBox()); await userEvent.type(pageBox(), "5{Enter}"); }],
  ])("after a jump to page 5 with %s, pages 3, 4 and 5 fully on screen keep the box at 5", async (_name, jump) => {
    FIVE();
    await open();
    await jump();
    await waitFor(() => expect(pageBox().value).toBe("5"));
    await visible({ 3: 1, 4: 1, 5: 1 });
    fireEvent.scroll(scrollArea());
    expect(pageBox().value).toBe("5");
  });

  it("a citation of page 5 does the same", async () => {
    FIVE();
    await open(target({ page: 5 }));
    await visible({ 3: 1, 4: 1, 5: 1 });
    fireEvent.scroll(scrollArea());
    expect(pageBox().value).toBe("5");
  });

  it("the box page in the middle of the tied pages is kept as well (page 4 of 3, 4, 5)", async () => {
    FIVE();
    await open(target({ page: 4 }));
    await visible({ 3: 1, 4: 1, 5: 1 });
    fireEvent.scroll(scrollArea());
    expect(pageBox().value).toBe("4");
  });

  it("when the box page is not among the most visible pages, the lowest of the best wins (old rule)", async () => {
    FIVE();
    await open(target({ page: 1 }));
    await visible({ 3: 1, 4: 1, 5: 1 });
    fireEvent.scroll(scrollArea());
    expect(pageBox().value).toBe("3");
  });

  it("a box page that is on screen but less visible than another page gives way to the best one", async () => {
    FIVE();
    await open(target({ page: 5 }));
    await visible({ 3: 1, 4: 0.8, 5: 0.5 });
    fireEvent.scroll(scrollArea());
    expect(pageBox().value).toBe("3");
  });

  it("a clear winner is still shown (guard)", async () => {
    FIVE();
    await open(target({ page: 5 }));
    await visible({ 4: 0.9, 5: 0.1 });
    await waitFor(() => expect(pageBox().value).toBe("4"));
  });
});
