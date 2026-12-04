import { useState } from "react";
import { useLibrary } from "../library";
import type { Account } from "../types";
import { LogoTile } from "./Icons";

export type View = "workspace" | "review" | "progress";

const TABS: { id: View; label: string }[] = [
  { id: "workspace", label: "Workspace" },
  { id: "review", label: "Review" },
  { id: "progress", label: "Progress" },
];

export function Avatar({ account, className = "" }: { account: Account; className?: string }) {
  const [broken, setBroken] = useState(false);
  const name = (account.name || account.email).trim();
  // "Sam Student" -> "SS"; one word -> its first letter.
  const initials = name.split(/\s+/).slice(0, 2).map((word) => word.charAt(0).toUpperCase()).join("");
  const picture = account.picture?.startsWith("https://") && !broken ? account.picture : null;
  return (
    <span className={`flex flex-none items-center justify-center overflow-hidden rounded-full border border-ink-600 bg-linear-to-br from-ink-600 to-ink-700 font-bold text-white ${className}`}>
      {picture ? (
        // no-referrer: Google refuses some picture requests that carry a referrer.
        <img src={picture} alt="" referrerPolicy="no-referrer" className="h-full w-full object-cover" onError={() => setBroken(true)} />
      ) : (
        initials
      )}
    </span>
  );
}

export function Brand() {
  return (
    <span className="flex items-center gap-2.5">
      <LogoTile />
      <span className="font-display text-xl font-extrabold tracking-tight text-white">Shu</span>
    </span>
  );
}

export function TopBar({ account, view, onView, onProfile }: {
  account: Account; view: View; onView: (view: View) => void; onProfile: () => void;
}) {
  const { dueCount } = useLibrary();
  const used = Math.min(100, (100 * account.ai_requests_today) / account.daily_ai_limit);
  return (
    <header className="z-40 flex h-16 flex-none items-center justify-between gap-4 border-b border-ink-700 bg-ink-900/80 px-4 backdrop-blur-md sm:px-6">
      <div className="flex items-center gap-8">
        <button type="button" onClick={() => onView("workspace")} aria-label="Shu, back to the workspace"><Brand /></button>
        <nav className="hidden items-center gap-1 lg:flex" aria-label="Main">
          {TABS.map(({ id, label }) => (
            <button key={id} type="button" onClick={() => onView(id)} aria-current={view === id ? "page" : undefined}
              className={`flex items-center rounded-md border px-4 py-2 text-sm font-semibold transition-colors ${view === id
                ? "border-ink-600 bg-ink-700 text-white shadow-glow"
                : "border-transparent text-slate-400 hover:bg-ink-800 hover:text-white"}`}>
              {label}
              {id === "review" && dueCount > 0 && (
                <span className="ml-1.5 rounded-full bg-accent-500/15 px-1.5 py-0.5 text-[11px] font-semibold text-accent-400"
                  aria-label={`${dueCount} due`}>{dueCount}</span>
              )}
            </button>
          ))}
        </nav>
      </div>
      <div className="flex items-center gap-4">
        <div className="hidden items-center gap-3 rounded-full border border-ink-600 bg-ink-800 px-3 py-1.5 sm:flex"
          title="The count starts again at midnight UTC">
          <span className="text-xs font-medium text-slate-400">AI requests today</span>
          <span className="h-1.5 w-16 overflow-hidden rounded-full bg-ink-600" aria-hidden="true">
            <span className={`block h-full rounded-full ${used >= 100 ? "bg-wrong" : "bg-accent-500"}`} style={{ width: `${used}%` }} />
          </span>
          <span className="text-xs font-semibold text-white">
            {account.ai_requests_today}<span className="font-medium text-slate-400"> / {account.daily_ai_limit}</span>
          </span>
        </div>
        <button type="button" onClick={onProfile} aria-haspopup="dialog" aria-label="Your profile" title={account.email}
          className="tap rounded-full transition-shadow hover:shadow-glow">
          <Avatar account={account} className="h-9 w-9 text-xs hover:border-accent-500" />
        </button>
      </div>
    </header>
  );
}
