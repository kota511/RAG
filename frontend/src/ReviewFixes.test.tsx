import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const doc = (id: string, filename: string) => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
});
const DOCUMENTS = [doc("doc1", "Biology notes.txt")];
// 21 sources. Letters, not numbers, so no name contains "20".
const MANY = Array.from({ length: 21 }, (_, i) => doc(`d${i}`, `Notes ${String.fromCharCode(65 + i)}`));
const PROGRESS_ROW = {
  document_id: "doc1", filename: "Biology notes.txt", chunk_count: 2, covered_chunks: 1, coverage: 0.5, mastery: 0.5,
  questions_mastered: 1, questions_to_review: 1, weak_parts: 1, topics: [],
};
const QUIZ_REPLY = { questions: [{ question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1" }] };
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown) => Reply | Promise<Reply>);

/** A fake server like the one in App.test.tsx, but a handler may return a promise to hold a reply back. */
function fakeServer(routes: Record<string, Handler>) {
  const calls: { route: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ route, body });
    const found = routes[route];
    const reply = typeof found === "function" ? await found(body) : found ?? { status: 404, body: { detail: "Not found" } };
    return new Response(reply.status === 204 ? null : JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

const base = (documents: unknown[] = DOCUMENTS): Record<string, Handler> => ({
  "GET /account": { body: ACCOUNT }, "GET /documents": { body: documents }, "GET /chat": { body: [] },
  "GET /progress": { body: [] }, "GET /due?limit=1": { body: EMPTY_DUE }, "GET /due?limit=50": { body: EMPTY_DUE },
});
const count = (calls: { route: string }[], route: string) => calls.filter((call) => call.route === route).length;
const goTo = (name: "Review" | "Progress") =>
  userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("button", { name: new RegExp(`^${name}`) }));

async function openSetup() {
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  return screen.getByRole("dialog", { name: "New practice quiz" });
}

describe("A. a quiz that arrives after the setup dialog was closed", () => {
  async function startThenClose(close: (setup: HTMLElement) => Promise<void> | void) {
    const reply = deferred<Reply>();
    const calls = fakeServer({ ...base(), "POST /quiz": () => reply.promise });
    render(<App />);
    const setup = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(count(calls, "POST /quiz")).toBe(1));
    await close(setup);
    await goTo("Review");
    expect(await screen.findByRole("heading", { name: "Review" })).toBeInTheDocument();
    reply.resolve({ body: QUIZ_REPLY });
    await new Promise((done) => setTimeout(done, 100));  // give the late reply time to act
  }

  it("shows no quiz and stays on Review after Cancel", async () => {
    await startThenClose(() => userEvent.click(screen.getByRole("button", { name: "Cancel" })));
    expect(screen.queryByRole("main", { name: "Quiz" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Review" })).toBeInTheDocument();
  });

  it("shows no quiz and stays on Review after Escape closes the dialog", async () => {
    // jsdom has no Escape handling for <dialog>: do what a browser does, a cancel event and then close.
    await startThenClose((setup) => {
      const dialog = setup as HTMLDialogElement;
      fireEvent(dialog, new Event("cancel", { cancelable: true }));
      dialog.close();
    });
    expect(screen.queryByRole("main", { name: "Quiz" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Review" })).toBeInTheDocument();
  });
});

describe("B. an old error in the setup dialog", () => {
  it("is gone after the dialog is closed and opened again", async () => {
    fakeServer({ ...base(), "POST /quiz": { status: 500, body: { detail: "Boom failure" } } });
    render(<App />);
    let setup = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    expect(await within(setup).findByText("Boom failure")).toBeInTheDocument();

    await userEvent.click(within(setup).getByRole("button", { name: "Cancel" }));
    setup = await openSetup();
    expect(within(setup).queryByText("Boom failure")).not.toBeInTheDocument();
  });
});

describe("C. the Progress view", () => {
  it("C1: has a Refresh button that asks for /progress again", async () => {
    const calls = fakeServer({ ...base(), "GET /progress": { body: [PROGRESS_ROW] } });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    await screen.findByText(/1 of 2 parts quizzed/);
    await new Promise((done) => setTimeout(done, 50));
    const before = count(calls, "GET /progress");
    await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await waitFor(() => expect(count(calls, "GET /progress")).toBe(before + 1));
  });

  it("C2: shows a loading status while /progress is pending", async () => {
    const reply = deferred<Reply>();
    fakeServer({ ...base(), "GET /progress": () => reply.promise });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    expect(await screen.findByText(/Loading/)).toBeInTheDocument();
    reply.resolve({ body: [] });
  });

  it("C3: shows the error, not 'No quiz answers yet', when /progress fails", async () => {
    fakeServer({ ...base(), "GET /progress": { status: 500, body: { detail: "Progress store is down" } } });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    expect(await screen.findByText("Progress store is down")).toBeInTheDocument();
    expect(screen.queryByText(/No quiz answers yet/)).not.toBeInTheDocument();
  });

  it("C4: a good Refresh after a failed load shows the rows and drops the error", async () => {
    let fail = true;
    fakeServer({
      ...base(),
      "GET /progress": () => (fail ? { status: 500, body: { detail: "Progress store is down" } } : { body: [PROGRESS_ROW] }),
    });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    expect(await screen.findByText("Progress store is down")).toBeInTheDocument();

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    expect(await screen.findByText(/1 of 2 parts quizzed/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Progress store is down")).not.toBeInTheDocument());
  });

  it("C5 (guard): an empty result still says 'No quiz answers yet'", async () => {
    fakeServer(base());
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    expect(await screen.findByText(/No quiz answers yet/)).toBeInTheDocument();
  });
});

describe("D. at most 20 sources in one quiz", () => {
  async function openWithTicked(total: number) {
    const calls = fakeServer({ ...base(MANY), "POST /quiz": { body: QUIZ_REPLY } });
    render(<App />);
    const setup = await openSetup();
    await within(setup).findByRole("checkbox", { name: "Notes U" });
    for (let i = 1; i < total; i++) {  // the first source is ticked by default
      await userEvent.click(within(setup).getByRole("checkbox", { name: `Notes ${String.fromCharCode(65 + i)}` }));
    }
    return { calls, setup };
  }

  it("with 21 ticked: Start is disabled, a message names 20, and a forced submit sends nothing", async () => {
    const { calls, setup } = await openWithTicked(21);
    expect(within(setup).getAllByRole("checkbox").filter((box) => (box as HTMLInputElement).checked)).toHaveLength(21);
    const start = within(setup).getByRole("button", { name: "Start quiz" });
    expect(start).toBeDisabled();
    expect(within(setup).getByText(/20/)).toBeInTheDocument();

    fireEvent.submit(start.closest("form")!);
    await new Promise((done) => setTimeout(done, 100));
    expect(count(calls, "POST /quiz")).toBe(0);
  });

  it("with 20 ticked (guard): Start is enabled", async () => {
    const { setup } = await openWithTicked(20);
    expect(within(setup).getByRole("button", { name: "Start quiz" })).toBeEnabled();
  });
});

describe("E. Review shows the time of an attempt", () => {
  it("shows hours and minutes, not only the day", async () => {
    const item = {
      question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0, answer: "no idea",
      feedback: "", attempted_at: "2026-11-28T14:45:00Z", attempt_count: 2, missing_points: [],
    };
    fakeServer({ ...base(), "GET /due?limit=50": { body: { items: [item], due_count: 1, next_due_at: null } } });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Review");
    expect(await screen.findByText("Why does salt dissolve?")).toBeInTheDocument();
    expect(screen.getByText(/\d{1,2}[:.]45/)).toBeInTheDocument();
  });
});
