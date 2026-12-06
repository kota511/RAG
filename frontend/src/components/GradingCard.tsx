import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api } from "../api";
import { GRADE_LABELS } from "../format";
import { chunkInfo, useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { ChunkDetail, Grade, QuizItem, QuizResult, Score } from "../types";
import { ArrowRightIcon, CheckIcon, CloseIcon, DotIcon } from "./Icons";
import { PdfButton } from "./PdfButton";

/** Border, background and text colour of each grade (0 wrong, 1 partly right, 2 correct). */
export const GRADE_LOOK = [
  { badge: "border-wrong/30 bg-wrong/10 text-wrong", border: "border-wrong/30", text: "text-wrong", bar: "bg-wrong", Icon: CloseIcon },
  { badge: "border-partial/30 bg-partial/10 text-partial", border: "border-partial/30", text: "text-partial", bar: "bg-partial", Icon: DotIcon },
  { badge: "border-correct/30 bg-correct/10 text-correct", border: "border-correct/30", text: "text-correct", bar: "bg-correct", Icon: CheckIcon },
] as const;

export function ScoreBadge({ score, prefix = "" }: { score: Score; prefix?: string }) {
  const { badge, Icon } = GRADE_LOOK[score];
  return (
    <span className={`inline-flex flex-none items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-bold whitespace-nowrap ${badge}`}>
      <Icon size={12} />{prefix}{GRADE_LABELS[score]}
    </span>
  );
}

/** A list of points with a small coloured dot, for missing points. */
export function PointList({ points, score }: { points: string[]; score: Score }) {
  return (
    <ul className="mt-2 space-y-1.5 text-sm text-slate-200">
      {points.map((point) => (
        <li key={point} className="flex gap-2"><span className={`mt-2 h-1.5 w-1.5 flex-none rounded-full ${GRADE_LOOK[score].bar}`} />{point}</li>
      ))}
    </ul>
  );
}

/** Splits `text` around the first match of `quote`, ignoring case and runs of white space. */
function findQuote(text: string, quote: string): [string, string, string] | null {
  const words = quote.split(/\s+/).filter(Boolean).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const match = words.length ? new RegExp(words.join("\\s+"), "i").exec(text) : null;
  if (!match) return null;
  return [text.slice(0, match.index), match[0], text.slice(match.index + match[0].length)];
}

/** The evidence for a question: the passage with the quote marked, its page and topic, and the PDF. */
export function Evidence({ chunkId, documentId, quote }: { chunkId: string; documentId: string; quote?: string | null }) {
  const { documents } = useLibrary();
  const [chunk, setChunk] = useState<ChunkDetail | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    chunkInfo(chunkId).then(setChunk, () => setFailed(true));
  }, [chunkId]);

  if (failed) return <p className="text-xs text-slate-400">The source could not be loaded.</p>;
  if (!chunk) return <p className="flex items-center gap-2 text-xs text-slate-400"><span className="spinner" />Loading the source…</p>;
  const name = documents.find((doc) => doc.document_id === documentId)?.filename;
  const where = [name, chunk.page && `page ${chunk.page}`, chunk.topic].filter(Boolean).join(" · ");
  const parts = quote ? findQuote(chunk.text, quote) : null;
  return (
    <div className="rounded-lg border border-ink-600 bg-ink-900 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold wrap-anywhere text-slate-400">From the source{where && ` · ${where}`}</span>
        <PdfButton documentId={documentId} page={chunk.page} quote={quote || chunk.text} />
      </div>
      {quote && !parts && <p className="mt-2 text-sm text-slate-300"><mark className="quote">{quote}</mark></p>}
      <p className="mt-2 text-sm whitespace-pre-line text-slate-300">
        {parts ? <>{parts[0]}<mark className="quote">{parts[1]}</mark>{parts[2]}</> : chunk.text}
      </p>
    </div>
  );
}

interface Props {
  item: QuizItem;
  documentId: string;
  heading?: string;
  big?: boolean;  // the question as a large title (the running quiz)
  intro?: ReactNode;  // shown between the question and the answer box
  afterGrade?: ReactNode;  // shown under the grade
  answerId?: string;  // a fixed id for the answer box, so other code can focus it
  quizId?: string;  // sent with the answer, so the quiz keeps it
  initial?: QuizResult;  // a saved answer: shown graded and read-only
  onGraded?: (result: QuizResult) => void;
  onPrevious?: () => void;
  onSkip?: () => void;
  onRetry?: () => void;
  onNext?: () => void;
  nextLabel?: string;
}

export function GradingCard({ item, documentId, heading, big = false, intro, afterGrade, answerId, quizId, initial, onGraded, onPrevious, onSkip, onRetry, onNext, nextLabel = "Next question" }: Props) {
  const generatedId = useId();
  const id = answerId ?? generatedId;
  const { reload } = useLibrary();
  const [answer, setAnswer] = useState(initial?.answer ?? "");
  const [grade, setGrade] = useState<Grade | null>(initial ?? null);
  const task = useTask();
  const next = useRef<HTMLButtonElement>(null);
  useEffect(() => next.current?.focus(), [grade]);

  function check(event: FormEvent) {
    event.preventDefault();
    task.run("Grading your answer…", async () => {
      const result = await api<Grade>("POST", "/quiz/grade", {
        question: item.question,
        chunk_id: item.chunk_id,
        answer,
        key_points: item.key_points ?? [],
        quote: item.quote ?? null,
        quiz_id: quizId,
      });
      onGraded?.({ ...result, answer });
      setGrade(result);
      reload();  // mastery, the due count and today's AI usage
    });
  }

  return (
    <form onSubmit={check}>
      {heading && <p className="text-xs font-semibold wrap-anywhere text-slate-400">{heading}</p>}
      <h2 className={`font-display font-bold leading-snug text-white ${big ? "mt-8 text-2xl" : "mt-2 text-xl"}`}>{item.question}</h2>
      {intro}
      <label htmlFor={id} className="caps mt-6 block">Your answer</label>
      <textarea id={id} rows={3} required maxLength={4000} autoFocus readOnly={grade !== null}
        value={answer} onChange={(event) => setAnswer(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey)) return;
          event.preventDefault();
          if (!grade && !task.busy) event.currentTarget.form?.requestSubmit();
        }}
        className="field mt-2 rounded-xl p-4 text-[15px] read-only:opacity-80" />
      {!grade && (
        <div className="mt-4 flex items-center justify-end gap-4">
          <Status status={task.status} />
          {onPrevious && <button type="button" className="btn-secondary h-11" onClick={onPrevious}>Previous</button>}
          {onSkip && <button type="button" className="btn-secondary h-11" onClick={onSkip}>Skip</button>}
          <button type="submit" className="btn-primary h-11" disabled={task.busy}>Check answer</button>
        </div>
      )}
      {grade && (
        <>
          <section className={`mt-6 rounded-xl border bg-ink-800 p-5 ${GRADE_LOOK[grade.score].border}`} aria-label="Grade">
            <div className="flex flex-wrap items-center gap-3">
              <ScoreBadge score={grade.score} />
              {grade.feedback && <span className="text-sm text-slate-300">{grade.feedback}</span>}
            </div>
            {grade.missing_points.length > 0 && (
              <>
                <h3 className="caps mt-4">Missing</h3>
                <PointList points={grade.missing_points} score={grade.score} />
              </>
            )}
            <div className="mt-5"><Evidence chunkId={item.chunk_id} documentId={documentId} quote={item.quote} /></div>
          </section>
          {afterGrade}
          {(onPrevious || onRetry || onNext) && (
            <div className="mt-6 flex justify-end gap-3">
              {onPrevious && <button type="button" className="btn-secondary h-11" onClick={onPrevious}>Previous</button>}
              {onRetry && <button type="button" className="btn-secondary h-11" onClick={onRetry}>Try again</button>}
              {onNext && (
                <button ref={next} type="button" className="btn-primary h-11" onClick={onNext}>
                  {nextLabel} <ArrowRightIcon />
                </button>
              )}
            </div>
          )}
        </>
      )}
    </form>
  );
}
