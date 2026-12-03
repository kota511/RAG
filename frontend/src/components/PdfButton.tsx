import { useLibrary } from "../library";

/** "Open in PDF" for a source that has its PDF file and a page; nothing otherwise. */
export function PdfButton({ documentId, page, quote }: { documentId: string; page: number | null | undefined; quote: string }) {
  const { documents, openPdf } = useLibrary();
  const doc = documents.find((item) => item.document_id === documentId);
  if (!doc?.has_file || !page) return null;
  return (
    <button type="button" className="link-button" style={{ display: "block", marginTop: 8 }}
      onClick={() => openPdf({ documentId, page, quote })}>
      Open in PDF (page {page})
    </button>
  );
}
