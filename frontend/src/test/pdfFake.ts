// Fakes for the PDF viewer tests: PDF.js (window.pdfjsLib) and the browser parts jsdom does not have.
// PDF.js and the browser are outside the part under test; the viewer component is the part.
import { act, cleanup, waitFor } from "@testing-library/react";
import { expect, vi } from "vitest";

export interface FakeRender {
  page: number;
  scale: number;
  cancel: ReturnType<typeof vi.fn>;
  resolve: () => void;
}

/** What the next documents look like. `reset()` gives the defaults back. */
export const pdf = {
  numPages: 12,
  /** The text items of a page. */
  items: (n: number): string[] => [`Page ${n} first`, `Page ${n} second`],
  /** When true, a render ends only when the test calls `resolve()`. */
  manual: false,
  /** Errors for the next getDocument calls, one each, in order. */
  failures: [] as Error[],
  /** Errors for the next render() calls, one each, in order: that page draw fails. */
  renderFailures: [] as Error[],
  getDocumentCalls: [] as unknown[],
  renders: [] as FakeRender[],
  reset() {
    this.numPages = 12;
    this.items = (n) => [`Page ${n} first`, `Page ${n} second`];
    this.manual = false;
    this.failures = [];
    this.renderFailures = [];
    this.getDocumentCalls = [];
    this.renders = [];
  },
};

/** Pages that had at least one render() call. */
export const drawnPages = () => [...new Set(pdf.renders.map((r) => r.page))];

function fakePage(n: number) {
  return {
    getViewport: ({ scale }: { scale: number }) => ({
      width: 600 * scale, height: 800 * scale, scale,
      convertToViewportRectangle: (rect: number[]) => rect,
    }),
    render: (params: { viewport: { scale: number } }) => {
      let resolve!: () => void;
      let reject!: (error: unknown) => void;
      const promise = new Promise<void>((ok, bad) => { resolve = ok; reject = bad; });
      const failure = pdf.renderFailures.shift();
      if (failure) reject(failure);
      else if (!pdf.manual) resolve();
      const cancel = vi.fn(() => reject({ name: "RenderingCancelledException", message: "Rendering cancelled" }));
      pdf.renders.push({ page: n, scale: params.viewport.scale, cancel, resolve });
      return { promise, cancel };
    },
    getTextContent: async () => ({
      items: pdf.items(n).map((str, i) => ({ str, transform: [10, 0, 0, 10, 10, 20 + i * 12], width: str.length * 5, height: 10 })),
    }),
  };
}

const lib = {
  GlobalWorkerOptions: {} as Record<string, unknown>,
  getDocument(args: unknown) {
    pdf.getDocumentCalls.push(args);
    const failure = pdf.failures.shift();
    if (failure) return { promise: Promise.reject(failure) };
    const numPages = pdf.numPages;
    return { promise: Promise.resolve({ numPages, getPage: async (n: number) => fakePage(n) }) };
  },
};

// IntersectionObserver: the test reports entries by hand.
class FakeIntersectionObserver {
  static all: FakeIntersectionObserver[] = [];
  watched = new Set<Element>();
  constructor(public callback: (entries: unknown[], observer: unknown) => void) {
    FakeIntersectionObserver.all.push(this);
  }
  observe(el: Element) { this.watched.add(el); }
  unobserve(el: Element) { this.watched.delete(el); }
  disconnect() { this.watched.clear(); }
  takeRecords() { return []; }
}

class FakeResizeObserver {
  constructor(private callback: (entries: unknown[], observer: unknown) => void) {}
  observe(target: Element) { queueMicrotask(() => this.callback([{ target, contentRect: { width: 800, height: 600 } }], this)); }
  unobserve() {}
  disconnect() {}
}

const scrolls: Element[] = [];
export const wrapper = (page: number) => document.querySelector<HTMLElement>(`[data-page="${page}"]`);

/** The pages that scrollIntoView was called on (on their wrapper), in order. */
export const scrolledPages = () => scrolls.filter((el) => el.hasAttribute("data-page")).map((el) => Number(el.getAttribute("data-page")));
export const clearScrolls = () => { scrolls.length = 0; };

/**
 * Tell the viewer which pages are on screen. `{ 5: 0.8, 4: 0.2 }` = page 5 shows 80 percent, page 4 shows 20 percent.
 * A ratio of 0 means the page left the screen.
 */
export async function visible(spec: Record<number, number>) {
  const pages = Object.keys(spec).map(Number);
  await waitFor(() => {
    for (const page of pages) {
      const el = wrapper(page);
      expect(el, `page ${page} has a wrapper`).not.toBeNull();
      expect(FakeIntersectionObserver.all.some((o) => o.watched.has(el!)), `page ${page} is watched`).toBe(true);
    }
  });
  act(() => {
    for (const observer of FakeIntersectionObserver.all) {
      const entries = pages
        .filter((page) => observer.watched.has(wrapper(page)!))
        .map((page) => ({
          target: wrapper(page), isIntersecting: spec[page] > 0, intersectionRatio: spec[page],
          boundingClientRect: {}, intersectionRect: {}, rootBounds: null, time: 0,
        }));
      if (entries.length) observer.callback(entries, observer);
    }
  });
}

let savedScroll: unknown;
let savedWidth: PropertyDescriptor | undefined;
let savedContext: unknown;

/** Install the fakes. Call in beforeEach. Vitest's setup file removes the stubbed globals after each test. */
export function installFakes() {
  pdf.reset();
  FakeIntersectionObserver.all = [];
  scrolls.length = 0;
  vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver);
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.stubGlobal("fetch", async () => new Response(new ArrayBuffer(8), { status: 200 }));
  (window as unknown as { pdfjsLib: unknown }).pdfjsLib = lib;
  savedScroll = (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  Element.prototype.scrollIntoView = function (this: Element) { scrolls.push(this); };
  savedWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 800 });
  savedContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = (() => ({})) as unknown as typeof HTMLCanvasElement.prototype.getContext;
}

/** Unmounts first: a mounted viewer can still call scrollIntoView after the fakes are gone. */
export function removeFakes() {
  cleanup();
  delete (window as unknown as { pdfjsLib?: unknown }).pdfjsLib;
  if (savedScroll) Element.prototype.scrollIntoView = savedScroll as typeof Element.prototype.scrollIntoView;
  else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  if (savedWidth) Object.defineProperty(HTMLElement.prototype, "clientWidth", savedWidth);
  else delete (HTMLElement.prototype as { clientWidth?: unknown }).clientWidth;
  HTMLCanvasElement.prototype.getContext = savedContext as typeof HTMLCanvasElement.prototype.getContext;
}
