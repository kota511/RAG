import { useLibrary } from "../library";
import { ArrowUpRightIcon } from "./Icons";

/** "Open in PDF" for a source that has its PDF file and a page; nothing otherwise. */
export function PdfButton({ documentId, page, quote }: { documentId: string; page: number | null | undefined; quote: string }) {
  const { documents, openPdf } = useLibrary();
  const doc = documents.find((item) => item.document_id === documentId);
  if (!doc?.has_file || !page) return null;
  return (
    <button type="button" className="link-btn" onClick={() => openPdf({ documentId, page, quote })}
      aria-label={`Open in PDF (page ${page})`}>
      Open in PDF <ArrowUpRightIcon size={14} />
    </button>
  );
}
