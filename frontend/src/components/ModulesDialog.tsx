import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useLibrary, useModules } from "../library";
import { deadlineText } from "../format";
import type { Module } from "../types";
import { CloseIcon, TrashIcon } from "./Icons";

export const EXISTS = "A module with this name exists already.";
export const errorText = (error: unknown) => ((error as { status?: number }).status === 409 ? EXISTS : (error as Error).message);

function ModuleRow({ module, onChange, onError }: { module: Module; onChange: () => void; onError: (text: string) => void }) {
  const [name, setName] = useState(module.name);
  useEffect(() => setName(module.name), [module.name]);
  const [date, setDate] = useState(module.exam_date ?? "");
  const sentDate = useRef(module.exam_date ?? "");  // the last date sent, so Enter then blur saves once
  useEffect(() => { setDate(module.exam_date ?? ""); sentDate.current = module.exam_date ?? ""; }, [module.exam_date]);
  const [deleting, setDeleting] = useState(false);
  const url = `/modules/${encodeURIComponent(module.module_id)}`;
  const save = (change: Partial<Module>) => {
    onError("");
    api("PATCH", url, change).then(onChange, (error) => {
      setName(module.name);
      setDate(module.exam_date ?? "");
      sentDate.current = module.exam_date ?? "";
      onError(errorText(error));
    });
  };
  // Only an empty box or a whole date from this year to 9999 is saved: a year still being typed (0002) is not.
  const saveDate = () => {
    const year = Number(date.slice(0, 4));
    const whole = /^\d{4}-\d{2}-\d{2}$/.test(date) && year >= new Date().getFullYear();
    if (date === sentDate.current || (date && !whole)) return;
    sentDate.current = date;
    save({ exam_date: date || null });
  };
  return (
    <li className="flex flex-wrap items-center gap-2">
      <input className="field min-w-40 flex-1" aria-label={`Name of ${module.name}`} maxLength={60} value={name}
        onChange={(event) => setName(event.target.value)}
        onKeyDown={(event) => event.key === "Enter" && event.currentTarget.blur()}
        onBlur={() => { if (name.trim() && name.trim() !== module.name) save({ name: name.trim() }); else setName(module.name); }} />
      <label className="flex items-center gap-2 text-xs text-slate-400">
        Deadline (exam or project)
        <input type="date" className="field w-auto" aria-label={`Deadline of ${module.name}`} max="9999-12-31" value={date}
          onChange={(event) => setDate(event.target.value)} onBlur={saveDate}
          onKeyDown={(event) => event.key === "Enter" && saveDate()} />
        {deadlineText(module.exam_date)}
      </label>
      <button type="button" className="icon-btn hover:text-wrong" aria-label={`Delete ${module.name}`} title="Delete" disabled={deleting}
        onClick={() => {
          setDeleting(true);
          onError("");
          api("DELETE", url).then(onChange, (error) => { setDeleting(false); onError((error as Error).message); });
        }}>
        <TrashIcon />
      </button>
    </li>
  );
}

/** The "Modules" dialog: rename, set the deadline, delete. */
export function ModulesDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { reload } = useLibrary();
  const { modules } = useModules();
  const dialog = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState("");
  const [newName, setNewName] = useState("");
  const [adding, setAdding] = useState(false);
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open && dialog.current?.open) dialog.current.close();
  }, [open]);
  return (
    // A click on the dimmed backdrop lands on the dialog itself and closes it.
    <dialog ref={dialog} className="modal" aria-labelledby="modules-title" onClose={onClose}
      onClick={(event) => event.target === dialog.current && onClose()}>
      <div className="flex items-center justify-between px-6 pt-6">
        <h2 id="modules-title" className="font-display text-xl font-bold text-white">Modules</h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><CloseIcon size={18} /></button>
      </div>
      <div className="space-y-3 px-6 py-5">
        <ul className="space-y-2">
          {modules.map((item) => <ModuleRow key={item.module_id} module={item} onChange={() => { reload(); }} onError={setError} />)}
        </ul>
        <form className="flex gap-2" onSubmit={(event) => {
          event.preventDefault();
          setError("");
          if (!newName.trim() || adding) return;
          setAdding(true);
          api("POST", "/modules", { name: newName.trim() })
            .then(() => { setNewName(""); reload(); }, (failure) => setError(errorText(failure)))
            .finally(() => setAdding(false));
        }}>
          <input className="field min-w-0 flex-1" aria-label="New module name" placeholder="New module" required maxLength={60} value={newName}
            onChange={(event) => setNewName(event.target.value)} />
          <button type="submit" className="btn-secondary" disabled={adding}>Add</button>
        </form>
        {error && <p className="text-sm text-wrong" role="alert">{error}</p>}
        {modules.length > 0 && <p className="text-xs text-slate-400">The sources stay.</p>}
      </div>
    </dialog>
  );
}
