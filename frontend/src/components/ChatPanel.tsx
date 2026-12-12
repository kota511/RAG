import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import { parseAnswer, type Inline } from "../format";
import { documentName, useLibrary, useModules } from "../library";
import { Status, useTask } from "../task";
import type { Answer, ChatMessage, Citation } from "../types";
import { ConfirmDialog } from "./ConfirmDialog";
import { ArrowUpIcon, EraserIcon, Logo, LogoTile, SparklesIcon } from "./Icons";
import { PdfButton } from "./PdfButton";

const STARTERS = ["What are the main ideas?", "Explain the key terms simply.", "What should I remember for an exam?"];

type Entry =
  | { kind: "question"; id: number; text: string }
  | { kind: "answer"; id: number; answer: Answer }
  | { kind: "typing"; id: number }
  | { kind: "error"; id: number; text: string };

function Parts({ parts }: { parts: Inline[] }) {
  return <>{parts.map((part, index) => (part.bold ? <strong key={index}>{part.text}</strong> : part.text))}</>;
}

/** Answer text with paragraphs, lists and bold. React renders it as text: model HTML never runs. */
export function AnswerText({ text }: { text: string }) {
  return (
    <div className="answer-text">
      {parseAnswer(text).map((block, index) =>
        block.kind === "p" ? (
          <p key={index}><Parts parts={block.parts} /></p>
        ) : block.kind === "ol" ? (
          <ol key={index} start={block.start}>{block.items.map((item, i) => <li key={i}><Parts parts={item} /></li>)}</ol>
        ) : (
          <ul key={index}>{block.items.map((item, i) => <li key={i}><Parts parts={item} /></li>)}</ul>
        ),
      )}
    </div>
  );
}

function Citations({ citations }: { citations: Citation[] }) {
  const { documents } = useLibrary();
  const [open, setOpen] = useState<Set<number>>(new Set());
  const toggle = (index: number) => setOpen((shown) => {
    const next = new Set(shown);
    if (!next.delete(index)) next.add(index);
    return next;
  });
  const names = new Set(citations.map((citation) => documentName(documents, citation.document_id)));
  // One source: name it once, and the chips show only their number and page.
  const single = names.size === 1;
  return (
    <>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {single && <span className="text-xs text-slate-400">From {[...names][0]}</span>}
        {citations.map((citation, index) => {
          const label = documentName(documents, citation.document_id) + (citation.page ? `, page ${citation.page}` : "");
          const short = single ? (citation.page ? `page ${citation.page}` : "") : label;
          const shown = open.has(index);
          return (
            <button key={citation.chunk_id} type="button" title={label}
              aria-expanded={shown} aria-label={`Source ${index + 1}: ${label}`} onClick={() => toggle(index)}
              className={`inline-flex max-w-full items-center justify-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-semibold transition-colors ${shown
                ? "border-accent-500/40 bg-accent-500/10 text-accent-400 shadow-glow"
                : "border-ink-600 bg-ink-800 text-slate-300 hover:bg-ink-700"}`}>
              <span className={`flex h-4 w-4 flex-none items-center justify-center rounded-full text-[10px] ${shown ? "bg-accent-500/20" : "bg-ink-700"}`}>{index + 1}</span>
              {short && <span className="truncate">{short}</span>}
            </button>
          );
        })}
      </div>
      {citations.map((citation, index) => open.has(index) && (
        <div key={citation.chunk_id} className="mt-3 rounded-lg border border-ink-600 bg-ink-800 p-4 text-sm">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold text-slate-400">
              Source {index + 1} · {documentName(documents, citation.document_id)}{citation.page ? ` · page ${citation.page}` : ""}
            </span>
            <PdfButton documentId={citation.document_id} page={citation.page} quote={citation.text} />
          </div>
          <p className="whitespace-pre-line text-slate-300">{citation.text}</p>
        </div>
      ))}
    </>
  );
}

function AnswerMessage({ answer }: { answer: Answer }) {
  const sources = new Set(answer.citations.map((citation) => citation.document_id)).size;
  return (
    <div className="flex items-start gap-4">
      <LogoTile small />
      <div className="min-w-0 flex-1 wrap-anywhere">
        <p className="mb-2 text-xs font-semibold text-slate-400">
          Shu{sources > 0 && ` · from ${sources} ${sources === 1 ? "source" : "sources"}`}
        </p>
        {answer.insufficient_context
          ? <p className="rounded-lg border border-partial/30 bg-partial/10 px-4 py-3 text-sm text-slate-200">{answer.answer}</p>
          : <AnswerText text={answer.answer} />}
        {answer.citations.length > 0 && <Citations citations={answer.citations} />}
      </div>
    </div>
  );
}

let nextId = 0;

export function ChatPanel({ hidden }: { hidden: boolean }) {
  const { reload } = useLibrary();
  const { moduleId } = useModules();
  const [entries, setEntries] = useState<Entry[]>([]);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [asking, setAsking] = useState(false);  // the Clear chat dialog is open
  const clear = useTask();
  const thread = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const stick = useRef(false);  // set before a change if the user was near the bottom

  const nearBottom = () => !thread.current || thread.current.scrollHeight - thread.current.scrollTop - thread.current.clientHeight <= 80;

  // The saved chat (oldest first), once when the panel appears.
  useEffect(() => {
    api<ChatMessage[]>("GET", "/chat")
      .then((messages) => { stick.current = messages.length > 0; setEntries((asked) => [...messages.flatMap((message) => [
        { kind: "question" as const, id: nextId++, text: message.question },
        { kind: "answer" as const, id: nextId++, answer: message },
      ]), ...asked]); })  // a question asked before the chat arrived stays, below it
      .catch((error: Error) => setLoadError(`Could not load the chat: ${error.message}`));
  }, []);

  useEffect(() => {
    if (stick.current && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
    stick.current = false;
  }, [entries]);

  // The box grows with the text, up to its max height.
  useEffect(() => {
    if (!input.current) return;
    input.current.style.height = "auto";
    input.current.style.height = `${input.current.scrollHeight}px`;
  }, [question]);

  async function ask(text: string) {
    const trimmed = text.trim();
    if (!trimmed || sending) return;
    setSending(true);
    setQuestion("");
    stick.current = nearBottom();
    const typing = nextId++;
    setEntries((list) => [...list, { kind: "question", id: nextId++, text: trimmed }, { kind: "typing", id: typing }]);
    let reply: Entry;
    try {
      // use_chat_history: a follow-up ("explain that simply") is rewritten with the chat first.
      const answer = await api<Answer>("POST", "/answers", { question: trimmed, limit: 8, use_chat_history: true, module_id: moduleId ?? undefined });
      reply = { kind: "answer", id: typing, answer };
      reload();  // today's AI usage
    } catch (error) {
      reply = { kind: "error", id: typing, text: (error as Error).message };
      setQuestion((now) => now || text);  // the question stays in the box to send again
    }
    stick.current = nearBottom();
    setEntries((list) => list.map((entry) => (entry.id === typing ? reply : entry)));
    setSending(false);
    input.current?.focus();
  }

  function clearChat() {
    setAsking(false);
    clear.run("Clearing…", async () => {
      await api("DELETE", "/chat");
      setEntries([]);
    });
  }

  return (
    <div className={hidden ? "hidden" : "flex min-h-0 flex-1 flex-col"}>
      <div className="flex h-14 flex-none items-center justify-between gap-4 border-b border-ink-700 px-6">
        <div className="flex items-center gap-2">
          <SparklesIcon className="text-accent-500" />
          <h1 className="text-sm font-semibold text-slate-200">Ask your sources</h1>
        </div>
        <div className="flex items-center gap-4">
          <Status status={clear.status} />
          {entries.length > 0 && (
            <button type="button" onClick={() => setAsking(true)} disabled={clear.busy}
              className="flex items-center gap-1.5 text-xs font-semibold text-slate-400 transition-colors hover:text-white disabled:opacity-50">
              <EraserIcon size={14} /> Clear chat
            </button>
          )}
        </div>
      </div>
      <div ref={thread} className="min-h-0 flex-1 overflow-y-auto px-4 py-8 sm:px-6">
        <div className="mx-auto max-w-3xl space-y-8" role="log" aria-live="polite">
          {loadError && <p className="text-sm text-wrong">{loadError}</p>}
          {!entries.length && (
            <div className="flex flex-col items-center pt-[10vh] text-center">
              <span className="flex h-14 w-14 items-center justify-center rounded-2xl border border-ink-600 bg-ink-800 shadow-glow"><Logo size={28} /></span>
              <h2 className="mt-6 font-display text-3xl font-extrabold tracking-tight text-white">Ask about your sources</h2>
              <p className="mt-3 max-w-md text-sm text-slate-400">Answers use only the documents in your knowledge base, with the passages they came from.</p>
              <div className="mt-8 flex flex-wrap justify-center gap-2">
                {STARTERS.map((text) => (
                  <button key={text} type="button" onClick={() => ask(text)}
                    className="rounded-lg border border-ink-600 bg-ink-800 px-4 py-2 text-sm text-slate-300 transition-colors hover:border-accent-500/40 hover:text-white">
                    {text}
                  </button>
                ))}
              </div>
            </div>
          )}
          {entries.map((entry) =>
            entry.kind === "question" ? (
              <div key={entry.id} className="flex justify-end">
                <p className="max-w-[80%] rounded-2xl rounded-tr-sm border border-ink-600 bg-ink-700 px-5 py-3 text-sm whitespace-pre-line wrap-anywhere text-slate-100">{entry.text}</p>
              </div>
            ) : entry.kind === "answer" ? (
              <AnswerMessage key={entry.id} answer={entry.answer} />
            ) : entry.kind === "typing" ? (
              <div key={entry.id} className="flex items-center gap-4">
                <LogoTile small />
                <div className="typing flex gap-1.5" role="status" aria-label="Writing an answer"><span /><span /><span /></div>
              </div>
            ) : (
              <p key={entry.id} className="rounded-lg border border-wrong/30 bg-wrong/10 px-4 py-3 text-sm wrap-anywhere text-wrong">{entry.text}</p>
            ),
          )}
        </div>
      </div>
      <form className="flex-none px-4 pt-2 pb-6 sm:px-6" onSubmit={(event: FormEvent) => { event.preventDefault(); ask(question); }}>
        <div className="mx-auto max-w-3xl">
          <div className="relative rounded-xl border border-ink-600 bg-ink-800 transition-all focus-within:border-accent-500 focus-within:shadow-glow-strong">
            <label htmlFor="ask-input" className="sr-only">Your question</label>
            <textarea id="ask-input" ref={input} rows={1} maxLength={4000} required
              placeholder="Ask about your sources" value={question}
              onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={(event) => {
                // Enter sends; Shift+Enter makes a new line.
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  ask(question);
                }
              }}
              className="block max-h-48 w-full resize-none bg-transparent py-4 pr-14 pl-4 text-sm text-white outline-none placeholder:text-slate-400" />
            <button type="submit" aria-label="Send" disabled={sending}
              className="tap absolute right-2 bottom-2 flex h-10 w-10 items-center justify-center rounded-lg bg-accent-500 text-ink-900 shadow-glow transition-colors hover:bg-accent-400 disabled:opacity-50">
              <ArrowUpIcon size={18} />
            </button>
          </div>
          {entries.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 px-1 text-xs font-medium text-slate-400">
              <span>Try:</span>
              {STARTERS.slice(0, 2).map((text) => (
                <button key={text} type="button" className="hover:text-accent-400" onClick={() => ask(text)}>{text}</button>
              ))}
            </div>
          )}
        </div>
      </form>
      {asking && (
        <ConfirmDialog title="Clear chat" action="Clear chat" onConfirm={clearChat} onCancel={() => setAsking(false)}>
          <p>Clear the whole chat? Your sources and quiz attempts are kept.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
