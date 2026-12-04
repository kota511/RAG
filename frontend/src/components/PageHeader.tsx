import type { ReactNode } from "react";

/** The large title of a full view (Review, Progress), with its actions on the right. */
export function PageHeader({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  const id = `${title.toLowerCase()}-title`;
  return (
    <div className="flex flex-wrap items-end justify-between gap-6 border-b border-ink-700 px-6 pt-8 pb-6 sm:px-8">
      <div>
        <h1 id={id} className="font-display text-3xl font-extrabold tracking-tight text-white">{title}</h1>{" "}
        <p className="mt-1.5 text-sm text-slate-400">{children}</p>
      </div>
      {actions}
    </div>
  );
}
