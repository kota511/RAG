import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api } from "../api";
import { percent } from "../format";
import { documentName, useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { QuizDepth, QuizItem, QuizMode, Score } from "../types";
import { Evidence, GRADE_LOOK, GradingCard, ScoreBadge } from "./GradingCard";
import { CloseIcon, PlayIcon, RetryIcon } from "./Icons";

const MODES: { value: QuizMode; label: string; hint: string }[] = [
  { value: "spread", label: "Whole source", hint: "Questions spread over the whole source, from start to end." },
  { value: "deep", label: "Not done yet", hint: "The next parts you have never answered, in reading order." },
  { value: "weak", label: "Weak spots", hint: "The parts you got wrong or partly right." },
  { value: "topic", label: "One topic", hint: "All questions from one topic or chapter of one source." },
];

const WHY_OFF = {
  deep: "Every part is covered already.",
  weak: "No wrong or partly right answers yet.",
} as const;

const DEPTHS: { value: QuizDepth; label: string }[] = [
  { value: "mixed", label: "Mixed" },
  { value: "facts", label: "Key facts" },
  { value: "why", label: "Why and how" },
  { value: "apply", label: "Apply it" },
];

// "full": one question per part the quiz uses (the server stops at 20 parts).
// The server takes at most this many sources in one quiz (it uses at most 20 parts).
const MAX_QUIZ_SOURCES = 20;

// The running quiz's answer box: the setup dialog focuses it after a quiz starts.
const ANSWER_ID = "quiz-answer";

const SIZES = [
  { value: "5", label: "Quick", count: "5 questions" },
  { value: "10", label: "Standard", count: "10 questions" },
  { value: "full", label: "Full", count: "1 per part" },
];

export interface Quiz {
  id: number;
  documentIds: string[];
  about: string;
  questions: QuizItem[];
}

let nextQuizId = 0;

/** One choice in a grid of radio buttons, drawn as a tile. */
function Choice({ name, checked, disabled = false, bare = false, onChange, children }: {
  name: string; checked: boolean; disabled?: boolean; bare?: boolean; onChange: () => void; children: React.ReactNode;
}) {
  return (
    <label className={`flex items-center gap-2 rounded-lg border py-2.5 text-sm font-semibold has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent-500 ${bare ? "px-2 sm:px-3" : "px-3"} ${disabled
      ? "cursor-not-allowed border-ink-700 text-slate-500"
      : checked ? "border-accent-500 bg-accent-500/10 text-white" : "border-ink-600 text-slate-300 hover:bg-ink-700"}`}>
      <input type="radio" name={name} checked={checked} disabled={disabled} onChange={onChange} className={bare ? "sr-only" : "accent-accent-500"} />
      {children}
    </label>
  );
}

/** A styled topic list (not a native select). Keys work on the button and on the list. */
function TopicPicker({ topics, value, onPick }: { topics: string[]; value: string; onPick: (topic: string) => void }) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  function pick(topic: string) {
    onPick(topic);
    setOpen(false);
  }
  function onKeyDown(event: KeyboardEvent) {
    if (!open) return;  // closed: the button opens with a normal click
    const move = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (move) setActive((active + move + topics.length) % topics.length);
    else if (event.key === "Enter" || event.key === " ") pick(topics[active]);
    else if (event.key === "Escape") setOpen(false);  // the cancelled key keeps the modal dialog open
    else return;
    event.preventDefault();
  }
  return (
    <div className="relative mt-2" onKeyDown={onKeyDown}>
      <button type="button" className="field flex items-center justify-between text-left" aria-haspopup="listbox" aria-expanded={open}
        onClick={() => { setActive(Math.max(0, topics.indexOf(value))); setOpen(!open); }}>
        <span className="truncate">{value}</span><span aria-hidden="true">▾</span>
      </button>
      {open && (
        <ul role="listbox" aria-label="Topic" className="panel-card absolute z-10 mt-1 max-h-48 w-full overflow-y-auto p-1">
          {topics.map((title, i) => (
            <li key={title} role="option" aria-selected={title === value} onClick={() => pick(title)}
              className={`flex min-h-11 cursor-pointer items-center rounded-md px-3 py-2.5 text-sm text-slate-200 ${i === active ? "bg-ink-700" : ""} ${title === value ? "font-semibold text-white" : ""}`}>
              {title}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The "New practice quiz" dialog. */
export function QuizSetup({ open, onClose, onStart }: { open: boolean; onClose: () => void; onStart: (quiz: Quiz) => void }) {
  const { documents, progress, reload } = useLibrary();
  const dialog = useRef<HTMLDialogElement>(null);
  const [picked, setPicked] = useState<string[] | null>(null);  // null: not touched yet, so the first source
  const [mode, setMode] = useState<QuizMode>("spread");
  const [topic, setTopic] = useState("");
  const [size, setSize] = useState("5");
  const [depth, setDepth] = useState<QuizDepth>("mixed");
  const task = useTask();
  const closes = useRef(0);  // counts closes: a quiz that arrives after a close is ignored
  const focusAnswer = useRef(false);

  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open) {
      closes.current++;
      task.clear();  // an old error or "Writing…" must not show when the dialog opens again
      if (dialog.current?.open) dialog.current.close();  // close() gives focus back to the opening button ...
      if (focusAnswer.current) document.getElementById(ANSWER_ID)?.focus();  // ... so focus the answer after it
      focusAnswer.current = false;
    }
  }, [open, task.clear]);

  // Keep the chosen sources valid when the list changes (first load, a delete).
  const chosen = (picked ?? documents.slice(0, 1).map((item) => item.document_id))
    .filter((id) => documents.some((item) => item.document_id === id));
  const single = chosen.length === 1 ? documents.find((item) => item.document_id === chosen[0]) : undefined;
  const topics = single?.topics ?? [];
  const tooMany = chosen.length > MAX_QUIZ_SOURCES;
  const topicOff = topics.length < 2;
  const topicMode = mode === "topic" && !topicOff;  // one topic is the same as the whole source
  const rows = chosen.map((id) => progress.find((row) => row.document_id === id));
  const off: Partial<Record<QuizMode, string>> = {};
  if (!rows.some((row) => row && row.weak_parts > 0)) off.weak = WHY_OFF.weak;
  if (!rows.some((row) => !row || row.covered_chunks < row.chunk_count)) off.deep = WHY_OFF.deep;
  const effectiveMode: QuizMode = (mode === "topic" && !topicMode) || off[mode] ? "spread" : mode;
  const shownTopic = topics.includes(topic) ? topic : topics[0];

  function toggle(id: string) {
    setPicked(chosen.includes(id) ? chosen.filter((item) => item !== id) : [...chosen, id]);
  }

  function start(event: FormEvent) {
    event.preventDefault();
    if (!chosen.length || tooMany || task.busy) return;
    const startedAt = closes.current;
    task.run("Writing quiz questions…", async () => {
      const result = await api<{ questions: QuizItem[] }>("POST", "/quiz", {
        document_ids: chosen,
        count: size === "full" ? null : Number(size),
        mode: effectiveMode,
        topic: topicMode ? shownTopic : null,
        depth,
      });  // closed meanwhile: task.clear() already made this run stale, so its error is not shown
      if (startedAt !== closes.current) return;  // closed meanwhile: no quiz, no view change
      const about = topicMode ? shownTopic : MODES.find((item) => item.value === effectiveMode)!.label.toLowerCase();
      focusAnswer.current = true;
      onStart({ id: nextQuizId++, documentIds: chosen, about, questions: result.questions });
      reload();  // today's AI usage
    });
  }

  return (
    // A click on the dimmed backdrop lands on the dialog itself and closes it.
    <dialog ref={dialog} className="modal" aria-labelledby="quiz-setup-title" onClose={onClose}
      onClick={(event) => event.target === dialog.current && onClose()}>
      <form onSubmit={start}>
        <div className="flex items-center justify-between px-6 pt-6">
          <h2 id="quiz-setup-title" className="font-display text-xl font-bold text-white">New practice quiz</h2>
          <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><CloseIcon size={18} /></button>
        </div>
        <div className="max-h-[70vh] space-y-5 overflow-y-auto px-6 py-5">
          <fieldset>
            <legend className="caps">Sources</legend>
            <div className="mt-2 max-h-40 space-y-1 overflow-y-auto">
              {documents.map((item) => (
                <label key={item.document_id} className="flex items-center gap-3 rounded-lg px-2 py-2 text-sm text-slate-200 hover:bg-ink-700">
                  <input type="checkbox" checked={chosen.includes(item.document_id)} onChange={() => toggle(item.document_id)}
                    className="h-4 w-4 accent-accent-500" />
                  <span className="truncate">{item.filename || item.document_id}</span>
                </label>
              ))}
            </div>
            {tooMany && <p className="mt-2 text-xs text-wrong" role="alert">{`One quiz takes at most ${MAX_QUIZ_SOURCES} sources. Untick some.`}</p>}
          </fieldset>
          <fieldset>
            <legend className="caps">Questions about</legend>
            <div className="mt-2 grid grid-cols-2 gap-2">
              {MODES.map((item) => (
                <Choice key={item.value} name="quiz-mode" checked={effectiveMode === item.value}
                  disabled={item.value === "topic" ? topicOff : !!off[item.value]} onChange={() => setMode(item.value)}>
                  {item.label}
                </Choice>
              ))}
            </div>
            <p className="mt-2 text-xs text-slate-400">
              {MODES.find((item) => item.value === effectiveMode)!.hint}
              {chosen.length > 1 && " One topic needs a single source."}
            </p>
            {(["weak", "deep"] as const).filter((key) => off[key]).map((key) => (
              <p key={key} className="mt-1 text-xs text-slate-400">{MODES.find((item) => item.value === key)!.label}: {off[key]}</p>
            ))}
            {chosen.length === 1 && topicOff && <p className="mt-1 text-xs text-slate-400">One topic needs a source with 2 or more topics.</p>}
          </fieldset>
          {topicMode && (
            <div>
              <span className="caps">Topic</span>
              <TopicPicker topics={topics} value={shownTopic} onPick={setTopic} />
            </div>
          )}
          <fieldset>
            <legend className="caps">Kind of questions</legend>
            <div className="mt-2 grid grid-cols-2 gap-2">
              {DEPTHS.map((item) => (
                <Choice key={item.value} name="quiz-depth" checked={depth === item.value} onChange={() => setDepth(item.value)}>{item.label}</Choice>
              ))}
            </div>
          </fieldset>
          <fieldset>
            <legend className="caps">Length</legend>
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
              {SIZES.map((item) => (
                <Choice key={item.value} name="quiz-size" bare checked={size === item.value} onChange={() => setSize(item.value)}>
                  <span className="min-w-0"><span className="block">{item.label}</span><span className="block text-xs font-normal text-slate-400">{item.count}</span></span>
                </Choice>
              ))}
            </div>
            {size === "full" && <p className="mt-2 text-xs text-slate-400">One question for each part the quiz uses, up to 20.</p>}
          </fieldset>
        </div>
        <div className="flex items-center justify-end gap-3 border-t border-ink-700 px-6 py-4">
          <div className="mr-auto"><Status status={task.status} /></div>
          <button type="button" className="btn-secondary border-transparent" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn-primary" disabled={!chosen.length || tooMany || task.busy}><PlayIcon size={14} /> Start quiz</button>
        </div>
      </form>
    </dialog>
  );
}

/** After a quiz: the counts, how far each source now is, and every answer. */
function Summary({ quiz, scores, answers, onRetryAll, onNew }: {
  quiz: Quiz; scores: Score[]; answers: string[]; onRetryAll: () => void; onNew: () => void;
}) {
  const { documents, progress } = useLibrary();
  const rows = progress.filter((row) => quiz.documentIds.includes(row.document_id));
  const count = (score: Score) => scores.filter((value) => value === score).length;
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="flex flex-wrap items-end justify-between gap-6 border-b border-ink-700 px-6 pt-8 pb-6 sm:px-8">
        <div>
          <h2 className="font-display text-3xl font-extrabold tracking-tight text-white">Quiz finished</h2>
          <p className="mt-1.5 text-sm text-slate-400">{quiz.about} · {quiz.questions.length} questions</p>
        </div>
        <div className="flex gap-3">
          <button type="button" className="btn-secondary" onClick={onRetryAll}><RetryIcon size={14} /> Retry the whole quiz</button>
          <button type="button" className="btn-primary" onClick={onNew}>New quiz</button>
        </div>
      </div>
      <div className="max-w-4xl space-y-6 px-6 py-6 sm:px-8">
        <p className="sr-only">Quiz finished: {count(2)} correct, {count(1)} partly right, {count(0)} wrong.</p>
        <div className="grid grid-cols-3 gap-3" aria-hidden="true">
          {([2, 1, 0] as Score[]).map((score) => (
            <div key={score} className="panel-card p-4">
              <ScoreBadge score={score} />
              <p className="mt-3 font-display text-4xl font-extrabold text-white">{count(score)}</p>
            </div>
          ))}
        </div>
        {rows.map((row) => (
          <div key={row.document_id} className="panel-card flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4 text-sm">
            <span className="text-slate-400">{rows.length > 1 ? documentName(documents, row.document_id) : "This source"} now</span>
            <span className="font-semibold text-white">{percent(row.coverage)} covered</span>
            <span className="font-semibold text-white">{percent(row.mastery)} mastered</span>
          </div>
        ))}
        <p className="text-sm text-slate-400">Wrong and partly right questions come back in Review.</p>
        <h3 className="font-display text-lg font-bold text-white">Your answers</h3>
        <ol className="space-y-2">
          {quiz.questions.map((item, i) => (
            <ReviewedQuestion key={i} item={item} index={i} score={scores[i] ?? 0} answer={answers[i] ?? ""} />
          ))}
        </ol>
      </div>
    </div>
  );
}

/** One finished question: your answer and grade, with its source and a second try on request. */
function ReviewedQuestion({ item, index, score, answer }: { item: QuizItem; index: number; score: Score; answer: string }) {
  const [showSource, setShowSource] = useState(false);
  const [retry, setRetry] = useState(false);
  return (
    <li className="panel-card p-4">
      {retry ? (
        <GradingCard item={item} documentId={item.document_id} heading={`Question ${index + 1} · try again`} />
      ) : (
        <>
          <div className="flex items-start gap-4">
            <span className="mt-0.5 w-5 font-display text-sm font-bold text-slate-400">{index + 1}</span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-white">{item.question}</p>
              <p className="mt-1 text-sm text-slate-400">Your answer: {answer || "(empty)"}</p>
            </div>
            <ScoreBadge score={score} />
          </div>
          <div className="mt-3 flex gap-4 pl-9">
            {!showSource && <button type="button" className="link-btn" onClick={() => setShowSource(true)}>Show source</button>}
            <button type="button" className="link-btn" onClick={() => setRetry(true)}>Try again</button>
          </div>
          {showSource && <div className="mt-3 pl-9"><Evidence chunkId={item.chunk_id} documentId={item.document_id} quote={item.quote} /></div>}
        </>
      )}
    </li>
  );
}

/** A running quiz in the workspace: one question at a time, then the summary. */
export function QuizView({ quiz, onEnd, onNew }: { quiz: Quiz; onEnd: () => void; onNew: () => void }) {
  const { documents } = useLibrary();
  const [round, setRound] = useState(0);  // "Retry the whole quiz" starts a new round
  const [index, setIndex] = useState(0);
  const [attempt, setAttempt] = useState(0);  // "Try again" on one question
  const [scores, setScores] = useState<Score[]>([]);
  const [answers, setAnswers] = useState<string[]>([]);
  const total = quiz.questions.length;
  const names = quiz.documentIds.map((id) => documentName(documents, id)).join(", ");

  function end() {
    if (index < total && !confirm("End this quiz? The answers you checked are saved.")) return;
    onEnd();
  }

  const item = quiz.questions[index];
  const where = item && [
    quiz.documentIds.length > 1 && documentName(documents, item.document_id),
    item.page && `page ${item.page}`, item.topic,
  ].filter(Boolean).join(" · ");
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-14 flex-none items-center justify-between gap-4 border-b border-ink-700 px-6">
        <div className="flex min-w-0 items-center gap-3 text-sm">
          <span className="font-semibold whitespace-nowrap text-white">Practice quiz</span>
          <span className="truncate text-slate-400">{names} · {quiz.about}</span>
        </div>
        <button type="button" onClick={end}
          className="flex shrink-0 items-center gap-1.5 text-xs font-semibold whitespace-nowrap text-slate-400 hover:text-white">
          <CloseIcon size={14} /> End quiz
        </button>
      </div>
      {index === total ? (
        <Summary quiz={quiz} scores={scores} answers={answers} onNew={onNew}
          onRetryAll={() => { setRound(round + 1); setIndex(0); setScores([]); setAnswers([]); }} />
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-3xl px-6 py-8">
            <div className="flex items-center justify-between gap-4 text-xs font-semibold text-slate-400">
              <span>Question {index + 1} of {total}</span>
              {where && <span className="truncate">{where}</span>}
            </div>
            <div className="mt-2 flex gap-1.5" aria-hidden="true">
              {quiz.questions.map((_, i) => (
                <span key={i} className={`h-1.5 flex-1 rounded-full ${i === index ? "bg-accent-500"
                  : scores[i] !== undefined ? GRADE_LOOK[scores[i]].bar : "bg-ink-600"}`} />
              ))}
            </div>
            <GradingCard key={`${round}-${index}-${attempt}`} item={item} documentId={item.document_id} big answerId={ANSWER_ID}
              onGraded={(score, answer) => {
                setScores((list) => Object.assign([...list], { [index]: score }));
                setAnswers((list) => Object.assign([...list], { [index]: answer }));
              }}
              onRetry={() => setAttempt(attempt + 1)}
              nextLabel={index + 1 === total ? "See results" : "Next question"}
              onNext={() => { setIndex(index + 1); setAttempt(0); }} />
          </div>
        </div>
      )}
    </div>
  );
}
