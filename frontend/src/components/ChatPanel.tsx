import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import { parseAnswer, type Inline } from "../format";
import { documentName, useLibrary } from "../library";
import { Status, useTask } from "../task";
import type { Answer, ChatMessage, Citation } from "../types";
import { SendIcon } from "./Icons";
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
      <div className="source-chips">
        {single && <span className="source-from">From {[...names][0]}</span>}
        {citations.map((citation, index) => {
          const label = documentName(documents, citation.document_id) + (citation.page ? `, page ${citation.page}` : "");
          const short = single ? (citation.page ? `page ${citation.page}` : "") : label;
          return (
            <button key={citation.chunk_id} type="button" className="source-chip" title={label}
              aria-expanded={open.has(index)} aria-label={`Source ${index + 1}: ${label}`}
              onClick={() => toggle(index)}>
              {short ? `${index + 1} · ${short}` : index + 1}
            </button>
          );
        })}
      </div>
      {citations.map((citation, index) => open.has(index) && (
        <div key={citation.chunk_id} className="passage">
          <span className="meta">
            {documentName(documents, citation.document_id)}
            {citation.page ? `, page ${citation.page}` : ""}
          </span>
          {citation.text}
          <PdfButton documentId={citation.document_id} page={citation.page} quote={citation.text} />
        </div>
      ))}
    </>
  );
}

function AnswerMessage({ answer }: { answer: Answer }) {
  return (
    <div className="message">
      {answer.insufficient_context ? <p className="notice">{answer.answer}</p> : <AnswerText text={answer.answer} />}
      {answer.citations.length > 0 && <Citations citations={answer.citations} />}
    </div>
  );
}

let nextId = 0;

export function ChatPanel({ active }: { active: boolean }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [loadError, setLoadError] = useState("");
  const clear = useTask();
  const thread = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  // The saved chat (oldest first), once when the panel appears.
  useEffect(() => {
    api<ChatMessage[]>("GET", "/chat")
      .then((messages) => setEntries(messages.flatMap((message) => [
        { kind: "question" as const, id: nextId++, text: message.question },
        { kind: "answer" as const, id: nextId++, answer: message },
      ])))
      .catch((error: Error) => setLoadError(`Could not load the chat: ${error.message}`));
  }, []);

  useEffect(() => {
    if (thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [entries]);

  // The box grows with the text, up to its CSS max-height.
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
    const typing = nextId++;
    setEntries((list) => [...list, { kind: "question", id: nextId++, text: trimmed }, { kind: "typing", id: typing }]);
    let reply: Entry;
    try {
      // use_chat_history: a follow-up ("explain that simply") is rewritten with the chat first.
      const answer = await api<Answer>("POST", "/answers", { question: trimmed, limit: 5, use_chat_history: true });
      reply = { kind: "answer", id: typing, answer };
    } catch (error) {
      reply = { kind: "error", id: typing, text: (error as Error).message };
    }
    setEntries((list) => list.map((entry) => (entry.id === typing ? reply : entry)));
    setSending(false);
    input.current?.focus();
  }

  function clearChat() {
    if (!confirm("Clear the whole chat? Your sources and quiz attempts are kept.")) return;
    clear.run("Clearing…", async () => {
      await api("DELETE", "/chat");
      setEntries([]);
    });
  }

  return (
    <main id="chat" className={active ? "panel chat active" : "panel chat"} aria-label="Chat">
      {entries.length > 0 && (
        <div className="chat-tools">
          <Status status={clear.status} />
          <button className="secondary" type="button" onClick={clearChat} disabled={clear.busy}>Clear chat</button>
        </div>
      )}
      <div ref={thread} className="thread">
        <div className="thread-inner" role="log" aria-live="polite">
          {loadError && <p className="notice-error">{loadError}</p>}
          {!entries.length && (
            <div className="welcome">
              <h2>Ask about your sources</h2>
              <p className="meta">Answers use only the documents in your library, with the passages they came from.</p>
              <div className="chips">
                {STARTERS.map((text) => (
                  <button key={text} className="chip" type="button" onClick={() => ask(text)}>{text}</button>
                ))}
              </div>
            </div>
          )}
          {entries.map((entry) =>
            entry.kind === "question" ? (
              <div key={entry.id} className="message user"><p>{entry.text}</p></div>
            ) : entry.kind === "answer" ? (
              <AnswerMessage key={entry.id} answer={entry.answer} />
            ) : entry.kind === "typing" ? (
              <div key={entry.id} className="message typing" role="status" aria-label="Writing an answer">
                <span /><span /><span />
              </div>
            ) : (
              <div key={entry.id} className="message"><p className="notice-error">{entry.text}</p></div>
            ),
          )}
        </div>
      </div>
      <form className="composer" onSubmit={(event: FormEvent) => { event.preventDefault(); ask(question); }}>
        <div className="composer-box">
          <label htmlFor="ask-input" className="sr-only">Your question</label>
          <textarea id="ask-input" ref={input} rows={1} maxLength={4000} required
            placeholder="Ask a question about your sources" value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              // Enter sends; Shift+Enter makes a new line.
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                ask(question);
              }
            }} />
          <button className="icon-button send" type="submit" aria-label="Send" disabled={sending}><SendIcon /></button>
        </div>
      </form>
    </main>
  );
}
