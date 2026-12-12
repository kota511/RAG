import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { GRADE_LABELS, deadlineText, inDays, plural } from "../format";
import { documentName, moduleQuery, useLibrary, useModules } from "../library";
import { Status, useTask } from "../task";
import type { DueResponse, ReviewItem, Score } from "../types";
import { GradingCard, PointList, ScoreBadge } from "./GradingCard";
import { RefreshIcon } from "./Icons";
import { PageHeader } from "./PageHeader";

function DueCard({ item }: { item: ReviewItem }) {
  const { documents } = useLibrary();
  const [open, setOpen] = useState(false);
  const name = documentName(documents, item.document_id);
  const when = new Date(item.attempted_at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  const meta = `${name} · ${plural(item.attempt_count, "attempt")} · last on ${when}`;
  if (!open) {
    return (
      <li className="panel-card flex flex-wrap items-center gap-4 px-5 py-4">
        <div className="min-w-0 grow basis-52 wrap-anywhere">
          <p className="text-sm font-semibold text-white">{item.question}</p>
          <p className="mt-1 text-xs wrap-anywhere text-slate-400">{meta}</p>
        </div>
        <ScoreBadge score={item.score} prefix="Last time: " />
        <button type="button" className="btn-secondary h-9 px-3 text-xs" onClick={() => setOpen(true)}>Answer again</button>
      </li>
    );
  }
  // The old answer shows only after the new one is checked, so it cannot be copied.
  return (
    <li className="panel-card border-accent-500/40 p-5 shadow-glow">
      <GradingCard item={item} documentId={item.document_id} heading={meta}
        intro={<div className="mt-3"><ScoreBadge score={item.score} prefix="Last time: " /></div>}
        afterGrade={
          <div className="mt-4 text-sm">
            <p className="text-slate-400">Last time you said: <span className="text-slate-200">{item.answer}</span></p>
            {item.feedback && <p className="mt-1 text-slate-400">{item.feedback}</p>}
            {item.missing_points.length > 0 && <PointList points={item.missing_points} score={item.score} />}
          </div>
        } />
    </li>
  );
}

const HISTORY_LIMIT = 200;  // the most the server gives
const cardKey = (item: ReviewItem) => `${item.chunk_id}-${item.question}-${item.attempted_at}`;
const FILTERS: [string, Score | null][] = [["All", null], [GRADE_LABELS[2], 2], [GRADE_LABELS[1], 1], [GRADE_LABELS[0], 0]];
const TABS = [["due", "Due now"], ["all", "All answered"]] as const;
const toggleClass = (on: boolean) =>
  `rounded-lg px-3 py-1.5 text-sm font-semibold ${on ? "bg-ink-700 text-white" : "text-slate-400 hover:text-white"}`;

/** Spaced repetition: questions whose next review time has come. */
export function ReviewView({ active }: { active: boolean }) {
  const [due, setDue] = useState<DueResponse | null>(null);
  const [tab, setTab] = useState<"due" | "all">("due");
  const [score, setScore] = useState<Score | null>(null);
  const [history, setHistory] = useState<ReviewItem[] | null>(null);
  const { dueCount, loadProgress } = useLibrary();
  const { modules, moduleId } = useModules();
  const activeModule = modules.find((item) => item.module_id === moduleId);
  const moduleName = activeModule?.name;
  const daysLeft = deadlineText(activeModule?.exam_date ?? null);
  const task = useTask();
  const requests = useRef(0);  // a reply to an older request must not replace a newer list
  const load = useCallback(
    () => task.run("Loading…", async () => {
      const mine = ++requests.current;
      loadProgress().catch(() => null);  // keeps the header and nav count current
      if (tab === "due") {
        const reply = await api<DueResponse>("GET", `/due?limit=50${moduleQuery(moduleId)}`);
        if (mine === requests.current) setDue(reply);
      } else {
        const reply = await api<ReviewItem[]>("GET", `/history?limit=${HISTORY_LIMIT}${score === null ? "" : `&score=${score}`}${moduleQuery(moduleId)}`);
        if (mine === requests.current) setHistory(reply);
      }
    }),
    [task.run, loadProgress, tab, score, moduleId],
  );
  useEffect(() => { load(); }, [load]);
  // Back from another view (the view stays mounted, hidden): load again, so a quiz done meanwhile shows.
  const wasActive = useRef(active);
  useEffect(() => {
    if (active && !wasActive.current) load();
    wasActive.current = active;
  }, [active, load]);

  return (
    <section className="min-w-0 flex-1 overflow-y-auto bg-ink-900" aria-labelledby="review-title">
      <PageHeader title="Review"
        actions={<button type="button" className="btn-secondary" onClick={load} disabled={task.busy}><RefreshIcon size={14} /> Refresh</button>}>
        {moduleName && `Module: ${moduleName}${daysLeft ? ` (${daysLeft})` : ""}. `}{tab === "all" ? "Every question you answered, newest first."
          : dueCount === null ? "Questions due for another try."
          : dueCount ? `${plural(dueCount, "question")} due now. Correct answers come back later, wrong ones sooner.`
          : "Nothing due now."}
      </PageHeader>
      <div className="max-w-4xl space-y-3 px-6 py-6 sm:px-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div role="tablist" aria-label="Review lists" className="flex gap-1 rounded-xl border border-ink-600 bg-ink-800 p-1">
            {TABS.map(([value, label], index) => (
              <button key={value} type="button" role="tab" aria-selected={tab === value} tabIndex={tab === value ? 0 : -1}
                className={toggleClass(tab === value)} onClick={() => setTab(value)}
                onKeyDown={(event) => {
                  const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
                  if (!step) return;
                  event.preventDefault();
                  const next = (index + step + TABS.length) % TABS.length;
                  setTab(TABS[next][0]);
                  (event.currentTarget.parentElement?.children[next] as HTMLElement).focus();
                }}>{label}</button>
            ))}
          </div>
          {tab === "all" && (
            <div role="group" aria-label="Filter by last score" className="flex flex-wrap gap-1">
              {FILTERS.map(([label, value]) => (
                <button key={label} type="button" aria-pressed={score === value}
                  className={toggleClass(score === value)} onClick={() => setScore(value)}>{label}</button>
              ))}
            </div>
          )}
        </div>
        <Status status={task.status} />
        <ul className="space-y-3">
          {(tab === "due" ? due?.items : history)?.map((item) => <DueCard key={cardKey(item)} item={item} />)}
        </ul>
        {tab === "due" && due && due.due_count > due.items.length && (
          <p className="text-xs text-slate-400">Showing {due.items.length} of {due.due_count} due.</p>
        )}
        {tab === "all" && history?.length === HISTORY_LIMIT && (
          <p className="text-xs text-slate-400">Showing your newest {HISTORY_LIMIT} answers.</p>
        )}
        {tab === "all" && history && !history.length && (
          <p className="panel-card px-5 py-4 text-sm text-slate-300">
            {score === null ? "Nothing answered yet. Take a quiz first." : "No answers with this score."}
          </p>
        )}
        {tab === "due" && due && !due.items.length && (
          <p className="panel-card px-5 py-4 text-sm text-slate-300">
            {due.next_due_at ? `Nothing to review now. The next question is due ${inDays(due.next_due_at)}.` : "Nothing to review yet. Take a quiz first."}
          </p>
        )}
      </div>
    </section>
  );
}
