import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { percent } from "../format";
import { documentName, useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { ProgressItem, QuizItem, QuizMode, Score } from "../types";
import { Evidence, GradingCard, ScoreBadge } from "./GradingCard";

const MODES: { value: QuizMode; label: string }[] = [
  { value: "spread", label: "The whole source" },
  { value: "new", label: "New material (parts not quizzed yet)" },
  { value: "weak", label: "Weak spots (wrong or partly right)" },
  { value: "deep", label: "Deep: next unquizzed parts, in order" },
  { value: "topic", label: "One topic" },
];

interface Quiz {
  documentId: string;
  about: string;
  questions: QuizItem[];
}

/** After a quiz: the counts, and how far this source now is (from /progress). */
function Summary({ documentId, scores }: { documentId: string; scores: Score[] }) {
  const [row, setRow] = useState<ProgressItem | null>(null);
  useEffect(() => {
    api<ProgressItem[]>("GET", "/progress")
      .then((rows) => setRow(rows.find((item) => item.document_id === documentId) ?? null))
      .catch(() => null);  // the counts alone are still useful
  }, [documentId]);
  const count = (score: Score) => scores.filter((value) => value === score).length;
  return (
    <div className="notice" style={{ marginTop: 12 }}>
      <p>Quiz finished: {count(2)} correct, {count(1)} partly right, {count(0)} wrong.</p>
      {row && <p>This source now: {percent(row.coverage)} covered, {percent(row.mastery)} mastered.</p>}
      <p>Wrong and partly right questions come back in Review.</p>
    </div>
  );
}

/** One finished question: your answer and grade, with its source and a second try on request. */
function ReviewedQuestion({ item, index, score, answer, documentId }: {
  item: QuizItem; index: number; score: Score; answer: string; documentId: string;
}) {
  const [showSource, setShowSource] = useState(false);
  const [retry, setRetry] = useState(false);
  if (retry) return <GradingCard item={item} documentId={documentId} heading={`Question ${index + 1} · try again`} />;
  return (
    <div className="card">
      <p className="meta">Question {index + 1}</p>
      <p className="strong">{item.question}</p>
      <p className="meta">Your answer: {answer || "(empty)"}</p>
      <p><ScoreBadge score={score} /></p>
      <div className="row" style={{ gap: 16, marginTop: 8 }}>
        {!showSource && <button type="button" className="link-button" onClick={() => setShowSource(true)}>Show source</button>}
        <button type="button" className="link-button" onClick={() => setRetry(true)}>Try again</button>
      </div>
      {showSource && <div style={{ marginTop: 12 }}><Evidence chunkId={item.chunk_id} documentId={documentId} quote={item.quote} /></div>}
    </div>
  );
}

function RunningQuiz({ quiz }: { quiz: Quiz }) {
  const [round, setRound] = useState(0);  // "Retry the whole quiz" starts a new round
  const [index, setIndex] = useState(0);
  const [scores, setScores] = useState<Score[]>([]);
  const [answers, setAnswers] = useState<string[]>([]);
  const total = quiz.questions.length;

  if (index === total) {
    return (
      <>
        <Summary documentId={quiz.documentId} scores={scores} />
        <p className="strong" style={{ marginTop: 16 }}>Your answers</p>
        {quiz.questions.map((item, i) => (
          <ReviewedQuestion key={`${round}-${i}`} item={item} index={i} score={scores[i] ?? 0}
            answer={answers[i] ?? ""} documentId={quiz.documentId} />
        ))}
        <div className="actions">
          <button type="button" className="secondary" onClick={() => { setRound(round + 1); setIndex(0); }}>
            Retry the whole quiz
          </button>
        </div>
      </>
    );
  }

  const item = quiz.questions[index];
  const where = [item.page && `page ${item.page}`, item.topic].filter(Boolean).join(" · ");
  return (
    <>
      <div className="quiz-progress" aria-hidden="true"><span style={{ width: `${(100 * index) / total}%` }} /></div>
      <GradingCard key={`${round}-${index}`} item={item} documentId={quiz.documentId}
        heading={`Question ${index + 1} of ${total}${where ? ` · ${where}` : ""}`}
        onGraded={(score, answer) => {
          setScores((list) => Object.assign([...list], { [index]: score }));
          setAnswers((list) => Object.assign([...list], { [index]: answer }));
        }}
        onNext={() => setIndex(index + 1)} />
    </>
  );
}

export function QuizTab() {
  const { documents } = useLibrary();
  const [documentId, setDocumentId] = useState("");
  const [mode, setMode] = useState<QuizMode>("spread");
  const [topic, setTopic] = useState("");
  const [count, setCount] = useState(5);
  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const task = useTask();

  // Keep the chosen source valid when the list changes (first load, a delete).
  const doc = documents.find((item) => item.document_id === documentId) ?? documents[0];
  const topics = doc?.topics ?? [];
  const topicMode = mode === "topic" && topics.length >= 2;  // one topic is the same as the whole source
  const effectiveMode: QuizMode = mode === "topic" && !topicMode ? "spread" : mode;

  function start(event: FormEvent) {
    event.preventDefault();
    if (!doc) return;
    const chosenTopic = topics.includes(topic) ? topic : topics[0];
    task.run("Writing quiz questions…", async () => {
      const result = await api<{ questions: QuizItem[] }>("POST", `/documents/${encodeURIComponent(doc.document_id)}/quiz`, {
        count,
        mode: effectiveMode,
        topic: topicMode ? chosenTopic : null,
      });
      const about = topicMode ? chosenTopic : MODES.find((item) => item.value === effectiveMode)!.label;
      setQuiz({ documentId: doc.document_id, about, questions: result.questions });
    });
  }

  if (quiz) {
    return (
      <>
        <div className="quiz-running">
          <span className="meta">{documentName(documents, quiz.documentId)} · {quiz.about}</span>
          <button className="secondary" type="button" onClick={() => setQuiz(null)}>New quiz</button>
        </div>
        <RunningQuiz quiz={quiz} />
      </>
    );
  }

  return (
    <form className="card" onSubmit={start}>
      <label htmlFor="quiz-doc" style={{ marginTop: 0 }}>Source</label>
      <select id="quiz-doc" required disabled={!documents.length} value={doc?.document_id ?? ""}
        onChange={(event) => setDocumentId(event.target.value)}>
        {documents.map((item) => <option key={item.document_id} value={item.document_id}>{item.filename || item.document_id}</option>)}
        {!documents.length && <option value="">No sources yet</option>}
      </select>
      <label htmlFor="quiz-mode">Questions about</label>
      <select id="quiz-mode" value={effectiveMode}
        onChange={(event) => setMode(event.target.value as QuizMode)}>
        {MODES.map((item) => (
          <option key={item.value} value={item.value} disabled={item.value === "topic" && topics.length < 2}>{item.label}</option>
        ))}
      </select>
      {topicMode && (
        <>
          <label htmlFor="quiz-topic">Topic</label>
          <select id="quiz-topic" value={topics.includes(topic) ? topic : topics[0]} onChange={(event) => setTopic(event.target.value)}>
            {topics.map((title) => <option key={title} value={title}>{title}</option>)}
          </select>
        </>
      )}
      <label htmlFor="quiz-count">Number of questions (1 to 30)</label>
      <input id="quiz-count" type="number" min={1} max={30} required value={count}
        onChange={(event) => setCount(Number(event.target.value))} />
      <div className="actions">
        <button className="primary" type="submit" disabled={!documents.length || task.busy}>Start quiz</button>
      </div>
      <Status status={task.status} />
    </form>
  );
}
