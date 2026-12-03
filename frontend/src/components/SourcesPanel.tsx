import { useRef, useState } from "react";
import { api, TOO_LARGE } from "../api";
import { typeLabel } from "../format";
import { useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { DocumentSummary } from "../types";
import { TrashIcon } from "./Icons";

type LinkKind = "url" | "youtube";

function SourceRow({ doc, onDelete, onOldPdf }: { doc: DocumentSummary; onDelete: () => void; onOldPdf: () => void }) {
  const { openPdf } = useLibrary();
  const name = doc.filename || doc.document_id;
  const type = typeLabel(doc);
  return (
    <li>
      {doc.has_file ? (
        <button type="button" className="doc-name doc-open" title={`Open ${name}`}
          onClick={() => openPdf({ documentId: doc.document_id, page: 1, quote: "" })}>{name}</button>
      ) : type === "PDF" ? (
        // Added before PDFs were kept, so there is no file to show.
        <button type="button" className="doc-name doc-old" title="Upload again to open" onClick={onOldPdf}>{name}</button>
      ) : (
        <span className="doc-name" title={name}>{name}</span>
      )}
      <span className="type">{type}</span>
      <button type="button" className="icon-button" title="Delete" aria-label={`Delete ${name}`} onClick={onDelete}>
        <TrashIcon size={16} />
      </button>
    </li>
  );
}

export function SourcesPanel({ active }: { active: boolean }) {
  const { documents, reload } = useLibrary();
  const task = useTask();
  const [menuOpen, setMenuOpen] = useState(false);
  const [linkKind, setLinkKind] = useState<LinkKind | null>(null);
  const [link, setLink] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);

  function choose(kind: "file" | LinkKind) {
    setMenuOpen(false);
    if (kind === "file") fileInput.current?.click();
    else setLinkKind(kind);
  }

  function upload(file: File) {
    if (file.size > 10 * 1024 * 1024) {
      task.show(TOO_LARGE, "error");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    task.run(`Reading ${file.name}…`, async () => {
      await api("POST", "/documents", body);
      await reload();
    });
  }

  function addLink(event: React.FormEvent) {
    event.preventDefault();
    task.run("Fetching the link…", async () => {
      await api("POST", `/documents/${linkKind}`, { url: link });
      setLink("");
      setLinkKind(null);
      await reload();
    });
  }

  function remove(doc: DocumentSummary) {
    const name = doc.filename || doc.document_id;
    if (!confirm(`Delete "${name}"? Its quiz attempts are deleted too.`)) return;
    task.run("Deleting…", async () => {
      await api("DELETE", `/documents/${encodeURIComponent(doc.document_id)}`);
      await reload();
    });
  }

  return (
    <aside id="sources" className={active ? "panel side active" : "panel side"} aria-labelledby="sources-title">
      <div className="panel-head">
        <h2 id="sources-title">Sources</h2>
        <button className="secondary" type="button" aria-expanded={menuOpen} aria-controls="add-menu"
          disabled={task.busy} onClick={() => setMenuOpen(!menuOpen)}>+ Add source</button>
      </div>
      {menuOpen && (
        <div id="add-menu" className="menu" onKeyDown={(event) => event.key === "Escape" && setMenuOpen(false)}>
          <button type="button" autoFocus onClick={() => choose("file")}>Upload file (text or PDF)</button>
          <button type="button" onClick={() => choose("url")}>Website link</button>
          <button type="button" onClick={() => choose("youtube")}>YouTube link</button>
        </div>
      )}
      <input ref={fileInput} className="sr-only" type="file" accept=".txt,.pdf,text/plain,application/pdf"
        tabIndex={-1} aria-hidden="true"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";  // the same file can be chosen again
          if (file) upload(file);
        }} />
      {linkKind && (
        <form className="card" onSubmit={addLink}>
          <label htmlFor="link-input">{linkKind === "youtube" ? "YouTube link" : "Website link"}</label>
          <input id="link-input" type="url" placeholder="https://" required autoFocus
            value={link} onChange={(event) => setLink(event.target.value)} />
          <div className="actions">
            <button className="primary" type="submit" disabled={task.busy}>Add</button>
            <button className="secondary" type="button" onClick={() => { setLink(""); setLinkKind(null); }}>Cancel</button>
          </div>
        </form>
      )}
      <Status status={task.status} />
      <ul className="doc-list">
        {documents.map((doc) => (
          <SourceRow key={doc.document_id} doc={doc} onDelete={() => remove(doc)}
            onOldPdf={() => task.show(`"${doc.filename}" was added before PDFs could be opened. Delete it and upload it again to view it.`)} />
        ))}
        {!documents.length && (
          <li className="empty">
            <strong>No sources yet</strong>
            Add a PDF, a text file, a website or a YouTube link to start.
          </li>
        )}
      </ul>
    </aside>
  );
}
