import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Library, PdfTarget } from "./library";
import { installFakes, pdf, removeFakes, visible, wrapper } from "./test/pdfFake";

// Guards of the PDF viewer (SPEC 24.4, 24.7, 24.8, 24.34): each test fails when its guard is removed.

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
const target = (over: Partial<PdfTarget> = {}): PdfTarget => ({ documentId: `guard-doc-${++seq}`, page: 1, quote: "", ...over });

/** Open the viewer and wait until its pages are in the page. */
async function open(t: PdfTarget = target()) {
  const onClose = vi.fn();
  const view = render(<LibraryContext.Provider value={LIBRARY}><PdfViewer target={t} onClose={onClose} /></LibraryContext.Provider>);
  await waitFor(() => expect(wrapper(1)).not.toBeNull());
  return { ...view, onClose };
}

/** The dark area: the outermost layer around the Close button. */
function darkArea(container: HTMLElement) {
  let el: HTMLElement = screen.getByRole("button", { name: "Close" });
  while (el.parentElement && el.parentElement !== container && el.parentElement !== document.body) el = el.parentElement;
  return el;
}

const pageBox = () => screen.getByLabelText("Page number") as HTMLInputElement;
const percent = () => screen.getByText(/^\d+%$/).textContent!;
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

beforeEach(async () => { installFakes(); await freshModules(); });
afterEach(removeFakes);

describe("24.4 a click closes the viewer only when it starts and ends on the dark area", () => {
  it("pressing on the dark area and letting go on the panel keeps it open", async () => {
    const { onClose, container } = await open();
    fireEvent.mouseDown(darkArea(container));
    fireEvent.mouseUp(document.getElementById("viewer-title")!);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("pressing on the panel (for example to select text) and letting go on the dark area keeps it open", async () => {
    const { onClose, container } = await open();
    fireEvent.mouseDown(document.getElementById("viewer-title")!);
    fireEvent.mouseUp(darkArea(container));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("pressing and letting go on the dark area still closes it (guard)", async () => {
    const { onClose, container } = await open();
    fireEvent.mouseDown(darkArea(container));
    fireEvent.mouseUp(darkArea(container));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("a PDF cannot run code from its fonts", () => {
  it("opens the document with isEvalSupported set to false", async () => {
    await open();
    expect(pdf.getDocumentCalls).toHaveLength(1);
    expect(pdf.getDocumentCalls[0]).toMatchObject({ isEvalSupported: false });
  });
});

describe("24.34 zoom has limits", () => {
  it("Zoom in stops at 300%", async () => {
    await open();
    for (let i = 0; i < 12; i++) if (!button("Zoom in").disabled) await userEvent.click(button("Zoom in"));
    expect(percent()).toBe("300%");
    expect(button("Zoom in")).toBeDisabled();
  });

  it("Zoom out stops at 50%", async () => {
    await open();
    for (let i = 0; i < 12; i++) if (!button("Zoom out").disabled) await userEvent.click(button("Zoom out"));
    expect(percent()).toBe("50%");
    expect(button("Zoom out")).toBeDisabled();
  });

  it("Ctrl + wheel stops at the same limits", async () => {
    await open();
    const area = wrapper(1)!.closest(".overflow-auto") as HTMLElement;
    act(() => { area.dispatchEvent(new WheelEvent("wheel", { ctrlKey: true, deltaY: -5000, cancelable: true })); });
    expect(percent()).toBe("300%");
    act(() => { area.dispatchEvent(new WheelEvent("wheel", { ctrlKey: true, deltaY: 5000, cancelable: true })); });
    expect(percent()).toBe("50%");
  });
});

describe("24.8 the page buttons are off at the ends", () => {
  it("Previous page is off on page 1 and Next page is on", async () => {
    await open();
    await visible({ 1: 1 });
    await waitFor(() => expect(pageBox().value).toBe("1"));
    expect(button("Previous page")).toBeDisabled();
    expect(button("Next page")).toBeEnabled();
  });

  it("Next page is off on the last page and Previous page is on", async () => {
    await open();
    await visible({ 1: 0, 12: 1 });
    await waitFor(() => expect(pageBox().value).toBe("12"));
    expect(button("Next page")).toBeDisabled();
    expect(button("Previous page")).toBeEnabled();
  });

  it("both are on in the middle", async () => {
    await open(target({ page: 5 }));
    await visible({ 5: 1 });
    await waitFor(() => expect(pageBox().value).toBe("5"));
    expect(button("Previous page")).toBeEnabled();
    expect(button("Next page")).toBeEnabled();
  });
});

describe("24.7 the page number box", () => {
  it("shows the shown page again when the user leaves the box with wrong text", async () => {
    await open(target({ page: 4 }));
    await visible({ 4: 1 });
    await waitFor(() => expect(pageBox().value).toBe("4"));
    await userEvent.clear(pageBox());
    await userEvent.type(pageBox(), "wrong");
    expect(pageBox().value).toBe("wrong");
    await userEvent.click(document.body);
    expect(pageBox()).not.toHaveFocus();
    expect(pageBox().value).toBe("4");
  });
});

describe("24.5 a late draw of a page that left the screen is dropped", () => {
  it("a page that left and came back is not given the text layer of the old draw", async () => {
    // Catch the viewer's observer, so that the leave and the return can be reported in the same moment as the end of the old draw.
    const Fake = globalThis.IntersectionObserver as unknown as new (cb: (entries: unknown[], o: unknown) => void) => { watched: Set<Element> };
    const seen: { callback: (entries: unknown[], o: unknown) => void }[] = [];
    vi.stubGlobal("IntersectionObserver", class extends Fake {
      constructor(callback: (entries: unknown[], o: unknown) => void) { super(callback); seen.push({ callback }); }
    });
    pdf.manual = true;
    await open();
    await visible({ 3: 1 });
    await waitFor(() => expect(pdf.renders.filter((r) => r.page === 3)).toHaveLength(1));
    const entry = (isIntersecting: boolean) => [{ target: wrapper(3), isIntersecting, intersectionRatio: isIntersecting ? 1 : 0 }];
    act(() => {
      pdf.renders[0].resolve();  // the old draw is at its last step ...
      seen[0].callback(entry(false), null);  // ... but the page leaves ...
      seen[0].callback(entry(true), null);  // ... and comes back, with a new draw
    });
    await waitFor(() => expect(pdf.renders.filter((r) => r.page === 3)).toHaveLength(2));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });
    expect(wrapper(3)!.querySelector(".textLayer")).toBeNull();
  });
  it("a page that left and came back before its first draw got the page is drawn once, not twice", async () => {
    const Fake = globalThis.IntersectionObserver as unknown as new (cb: (entries: unknown[], o: unknown) => void) => { watched: Set<Element> };
    const seen: { callback: (entries: unknown[], o: unknown) => void }[] = [];
    vi.stubGlobal("IntersectionObserver", class extends Fake {
      constructor(callback: (entries: unknown[], o: unknown) => void) { super(callback); seen.push({ callback }); }
    });
    await open();
    await visible({ 3: 0 });  // the page is known to the viewer, but not on screen
    const entry = (isIntersecting: boolean) => [{ target: wrapper(3), isIntersecting, intersectionRatio: isIntersecting ? 1 : 0 }];
    act(() => {
      seen[0].callback(entry(true), null);  // a draw starts and waits for the page ...
      seen[0].callback(entry(false), null);  // ... the page leaves ...
      seen[0].callback(entry(true), null);  // ... and comes back, with a new draw
    });
    await waitFor(() => expect(wrapper(3)!.querySelector(".textLayer")).not.toBeNull());
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });
    expect(pdf.renders.filter((r) => r.page === 3)).toHaveLength(1);
  });
});
