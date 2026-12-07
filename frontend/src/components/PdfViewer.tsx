import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { documentName, useLibrary, type PdfTarget } from "../library";
import { ArrowUpRightIcon } from "./Icons";

// PDF.js 3.11.174 (Apache 2.0) is served by this app from /assets/pdfjs and loaded only
// when a PDF is first opened. The integrity hash pins the exact file.
const PDFJS = "/assets/pdfjs/";
const PDFJS_HASH = "sha384-/1qUCSGwTur9vjf/z9lmu/eCUYbpOTgSjmpbMQZ1/CtX2v/WcAIKqRv+U1DUCG6e";


type PdfDocument = any;
type TextItem = { str: string; transform: number[]; width: number; height: number };

let pdfjsReady: Promise<any> | null = null;
function loadPdfjs(): Promise<any> {
  const present = (window as any).pdfjsLib;
  if (present) return Promise.resolve(present);
  pdfjsReady ??= new Promise((resolve, reject) => {
    const script = Object.assign(document.createElement("script"), { src: `${PDFJS}pdf.min.js`, integrity: PDFJS_HASH });
    script.onload = () => {
      const lib = (window as any).pdfjsLib;
      lib.GlobalWorkerOptions.workerSrc = `${PDFJS}pdf.worker.min.js`;
      resolve(lib);
    };
    script.onerror = () => {
      pdfjsReady = null;
      reject(new Error("Could not load the PDF viewer"));
    };
    document.head.append(script);
  });
  return pdfjsReady;
}

// Loaded documents, newest last. The oldest is dropped when a third arrives. A failed load is not kept.
const loadedDocuments = new Map<string, Promise<PdfDocument>>();
function loadDocument(id: string): Promise<PdfDocument> {
  let loading = loadedDocuments.get(id);
  if (!loading) {
    const mine: Promise<PdfDocument> = loadPdfjs().then((lib) => lib.getDocument({
      // Same origin, so the browser sends the sign-in cookie it already has.
      url: `/documents/${encodeURIComponent(id)}/file`,
      // Never run code from a PDF's fonts (CVE-2024-4367 in PDF.js before 4.2.67).
      isEvalSupported: false,
    }).promise);
    loading = mine;
    loadedDocuments.set(id, mine);
    mine.catch(() => { if (loadedDocuments.get(id) === mine) loadedDocuments.delete(id); });
    if (loadedDocuments.size > 2) {
      const [oldest] = loadedDocuments.keys();
      loadedDocuments.get(oldest)!.then((doc) => doc.destroy?.(), () => {});
      loadedDocuments.delete(oldest);
    }
  }
  return loading;
}

const MIN_ZOOM = 0.5;
const MAX_ZOOM = 3;
const clampZoom = (zoom: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));
// The zoom stays while the page stays open, also after the viewer closes. A reload starts at 100%.
let savedZoom = 1;

/**
 * Where the quote is on the page, as rectangles. Spaces and case are ignored, because
 * the PDF's text pieces split words differently from the stored chunk.
 */
export function quoteItems(quote: string, items: { str: string }[]): number[] {
  const target = quote.toLowerCase().replace(/\s+/g, "");
  if (!target) return [];
  let joined = "";
  const owner: number[] = [];
  items.forEach((item, index) => {
    for (const char of item.str.toLowerCase().replace(/\s+/g, "")) {
      joined += char;
      owner.push(index);
    }
  });
  let start = joined.indexOf(target);
  let length = target.length;
  if (start < 0 && target.length > 40) {  // fall back to the start of the quote
    start = joined.indexOf(target.slice(0, 40));
    length = 40;
  }
  return start < 0 ? [] : [...new Set(owner.slice(start, start + length))];
}

export function PdfViewer({ target, onClose }: { target: PdfTarget; onClose: () => void }) {
  const { documents } = useLibrary();
  const [loaded, setLoaded] = useState<{ doc: PdfDocument; width: number; height: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [shown, setShown] = useState(target.page);
  const [draft, setDraft] = useState<string | null>(null);  // what the user types in the page box
  const [zoom, setZoom] = useState(savedZoom);
  useEffect(() => { savedZoom = zoom; }, [zoom]);
  const lastZoom = useRef(zoom);
  // The pages grow with the zoom, so the scroll offsets grow with it: the reader stays on the same page.
  useLayoutEffect(() => {
    const area = body.current;
    if (area) {
      area.scrollTop *= zoom / lastZoom.current;
      area.scrollLeft *= zoom / lastZoom.current;
    }
    lastZoom.current = zoom;
  }, [zoom]);
  const [width, setWidth] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const backdropDown = useRef(false);
  const redraw = useRef<() => void>(() => {});
  const refresh = useRef<() => void>(() => {});
  const quoteSeen = useRef(false);

  const pages = loaded?.doc.numPages ?? 1;
  const ready = !!loaded && width > 0;
  // Fit the first page to the width, but at most 1.5 times its size.
  const scale = loaded ? Math.min(1.5, Math.max(0.5, (width - 32) / loaded.width)) * zoom : 1;
  const live = useRef({ scale, target, shown });
  live.current = { scale, target, shown };

  // Focus moves into the viewer, and back to what opened it on close.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    close.current?.focus();
    return () => opener?.focus();
  }, []);

  useEffect(() => {
    let current = true;  // a newer document wins over an older one still loading
    setLoaded(null);
    setError(null);
    loadDocument(target.documentId)
      .then(async (doc) => {
        const { width, height } = (await doc.getPage(1)).getViewport({ scale: 1 });
        if (current) setLoaded({ doc, width, height });
      })
      .catch((e: Error) => { if (current) setError(e.message || "Could not open the PDF"); });
    return () => { current = false; };
  }, [target.documentId, attempt]);

  useEffect(() => {
    const observer = new ResizeObserver(() => setWidth(body.current?.clientWidth ?? 0));
    if (body.current) observer.observe(body.current);
    return () => observer.disconnect();
  }, []);

  // Ctrl + wheel zooms. A native listener, because React's onWheel is passive and cannot stop the scroll.
  useEffect(() => {
    const element = body.current;
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      setZoom((z) => clampZoom(z * Math.exp(-event.deltaY * 0.002)));
    };
    element?.addEventListener("wheel", onWheel, { passive: false });
    return () => element?.removeEventListener("wheel", onWheel);
  }, []);

  const goTo = useCallback((page: number) => {
    setShown(page);
    body.current?.querySelector(`[data-page="${page}"]`)?.scrollIntoView({ block: "start" });
  }, []);

  // A new target (another citation) jumps to its page.
  useEffect(() => {
    quoteSeen.current = false;
    setShown(target.page);
    if (ready) goTo(target.page);
  }, [ready, target, goTo]);

  // Draw a page only while it is on or near the screen; drop it when it leaves.
  useEffect(() => {
    if (!ready || !body.current) return;
    const { doc } = loaded!;
    const root = body.current;
    const wrapperOf = (n: number) => root.querySelector<HTMLElement>(`[data-page="${n}"]`)!;
    const onScreen = new Set<number>();
    const reported = new Map<number, number>();
    const state = new Map<number, { task?: { cancel: () => void } }>();

    function leave(n: number) {
      state.get(n)?.task?.cancel();
      state.delete(n);
      root.querySelector(`[data-page="${n}"]`)?.replaceChildren();  // gone when the viewer shows another document or an error
    }

    async function draw(n: number) {
      leave(n);
      const mine: { task?: { cancel: () => void } } = {};
      state.set(n, mine);
      try {
        const page = await doc.getPage(n);
        if (state.get(n) !== mine) return;
        const { scale, target } = live.current;
        const viewport = page.getViewport({ scale });
        const ratio = window.devicePixelRatio || 1;
        const canvas = Object.assign(document.createElement("canvas"), {
          width: Math.floor(viewport.width * ratio),
          height: Math.floor(viewport.height * ratio),
        });
        canvas.style.width = `${viewport.width}px`;
        canvas.style.height = `${viewport.height}px`;
        const wrapper = wrapperOf(n);
        // shortcut: pages not drawn yet use the first page's size, so a book with mixed sizes jumps a little.
        wrapper.style.width = `${viewport.width}px`;
        wrapper.style.height = `${viewport.height}px`;
        wrapper.replaceChildren(canvas);
        const task = page.render({ canvasContext: canvas.getContext("2d"), viewport, transform: [ratio, 0, 0, ratio, 0, 0] });
        mine.task = task;
        await task.promise;
        mine.task = undefined;
        const content = await page.getTextContent();
        if (state.get(n) !== mine) return;

        let first: HTMLElement | null = null;
        const marked = n === target.page ? new Set(quoteItems(target.quote, content.items)) : new Set<number>();
        const layer = Object.assign(document.createElement("div"), { className: "textLayer" });
        const spans: [HTMLElement, number][] = [];
        content.items.forEach((item: TextItem, index: number) => {
          const [, , c, d, x, y] = item.transform;
          const height = item.height || Math.hypot(c, d);
          const [x1, y1, x2, y2] = viewport.convertToViewportRectangle([x, y, x + item.width, y + height]);
          const rect = {
            left: `${Math.min(x1, x2)}px`, top: `${Math.min(y1, y2)}px`,
            width: `${Math.abs(x2 - x1)}px`, height: `${Math.abs(y2 - y1)}px`,
          };
          if (marked.has(index)) {
            const mark = Object.assign(document.createElement("div"), { className: "hl" });
            Object.assign(mark.style, rect);
            wrapper.append(mark);
            first ??= mark;
          }
          const span = Object.assign(document.createElement("span"), { textContent: item.str });
          Object.assign(span.style, { left: rect.left, top: rect.top, fontSize: rect.height });
          spans.push([span, Math.abs(x2 - x1)]);
          layer.append(span);
        });
        wrapper.append(layer);
        // Stretch each piece of text to the width the PDF gives it, so the selection lines up with the picture.
        for (const [span, wanted] of spans) if (span.offsetWidth) span.style.transform = `scaleX(${wanted / span.offsetWidth})`;
        if (first && !quoteSeen.current) {
          quoteSeen.current = true;
          (first as HTMLElement).scrollIntoView({ block: "center" });
        }
      } catch (e) {
        if (state.get(n) !== mine || (e as { name?: string })?.name === "RenderingCancelledException") return;
        setError((e as Error).message || "Could not show the page");
      }
    }

    // How much of a page the user sees. The observer's ratio counts the extra margin, so use real positions when the browser has them.
    function visibleRatio(n: number) {
      const rect = wrapperOf(n).getBoundingClientRect();
      if (!rect.height) return reported.get(n) ?? 0;
      const from = root.getBoundingClientRect();
      return Math.max(0, Math.min(rect.bottom, from.bottom) - Math.max(rect.top, from.top)) / rect.height;
    }
    function update() {
      let best = 0;
      let bestRatio = 0;
      for (const n of onScreen) {
        const ratio = visibleRatio(n);
        // A tie keeps the page the box shows, else the lowest number.
        const shown = live.current.shown;
        if (ratio > bestRatio || (ratio === bestRatio && ratio > 0 && best !== shown && (n === shown || n < best))) { best = n; bestRatio = ratio; }
      }
      if (best) setShown(best);
    }
    refresh.current = update;
    redraw.current = () => onScreen.forEach(draw);

    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const n = Number((entry.target as HTMLElement).dataset.page);
        reported.set(n, entry.intersectionRatio);
        if (entry.isIntersecting) {
          onScreen.add(n);
          if (!state.has(n)) draw(n);
        } else {
          onScreen.delete(n);
          leave(n);
        }
      }
      update();
    }, { root, rootMargin: "100% 0px", threshold: [0, 0.25, 0.5, 0.75, 1] });
    root.querySelectorAll("[data-page]").forEach((el) => observer.observe(el));
    return () => {
      observer.disconnect();
      for (const n of [...state.keys()]) leave(n);
      redraw.current = () => {};
      refresh.current = () => {};
    };
  }, [ready, loaded]);

  // Zoom, resize and a new quote draw the pages on screen again.
  useEffect(() => { redraw.current(); }, [scale, target.page, target.quote, ready]);

  function submitPage() {
    const text = (draft ?? "").trim();
    setDraft(null);
    if (/^\d+$/.test(text) && Number(text) >= 1 && Number(text) <= pages) goTo(Number(text));
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") onClose();
    const typing = event.target instanceof HTMLInputElement;
    const step = { ArrowLeft: -1, PageUp: -1, ArrowRight: 1, PageDown: 1 }[event.key];
    const to = event.key === "Home" ? 1 : event.key === "End" ? pages : step ? shown + step : 0;
    if (ready && !typing && to >= 1 && to <= pages && to !== shown) {
      event.preventDefault();
      goTo(to);
    }
    if (event.key !== "Tab" || !box.current) return;
    // Keep keyboard focus inside the open viewer.
    const items = [...box.current.querySelectorAll<HTMLElement>("button:not(:disabled), a[href], input:not(:disabled)")];
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-ink-950/70 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="viewer-title" onKeyDown={onKeyDown}
      // A click closes only when it starts and ends on the dark area itself.
      onMouseDown={(event) => { backdropDown.current = event.target === event.currentTarget; }}
      onMouseUp={(event) => { if (backdropDown.current && event.target === event.currentTarget) onClose(); backdropDown.current = false; }}>
      <div ref={box} className="mx-auto flex min-h-0 w-full flex-1 flex-col overflow-hidden border-ink-600 bg-ink-800 shadow-2xl sm:my-6 sm:w-[min(920px,calc(100%-2rem))] sm:rounded-2xl sm:border">
        <div className="flex flex-wrap items-center gap-1 border-b border-ink-700 px-3 py-2.5">
          <span id="viewer-title" className="mr-auto min-w-0 truncate px-2 text-sm font-semibold text-white max-sm:basis-[calc(100%-90px)]">{documentName(documents, target.documentId)}</span>
          <button className="icon-btn text-lg" type="button" aria-label="Previous page" disabled={!ready || shown === 1}
            onClick={() => goTo(shown - 1)}>‹</button>
          <input className="h-8 w-12 rounded-md border border-ink-600 bg-ink-900 text-center text-xs font-semibold text-white" aria-label="Page number" inputMode="numeric"
            disabled={!ready} value={draft ?? String(shown)}
            onChange={(event) => setDraft(event.target.value)} onBlur={() => setDraft(null)}
            onKeyDown={(event) => { if (event.key === "Enter") submitPage(); }} />
          <span className="pr-1 text-xs font-semibold whitespace-nowrap text-slate-400">of {pages}</span>
          <button className="icon-btn text-lg" type="button" aria-label="Next page" disabled={!ready || shown === pages}
            onClick={() => goTo(shown + 1)}>›</button>
          <button className="icon-btn text-lg" type="button" aria-label="Zoom out" disabled={zoom <= MIN_ZOOM}
            onClick={() => setZoom(clampZoom(zoom * 0.8))}>−</button>
          <span className="w-10 text-center text-xs font-semibold text-slate-400">{Math.round(zoom * 100)}%</span>
          <button className="icon-btn text-lg" type="button" aria-label="Zoom in" disabled={zoom >= MAX_ZOOM}
            onClick={() => setZoom(clampZoom(zoom * 1.25))}>+</button>
          {/* The browser's own PDF viewer, at the same page. */}
          <a className="icon-btn text-lg" target="_blank" rel="noopener" aria-label="Open in a new tab"
            title="Open in a new tab (search, zoom, download)"
            href={`/documents/${encodeURIComponent(target.documentId)}/file#page=${shown}`}><ArrowUpRightIcon size={16} /></a>
          <button ref={close} id="viewer-close" className="btn-secondary ml-2 h-9 max-sm:order-first max-sm:ml-0" type="button" onClick={onClose}>Close</button>
        </div>
        <div ref={body} className="flex-1 overflow-auto bg-ink-950 p-2 sm:p-4" onScroll={() => refresh.current()}>
          {error ? (
            <div className="flex items-center gap-3 text-sm text-wrong" role="alert">
              {error}
              <button className="btn-secondary" type="button" onClick={() => { loadedDocuments.delete(target.documentId); setAttempt(attempt + 1); }}>Try again</button>
            </div>
          ) : !ready && (
            <p className="flex items-center gap-2 text-sm text-slate-300" role="status"><span className="spinner" />Opening the PDF…</p>
          )}
          {ready && !error && (
            <div className="mx-auto flex w-fit flex-col gap-3">
              {Array.from({ length: pages }, (_, i) => (
                <div key={i} data-page={i + 1} className="relative bg-white shadow-2xl [&_canvas]:block"
                  style={{ width: loaded!.width * scale, height: loaded!.height * scale }} />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
