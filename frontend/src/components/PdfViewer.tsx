import { useCallback, useEffect, useRef, useState } from "react";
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
  const [pdf, setPdf] = useState<PdfDocument | null>(null);
  const [page, setPage] = useState(target.page);
  const [zoom, setZoom] = useState(1);
  const [status, setStatus] = useState<{ error: boolean; text: string } | null>({ error: false, text: "Opening the PDF…" });
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const holder = useRef<HTMLDivElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const [width, setWidth] = useState(0);

  // Focus moves into the viewer, and back to what opened it on close.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    close.current?.focus();
    return () => opener?.focus();
  }, []);

  // A new target (another citation) jumps to its page.
  useEffect(() => {
    setPage(target.page);
    setZoom(1);
  }, [target]);

  useEffect(() => {
    let current = true;  // a newer document wins over an older one still loading
    setPdf(null);
    setStatus({ error: false, text: "Opening the PDF…" });
    loadPdfjs()
      .then((lib) => lib.getDocument({
        // Same origin, so the browser sends the sign-in cookie it already has.
        url: `/documents/${encodeURIComponent(target.documentId)}/file`,
        // Never run code from a PDF's fonts (CVE-2024-4367 in PDF.js before 4.2.67).
        isEvalSupported: false,
      }).promise)
      .then((loaded) => { if (current) setPdf(loaded); })
      .catch((error: Error) => { if (current) setStatus({ error: true, text: error.message || "Could not open the PDF" }); });
    return () => { current = false; };
  }, [target.documentId]);

  // Re-render the page when the viewer changes width.
  useEffect(() => {
    const observer = new ResizeObserver(() => setWidth(body.current?.clientWidth ?? 0));
    if (body.current) observer.observe(body.current);
    return () => observer.disconnect();
  }, []);

  const pages = pdf?.numPages ?? 1;
  const shown = Math.min(Math.max(page, 1), pages);

  const render = useCallback(async (isCurrent: () => boolean) => {
    if (!pdf || !holder.current || !width) return;
    const pdfPage = await pdf.getPage(shown);
    if (!isCurrent()) return;
    // Fit the page to the width, but at most 1.5 times its size.
    const fit = Math.min(1.5, Math.max(0.5, (width - 32) / pdfPage.getViewport({ scale: 1 }).width));
    const viewport = pdfPage.getViewport({ scale: fit * zoom });
    const ratio = window.devicePixelRatio || 1;
    const canvas = Object.assign(document.createElement("canvas"), {
      width: Math.floor(viewport.width * ratio),
      height: Math.floor(viewport.height * ratio),
    });
    canvas.style.width = `${viewport.width}px`;
    canvas.style.height = `${viewport.height}px`;
    holder.current.style.width = `${viewport.width}px`;
    holder.current.replaceChildren(canvas);
    await pdfPage.render({ canvasContext: canvas.getContext("2d"), viewport, transform: [ratio, 0, 0, ratio, 0, 0] }).promise;
    const content = await pdfPage.getTextContent();
    if (!isCurrent()) return;
    setStatus(null);
    let first: HTMLElement | null = null;
    for (const index of quoteItems(target.quote, content.items)) {
      const item = content.items[index] as TextItem;
      const [, , c, d, x, y] = item.transform;
      const height = item.height || Math.hypot(c, d);
      const [x1, y1, x2, y2] = viewport.convertToViewportRectangle([x, y, x + item.width, y + height]);
      const mark = Object.assign(document.createElement("div"), { className: "hl" });
      Object.assign(mark.style, {
        left: `${Math.min(x1, x2)}px`, top: `${Math.min(y1, y2)}px`,
        width: `${Math.abs(x2 - x1)}px`, height: `${Math.abs(y2 - y1)}px`,
      });
      holder.current.append(mark);
      first ??= mark;
    }
    first?.scrollIntoView({ block: "center" });
  }, [pdf, shown, zoom, width, target.quote]);

  useEffect(() => {
    let current = true;  // a newer render (page change, zoom, resize) wins
    render(() => current).catch((error: Error) => {
      if (current) setStatus({ error: true, text: error.message || "Could not show the page" });
    });
    return () => { current = false; };
  }, [render]);

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") onClose();
    if (event.key !== "Tab" || !box.current) return;
    // Keep keyboard focus inside the open viewer.
    const items = [...box.current.querySelectorAll<HTMLElement>("button:not(:disabled), a[href]")];
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-ink-950/70 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="viewer-title" onKeyDown={onKeyDown}>
      <div ref={box} className="mx-auto flex min-h-0 w-full flex-1 flex-col overflow-hidden border-ink-600 bg-ink-800 shadow-2xl sm:my-6 sm:w-[min(920px,calc(100%-2rem))] sm:rounded-2xl sm:border">
        <div className="flex flex-wrap items-center gap-1 border-b border-ink-700 px-3 py-2.5">
          <span id="viewer-title" className="mr-auto min-w-0 truncate px-2 text-sm font-semibold text-white max-sm:basis-[calc(100%-90px)]">{documentName(documents, target.documentId)}</span>
          <button className="icon-btn text-lg" type="button" aria-label="Previous page" disabled={!pdf || shown === 1}
            onClick={() => setPage(shown - 1)}>‹</button>
          <span className="px-1 text-xs font-semibold whitespace-nowrap text-slate-400">{pdf ? `Page ${shown} of ${pages}` : ""}</span>
          <button className="icon-btn text-lg" type="button" aria-label="Next page" disabled={!pdf || shown === pages}
            onClick={() => setPage(shown + 1)}>›</button>
          <button className="icon-btn text-lg" type="button" aria-label="Zoom out" disabled={zoom <= 0.5}
            onClick={() => setZoom(Math.max(0.5, zoom * 0.8))}>−</button>
          <button className="icon-btn text-lg" type="button" aria-label="Zoom in" disabled={zoom >= 3}
            onClick={() => setZoom(Math.min(3, zoom * 1.25))}>+</button>
          {/* The browser's own PDF viewer, at the same page. */}
          <a className="icon-btn text-lg" target="_blank" rel="noopener" aria-label="Open in a new tab"
            title="Open in a new tab (search, zoom, download)"
            href={`/documents/${encodeURIComponent(target.documentId)}/file#page=${shown}`}><ArrowUpRightIcon size={16} /></a>
          <button ref={close} id="viewer-close" className="btn-secondary ml-2 h-9 max-sm:order-first max-sm:ml-0" type="button" onClick={onClose}>Close</button>
        </div>
        <div ref={body} className="flex-1 overflow-auto bg-ink-950 p-2 sm:p-4">
          {status && (
            <p className={`flex items-center gap-2 text-sm ${status.error ? "text-wrong" : "text-slate-300"}`} role="status">
              {!status.error && <span className="spinner" />}
              {status.text}
            </p>
          )}
          <div ref={holder} className="relative mx-auto bg-white shadow-2xl [&_canvas]:block" />
        </div>
      </div>
    </div>
  );
}
