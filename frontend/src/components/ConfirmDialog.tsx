import { useEffect, useId, useRef, type ReactNode } from "react";

/**
 * A confirmation inside the page (not the browser's confirm): a title, the text, Cancel and a red action button.
 * Mount it to open it. Focus starts on its first text box, else on Cancel, and goes back to the opening button when it unmounts.
 * Escape and Cancel call onCancel.
 */
export function ConfirmDialog({ title, action, disabled = false, onConfirm, onCancel, children }: {
  title: string; action: string; disabled?: boolean; onConfirm: () => void; onCancel: () => void; children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    if (!dialog.current?.open) dialog.current?.showModal();
    (dialog.current?.querySelector("input") ?? cancel.current)?.focus();
    return () => opener?.focus();
  }, []);
  return (
    // stopPropagation: a dialog inside the profile sheet must not close the sheet too.
    <dialog ref={dialog} className="modal max-w-md" aria-labelledby={titleId}
      onClose={(event) => { event.stopPropagation(); onCancel(); }}>
      <form className="space-y-4 p-6" onSubmit={(event) => { event.preventDefault(); if (!disabled) onConfirm(); }}>
        <h2 id={titleId} className="font-display text-xl font-bold text-white">{title}</h2>
        <div className="space-y-3 text-sm text-slate-300 wrap-anywhere">{children}</div>
        <div className="flex justify-end gap-3 pt-2">
          <button ref={cancel} type="button" className="btn-secondary" onClick={onCancel}>Cancel</button>
          <button type="submit" className="btn-danger" disabled={disabled}>{action}</button>
        </div>
      </form>
    </dialog>
  );
}
