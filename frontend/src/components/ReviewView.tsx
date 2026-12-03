import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { inDays, plural } from "../format";
import { documentName, useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { DueItem, DueResponse } from "../types";
import { GradingCard, PointList, ScoreBadge } from "./GradingCard";
import { RefreshIcon } from "./Icons";
import { PageHeader } from "./PageHeader";

function DueCard({ item }: { item: DueItem }) {
  const { documents } = useLibrary();
  const [open, setOpen] = useState(false);
  const name = documentName(documents, item.document_id);
  const when = new Date(item.attempted_at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  const meta = `${name} · ${plural(item.attempt_count, "attempt")} · last on ${when}`;
  if (!open) {
    return (
      <li className="panel-card flex flex-wrap items-center gap-4 px-5 py-4">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-white">{item.question}</p>
          <p className="mt-1 text-xs text-slate-400">{meta}</p>
        </div>
        <ScoreBadge score={item.score} prefix="Last time: " />
        <button type="button" className="btn-secondary h-9 px-3 text-xs" onClick={() => setOpen(true)}>Answer again</button>
      </li>
    );
  }
  return (
    <li className="panel-card border-accent-500/40 p-5 shadow-glow">
      <GradingCard item={item} documentId={item.document_id} heading={meta}
        intro={
          <div className="mt-3 text-sm">
            <p className="text-slate-400">
              Last time (<ScoreBadge score={item.score} />) you said: <span className="text-slate-200">{item.answer}</span>
            </p>
            {item.feedback && <p className="mt-1 text-slate-400">{item.feedback}</p>}
            {item.missing_points.length > 0 && <PointList points={item.missing_points} score={item.score} />}
          </div>
        } />
    </li>
  );
}

/** Spaced repetition: questions whose next review time has come. */
export function ReviewView() {
  const [due, setDue] = useState<DueResponse | null>(null);
  const task = useTask();
  const load = useCallback(
    () => task.run("Loading…", async () => setDue(await api<DueResponse>("GET", "/due?limit=50"))),
    [task.run],
  );
  useEffect(() => { load(); }, [load]);

  return (
    <section className="min-w-0 flex-1 overflow-y-auto bg-ink-900" aria-labelledby="review-title">
      <PageHeader title="Review"
        actions={<button type="button" className="btn-secondary" onClick={load} disabled={task.busy}><RefreshIcon size={14} /> Refresh</button>}>
        {!due ? "Questions due for another try."
          : due.due_count ? `${plural(due.due_count, "question")} due now. Correct answers come back later, wrong ones sooner.`
          : "Nothing due now."}
      </PageHeader>
      <div className="max-w-4xl space-y-3 px-6 py-6 sm:px-8">
        <Status status={task.status} />
        <ul className="space-y-3">
          {due?.items.map((item) => <DueCard key={`${item.chunk_id}-${item.attempted_at}`} item={item} />)}
        </ul>
        {due && !due.items.length && (
          <p className="panel-card px-5 py-4 text-sm text-slate-300">
            {due.next_due_at ? `Nothing to review now. The next question is due ${inDays(due.next_due_at)}.` : "Nothing to review yet. Take a quiz first."}
          </p>
        )}
      </div>
    </section>
  );
}
