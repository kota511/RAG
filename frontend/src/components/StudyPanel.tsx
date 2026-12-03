import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { inDays, percent, plural } from "../format";
import { documentName, useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { DueItem, DueResponse, ProgressItem } from "../types";
import { GradingCard, ScoreBadge } from "./GradingCard";
import { QuizTab } from "./QuizTab";

type Tab = "quiz" | "review" | "progress";

function DueCard({ item }: { item: DueItem }) {
  const { documents } = useLibrary();
  const [again, setAgain] = useState(false);
  const name = documentName(documents, item.document_id);
  if (again) return <GradingCard item={item} documentId={item.document_id} heading={name} />;
  return (
    <div className="card">
      <p className="meta">
        {name} · {plural(item.attempt_count, "attempt")} · {new Date(item.attempted_at).toLocaleString()}
      </p>
      <p className="strong" style={{ marginTop: 4 }}>{item.question}</p>
      <p style={{ marginTop: 8 }}><ScoreBadge score={item.score} prefix="Last time: " /></p>
      <p className="meta" style={{ marginTop: 8 }}>Your answer: {item.answer}</p>
      {item.feedback && <p className="meta" style={{ marginTop: 4 }}>Feedback: {item.feedback}</p>}
      {item.missing_points.length > 0 && (
        <ul className="meta">{item.missing_points.map((point) => <li key={point}>{point}</li>)}</ul>
      )}
      <div className="actions">
        <button type="button" className="secondary" onClick={() => setAgain(true)}>Answer again</button>
      </div>
    </div>
  );
}

/** Spaced repetition: questions whose next review time has come. */
function ReviewTab() {
  const [due, setDue] = useState<DueResponse | null>(null);
  const task = useTask();
  const load = useCallback(
    () => task.run("Loading…", async () => setDue(await api<DueResponse>("GET", "/due?limit=50"))),
    [task.run],
  );
  useEffect(() => { load(); }, [load]);

  return (
    <>
      <div className="row" style={{ marginTop: 12, justifyContent: "space-between" }}>
        <p className="meta">
          {!due ? "Questions due for another try."
            : due.due_count ? `${plural(due.due_count, "question")} due now. Correct answers come back later, wrong ones sooner.`
            : "Nothing due now."}
        </p>
        <button className="secondary" type="button" onClick={load} disabled={task.busy}>Refresh</button>
      </div>
      <Status status={task.status} />
      {due?.items.map((item) => <DueCard key={`${item.chunk_id}-${item.attempted_at}`} item={item} />)}
      {due && !due.items.length && (
        <p className="notice" style={{ marginTop: 12 }}>
          {due.next_due_at ? `Nothing to review now. The next question is due ${inDays(due.next_due_at)}.` : "Nothing to review yet. Take a quiz first."}
        </p>
      )}
    </>
  );
}

function Meter({ label, share, className = "" }: { label: string; share: number; className?: string }) {
  return (
    <div style={{ marginTop: 8 }}>
      <p className="meta">{label} {percent(share)}</p>
      <div className={`bar ${className}`} aria-hidden="true"><span style={{ width: `${share * 100}%` }} /></div>
    </div>
  );
}

function ProgressTab() {
  const [rows, setRows] = useState<ProgressItem[] | null>(null);
  const task = useTask();
  const load = useCallback(
    () => task.run("Loading…", async () => setRows(await api<ProgressItem[]>("GET", "/progress"))),
    [task.run],
  );
  useEffect(() => { load(); }, [load]);

  return (
    <>
      <div className="row" style={{ marginTop: 12, justifyContent: "space-between" }}>
        <p className="meta">Coverage: parts of a source you were quizzed on. Mastery: how much of it you answered correctly.</p>
        <button className="secondary" type="button" onClick={load} disabled={task.busy}>Refresh</button>
      </div>
      <Status status={task.status} />
      <ul className="progress-list">
        {rows?.map((row) => (
          <li key={row.document_id}>
            <p className="strong" style={{ fontSize: 14 }}>{row.filename || row.document_id}</p>
            <p className="meta">
              {plural(row.questions_mastered, "question")} correct · {row.questions_to_review} to review ·{" "}
              {row.covered_chunks} of {row.chunk_count} parts quizzed
            </p>
            <Meter label="Coverage" share={row.coverage} className="coverage" />
            <Meter label="Mastery" share={row.mastery} />
            {row.topics.length > 1 && (
              <ul className="topic-list">
                {row.topics.map((topic) => (
                  <li key={topic.title}>
                    <p>{topic.title}</p>
                    <p className="meta">Mastery {percent(topic.mastery)} · {topic.covered_chunks} of {topic.chunk_count} parts quizzed</p>
                    <div className="bar" aria-hidden="true"><span style={{ width: `${topic.mastery * 100}%` }} /></div>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
        {rows && !rows.length && <li className="meta">No quiz attempts yet.</li>}
      </ul>
    </>
  );
}

const TABS: { id: Tab; label: string }[] = [
  { id: "quiz", label: "Quiz" },
  { id: "review", label: "Review" },
  { id: "progress", label: "Progress" },
];

export function StudyPanel({ active }: { active: boolean }) {
  const [tab, setTab] = useState<Tab>("quiz");
  return (
    <aside id="study" className={active ? "panel side active" : "panel side"} aria-labelledby="study-title">
      <h2 id="study-title">Study</h2>
      <div className="tabs" role="tablist" aria-label="Study tools">
        {TABS.map((item) => (
          <button key={item.id} type="button" role="tab" id={`tab-${item.id}`} aria-controls={item.id}
            aria-selected={tab === item.id} onClick={() => setTab(item.id)}>{item.label}</button>
        ))}
      </div>
      {/* The quiz stays mounted, so switching tabs does not lose a quiz in progress.
          Review and Progress load fresh each time they open. */}
      <section id="quiz" role="tabpanel" aria-labelledby="tab-quiz" hidden={tab !== "quiz"}><QuizTab /></section>
      {tab === "review" && <section id="review" role="tabpanel" aria-labelledby="tab-review"><ReviewTab /></section>}
      {tab === "progress" && <section id="progress" role="tabpanel" aria-labelledby="tab-progress"><ProgressTab /></section>}
    </aside>
  );
}
