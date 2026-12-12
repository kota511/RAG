import { useEffect, useRef, useState } from "react";
import { api, TOO_LARGE } from "../api";
import { deadlineText, percent, typeLabel } from "../format";
import { inModule, useLibrary, useModules } from "../library";
import { Status, useTask } from "../task";
import type { DocumentSummary, ProgressItem } from "../types";
import { ConfirmDialog } from "./ConfirmDialog";
import { ModulesDialog, errorText } from "./ModulesDialog";
import { FileTextIcon, GlobeIcon, PlusIcon, QuizIcon, SearchIcon, TextIcon, TrashIcon, UploadIcon, VideoIcon } from "./Icons";

type LinkKind = "url" | "youtube";

const TYPE_LOOK = {
  PDF: { Icon: FileTextIcon, tint: "bg-rose-500/10 text-rose-300" },
  Text: { Icon: TextIcon, tint: "bg-sky-500/10 text-sky-300" },
  YouTube: { Icon: VideoIcon, tint: "bg-red-500/10 text-red-300" },
  Web: { Icon: GlobeIcon, tint: "bg-emerald-500/10 text-emerald-300" },
};

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

const NEW_MODULE = "new";

function SourceRow({ doc, progress, busy, onDelete, onOldPdf, onMove }: {
  doc: DocumentSummary; progress?: ProgressItem; busy: boolean; onDelete: () => void; onOldPdf: () => void; onMove: (target: string) => void;
}) {
  const { openPdf } = useLibrary();
  const { modules } = useModules();
  const name = doc.filename || doc.document_id;
  const type = typeLabel(doc);
  const { Icon, tint } = TYPE_LOOK[type];
  const title = <span className="block truncate text-sm font-semibold text-slate-100">{name}</span>;
  const topics = doc.topics.length ? ` · ${count(doc.topics.length, "topic")}` : "";
  const meta = <span className="mt-1 block text-xs text-slate-400">{type} · {count(doc.chunk_count, "part")}{topics}</span>;
  return (
    <li className="group rounded-lg border border-transparent p-3 transition-colors hover:border-ink-600 hover:bg-ink-800">
      <div className="flex items-start gap-3">
        <span className={`mt-0.5 flex h-8 w-8 flex-none items-center justify-center rounded-md ${tint}`}><Icon size={18} /></span>
        {doc.has_file ? (
          <button type="button" className="min-w-0 flex-1 text-left" title={`Open ${name}`}
            onClick={() => openPdf({ documentId: doc.document_id, page: 1, quote: "" })}>{title}{meta}</button>
        ) : type === "PDF" ? (
          // Added before PDFs were kept, so there is no file to show.
          <button type="button" className="min-w-0 flex-1 text-left" title="Upload again to open" onClick={onOldPdf}>{title}{meta}</button>
        ) : (
          <span className="min-w-0 flex-1" title={name}>{title}{meta}</span>
        )}
        {(modules.length > 0 || doc.module_id) && (
          <select aria-label={`Move ${name} to module`} value={doc.module_id ?? ""} disabled={busy} onChange={(event) => onMove(event.target.value)}
            className="h-8 w-20 flex-none rounded-md border border-ink-600 bg-ink-900 px-1 text-[11px] text-slate-300">
            {modules.map((item) => <option key={item.module_id} value={item.module_id}>{item.name}</option>)}
            <option value="">No module</option>
            <option value={NEW_MODULE}>New module…</option>
          </select>
        )}
        <button type="button" onClick={onDelete} aria-label={`Delete ${name}`} title="Delete" disabled={busy}
          className="icon-btn -mr-1 h-8 w-8 hover:text-wrong focus:opacity-100 lg:opacity-0 lg:group-hover:opacity-100">
          <TrashIcon />
        </button>
      </div>
      {progress && progress.covered_chunks > 0 ? (
        <div className="mt-3 flex items-center gap-2">
          <div className="h-1 flex-1 overflow-hidden rounded-full bg-ink-700" aria-hidden="true">
            <div className="h-full rounded-full bg-accent-500" style={{ width: `${progress.mastery * 100}%` }} />
          </div>
          <span className="text-[11px] font-semibold text-slate-400">{percent(progress.mastery)} mastered</span>
        </div>
      ) : (
        <p className="mt-2 text-[11px] font-medium text-slate-400">Not quizzed yet</p>
      )}
    </li>
  );
}

export function SourcesPanel({ phoneOpen, onQuiz }: { phoneOpen: boolean; onQuiz: () => void }) {
  const { documents: all, progress, reload } = useLibrary();
  const { modules, moduleId, setModuleId } = useModules();
  const documents = inModule(all, moduleId);
  const task = useTask();  // deleting
  const queue = useTask();  // adding: files one after the other, or one link
  const batch = useRef({ total: 0, started: 0, waiting: [] as File[], running: false });
  const menu = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const deleting = task.busy;
  const linkBusy = queue.busy && !batch.current.running;  // files uploading must not lock the panel
  // A new user action removes the finished message of the other line, never one that still runs.
  const dropFinished = (other: typeof task) => { if (!other.busy) other.clear(); };
  const [menuOpen, setMenuOpen] = useState(false);
  const [linkKind, setLinkKind] = useState<LinkKind | null>(null);
  const [link, setLink] = useState("");
  const [search, setSearch] = useState("");
  const [modulesOpen, setModulesOpen] = useState(false);
  const [naming, setNaming] = useState<DocumentSummary | null>(null);  // the source that waits for a new module name
  const [newName, setNewName] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const shown = documents.filter((doc) => [doc.filename || doc.document_id, ...doc.topics].some((text) => text.toLowerCase().includes(search.trim().toLowerCase())));

  // The menu closes on a click outside it and on Escape anywhere; Escape returns the focus to its button.
  useEffect(() => {
    if (!menuOpen) return;
    const away = (event: MouseEvent) => { if (!menu.current?.contains(event.target as Node)) setMenuOpen(false); };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setMenuOpen(false);
      opener.current?.focus();
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", escape); };
  }, [menuOpen]);

  function choose(kind: "file" | LinkKind) {
    setMenuOpen(false);
    if (kind === "file") fileInput.current?.click();
    else setLinkKind(kind);
  }

  // The upload reply has no topics, so read the new source from the reloaded list.
  async function send(post: () => Promise<{ document_id: string }>) {
    const added = await post();
    const doc = (await reload())?.find((item) => item.document_id === added.document_id);
    return doc?.topics.length ? `Found ${count(doc.topics.length, "topic")} in "${doc.filename || doc.document_id}".` : "";
  }

  // Files join the queue and go up one at a time. A file that fails does not stop the rest.
  async function drain() {
    const state = batch.current;
    if (state.running) return;
    state.running = true;
    const found: string[] = [];
    const failed: string[] = [];
    let file: File | undefined;
    while ((file = state.waiting.shift())) {
      const current = file;
      const place = ++state.started;
      const fail = (reason: string) => failed.push(state.total === 1 ? reason : `${current.name}: ${reason}`);
      if (current.size > 10 * 1024 * 1024) { fail(TOO_LARGE); continue; }
      const body = new FormData();
      body.append("file", current);
      const message = state.total === 1 ? `Reading ${current.name}…` : `Adding ${place} of ${state.total}: "${current.name}"`;
      await queue.run(message, async () => {
        try {
          found.push(await send(() => api<{ document_id: string }>("POST", "/documents", body)));
        } catch (error) {
          fail((error as Error).message);
        }
      });
    }
    state.total = state.started = 0;
    state.running = false;
    if (failed.length) queue.show(failed.join(" "), "error");
    else if (found.some(Boolean)) queue.show(found.filter(Boolean).join(" "));
  }

  async function addLink(event: React.FormEvent) {
    event.preventDefault();
    let found = "";
    dropFinished(task);
    await queue.run("Fetching the link…", async () => {
      found = await send(() => api<{ document_id: string }>("POST", `/documents/${linkKind}`, { url: link }));
      setLink("");
      setLinkKind(null);
    });
    if (found) queue.show(found);
  }

  function moveTo(doc: DocumentSummary, target: string) {
    if (target === NEW_MODULE) { setNewName(""); setNaming(doc); return; }
    task.run("Moving…", async () => {
      await api("PUT", `/documents/${encodeURIComponent(doc.document_id)}/module`, { module_id: target || null });
      await reload();
    });
  }

  function createAndMove(event: React.FormEvent) {
    event.preventDefault();
    const doc = naming!;
    if (!newName.trim()) return;
    task.run("Moving…", async () => {
      try {
        const made = await api<{ module_id: string }>("POST", "/modules", { name: newName.trim() });
        try {
          await api("PUT", `/documents/${encodeURIComponent(doc.document_id)}/module`, { module_id: made.module_id });
        } catch (error) {
          await reload();  // the new module exists now
          throw error;
        }
      } catch (error) {
        throw new Error(errorText(error));
      }
      setNaming(null);
      await reload();
    });
  }

  const [removing, setRemoving] = useState<DocumentSummary | null>(null);  // the source the delete dialog asks about
  function remove(doc: DocumentSummary) {
    setRemoving(null);
    dropFinished(queue);
    task.run("Deleting…", async () => {
      await api("DELETE", `/documents/${encodeURIComponent(doc.document_id)}`);
      await reload();
    });
  }

  const row = (doc: DocumentSummary) => (
    <SourceRow key={doc.document_id} doc={doc} busy={deleting || linkBusy} onDelete={() => setRemoving(doc)} onMove={(target) => moveTo(doc, target)}
      progress={progress.find((item) => item.document_id === doc.document_id)}
      onOldPdf={() => queue.show(`"${doc.filename}" was added before PDFs could be opened. Delete it and upload it again to view it.`)} />
  );
  // With modules, the sources sit under a heading per module and then "No module"; a module heading stays when empty.
  const groups = modules.length
    ? [...modules.filter((item) => !moduleId || item.module_id === moduleId).map((item) => ({ key: item.module_id, name: item.name, docs: shown.filter((doc) => doc.module_id === item.module_id) })),
      { key: "", name: "No module", docs: shown.filter((doc) => !doc.module_id || !modules.some((item) => item.module_id === doc.module_id)) }]
      .filter((group) => group.key || group.docs.length)
    : [];

  return (
    <>
    <aside aria-labelledby="sources-title"
      className={`${phoneOpen ? "flex w-full" : "hidden"} flex-none flex-col border-r border-ink-700 bg-ink-900/50 lg:flex lg:w-80`}>
      <div className="border-b border-ink-700 p-5">
        <div className="mb-4 flex items-center justify-between">
          <h2 id="sources-title" className="font-display text-lg font-bold text-white">Knowledge base</h2>
          <div ref={menu} className="relative">
            <button ref={opener} type="button" aria-expanded={menuOpen} aria-controls="add-menu"
              onClick={() => setMenuOpen(!menuOpen)}
              className="tap flex h-8 items-center gap-1.5 rounded-md bg-accent-500/10 px-3 text-xs font-semibold text-accent-400 transition-colors hover:bg-accent-500/20 disabled:opacity-50">
              <PlusIcon size={14} /> Add source
            </button>
            {menuOpen && (
              <div id="add-menu"
                className="absolute right-0 z-30 mt-2 w-60 overflow-hidden rounded-lg border border-ink-600 bg-ink-800 p-1 shadow-2xl">
                {([["file", "Upload file (text or PDF)", UploadIcon], ["url", "Website link", GlobeIcon], ["youtube", "YouTube link", VideoIcon]] as const)
                  .map(([kind, label, Icon], index) => (
                    <button key={kind} type="button" autoFocus={index === 0} onClick={() => choose(kind)}
                      className="flex w-full items-center gap-2.5 rounded-md px-3 py-2.5 text-left text-sm text-slate-200 hover:bg-ink-700">
                      <Icon className="text-slate-400" /> {label}
                    </button>
                  ))}
              </div>
            )}
          </div>
        </div>
        <input ref={fileInput} className="sr-only" type="file" multiple accept=".txt,.pdf,text/plain,application/pdf"
          tabIndex={-1} aria-hidden="true"
          onChange={(event) => {
            const files = Array.from(event.currentTarget.files ?? []);
            event.currentTarget.value = "";  // the same file can be chosen again
            if (!batch.current.running) dropFinished(task);
            batch.current.total += files.length;
            batch.current.waiting.push(...files);
            drain();
          }} />
        {linkKind && (
          <form className="mb-4 space-y-3 rounded-lg border border-ink-600 bg-ink-800 p-3" onSubmit={addLink}>
            <label htmlFor="link-input" className="caps block">{linkKind === "youtube" ? "YouTube link" : "Website link"}</label>
            <input id="link-input" type="url" placeholder="https://" required autoFocus className="field"
              value={link} onChange={(event) => setLink(event.target.value)} />
            <div className="flex gap-2">
              <button className="btn-primary h-9" type="submit" disabled={queue.busy}>Add</button>
              <button className="btn-secondary h-9" type="button" onClick={() => { setLink(""); setLinkKind(null); }}>Cancel</button>
            </div>
          </form>
        )}
        {naming && (
          <form className="mb-4 space-y-3 rounded-lg border border-ink-600 bg-ink-800 p-3" onSubmit={createAndMove}>
            <label htmlFor="module-name" className="caps block">Module name</label>
            <input id="module-name" required autoFocus maxLength={60} className="field" value={newName} onChange={(event) => setNewName(event.target.value)} />
            <div className="flex gap-2">
              <button className="btn-primary h-9" type="submit" disabled={task.busy}>Add</button>
              <button className="btn-secondary h-9" type="button" onClick={() => setNaming(null)}>Cancel</button>
            </div>
          </form>
        )}
        <div className="mb-3 flex items-center gap-2">
          {modules.length > 0 && (
            <select aria-label="Active module" className="field min-w-0 flex-1 bg-ink-800 py-2" value={moduleId ?? ""}
              onChange={(event) => setModuleId(event.target.value || null)}>
              <option value="">All modules</option>
              {modules.map((item) => <option key={item.module_id} value={item.module_id}>{[item.name, deadlineText(item.exam_date)].filter(Boolean).join(" · ")}</option>)}
            </select>
          )}
          <button type="button" className="btn-secondary h-9 ml-auto" onClick={() => setModulesOpen(true)}>Modules</button>
        </div>
        <label className="relative block">
          <span className="sr-only">Search sources</span>
          <SearchIcon className="absolute top-1/2 left-3 -translate-y-1/2 text-slate-400" />
          <input type="search" placeholder="Search sources" value={search} onChange={(event) => setSearch(event.target.value)}
            className="field bg-ink-800 py-2 pl-9" />
        </label>
        <p className="mt-3 text-[11px] font-medium text-slate-400">
          {documents.length} {documents.length === 1 ? "source" : "sources"} · PDF, text, web or YouTube
        </p>
        <div className="mt-2 space-y-1"><Status status={queue.status} /><Status status={task.status} /></div>
      </div>
      <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto p-3">
        {groups.length ? groups.map((group) => (
          <li key={group.key}>
            <h3 className="caps px-3 pt-2 pb-1 wrap-anywhere">{group.name}</h3>
            <ul className="space-y-1">{group.docs.map(row)}</ul>
          </li>
        )) : shown.map(row)}
        {!all.length && (
          <li className="px-3 py-8 text-center">
            <p className="text-sm font-semibold text-slate-200">No sources yet</p>
            <p className="mt-1 text-xs text-slate-400">Add a PDF, a text file, a website or a YouTube link to start.</p>
          </li>
        )}
        {documents.length > 0 && !shown.length && <li className="px-3 py-6 text-center text-xs text-slate-400">No source matches.</li>}
      </ul>
      <div className="border-t border-ink-700 bg-ink-800/50 p-4">
        <button type="button" onClick={onQuiz} disabled={!documents.length}
          className="flex w-full items-center justify-center gap-2 rounded-md border border-ink-600 bg-ink-700 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-ink-600 disabled:opacity-50">
          <QuizIcon className="text-accent-500" /> Practice quiz
        </button>
      </div>
    </aside>
    <ModulesDialog open={modulesOpen} onClose={() => setModulesOpen(false)} />
    {removing && (
      <ConfirmDialog title="Delete source" action="Delete" onConfirm={() => remove(removing)} onCancel={() => setRemoving(null)}>
        <p>Delete "{removing.filename || removing.document_id}"? Its quiz attempts are deleted too.</p>
      </ConfirmDialog>
    )}
    </>
  );
}
