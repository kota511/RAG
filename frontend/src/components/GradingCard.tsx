import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import { GRADE_LABELS } from "../format";
import { chunkInfo } from "../library";
import { Status, useTask } from "../task";
import type { ChunkDetail, Grade, QuizItem, Score } from "../types";
import { PdfButton } from "./PdfButton";

export function ScoreBadge({ score, prefix = "" }: { score: Score; prefix?: string }) {
  return <span className={`badge score-${score}`}>{prefix}{GRADE_LABELS[score]}</span>;
}

/** The evidence for a question: the short quote (or the passage), its page and topic, and the PDF. */
export function Evidence({ chunkId, documentId, quote }: { chunkId: string; documentId: string; quote?: string | null }) {
  const [chunk, setChunk] = useState<ChunkDetail | null>(null);
  const [failed, setFailed] = useState(false);
  // With a quote the full passage is behind a toggle; without one it is shown.
  const [showFull, setShowFull] = useState(!quote);
  useEffect(() => {
    chunkInfo(chunkId).then(setChunk, () => setFailed(true));
  }, [chunkId]);

  if (failed) return <p className="meta">The source could not be loaded.</p>;
  if (!chunk) return <p className="meta"><span className="spinner" />Loading the source…</p>;
  const where = [chunk.page && `Page ${chunk.page}`, chunk.topic].filter(Boolean).join(" · ");
  return (
    <div>
      <p className="strong">From the source</p>
      {where && <p className="meta">{where}</p>}
      {quote && <blockquote className="quote" style={{ marginTop: 6 }}>{quote}</blockquote>}
      {quote && (
        <button type="button" className="link-button" onClick={() => setShowFull(!showFull)}>
          {showFull ? "Hide full passage" : "Show full passage"}
        </button>
      )}
      {showFull && <p className="passage">{chunk.text}</p>}
      <PdfButton documentId={documentId} page={chunk.page} quote={quote || chunk.text} />
    </div>
  );
}

interface Props {
  item: QuizItem;
  documentId: string;
  heading?: string;
  onGraded?: (score: Score, answer: string) => void;
  onNext?: () => void;
}

export function GradingCard({ item, documentId, heading, onGraded, onNext }: Props) {
  const id = useId();
  const [answer, setAnswer] = useState("");
  const [grade, setGrade] = useState<Grade | null>(null);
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
      });
      onGraded?.(result.score, answer);
      setGrade(result);
    });
  }

  return (
    <form className="card" onSubmit={check}>
      {heading && <p className="meta">{heading}</p>}
      <p className="strong">{item.question}</p>
      <label htmlFor={id}>Your answer</label>
      <textarea id={id} rows={4} required maxLength={4000} autoFocus readOnly={grade !== null}
        value={answer} onChange={(event) => setAnswer(event.target.value)} />
      {!grade && (
        <div className="actions">
          <button type="submit" className="primary" disabled={task.busy}>Check answer</button>
        </div>
      )}
      <Status status={task.status} />
      {grade && (
        <div className="result">
          <p><ScoreBadge score={grade.score} /></p>
          {grade.feedback && <p>{grade.feedback}</p>}
          {grade.missing_points.length > 0 && (
            <div>
              <p className="strong">Missing points</p>
              <ul>{grade.missing_points.map((point) => <li key={point}>{point}</li>)}</ul>
            </div>
          )}
          <Evidence chunkId={item.chunk_id} documentId={documentId} quote={item.quote} />
          {onNext && (
            <div className="actions">
              <button ref={next} type="button" className="primary" onClick={onNext}>Next</button>
            </div>
          )}
        </div>
      )}
    </form>
  );
}
