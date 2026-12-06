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
const QUIZ_REPLY = { quiz_id: "quiz-2", questions: [{ question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1" }] };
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


const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));
const statusText = () => screen.queryByText("Writing quiz questions…");

/** Like a real browser: close() gives focus back to the element that was focused at showModal(). */
function restoreFocusOnClose() {
  let opener: Element | null = null;
  const showModal = HTMLDialogElement.prototype.showModal;
  const close = HTMLDialogElement.prototype.close;
  vi.spyOn(HTMLDialogElement.prototype, "showModal").mockImplementation(function (this: HTMLDialogElement) {
    opener = document.activeElement;
    showModal.call(this);
  });
  vi.spyOn(HTMLDialogElement.prototype, "close").mockImplementation(function (this: HTMLDialogElement) {
    close.call(this);
    (opener as HTMLElement | null)?.focus();
  });
}

describe("N1. focus after a quiz starts", () => {
  it("ends on the quiz answer box, not the chat box", async () => {
    restoreFocusOnClose();
    fakeServer({ ...base(), "POST /quiz": { body: QUIZ_REPLY } });
    render(<App />);
    const setup = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    const quiz = await screen.findByRole("main", { name: "Quiz" });
    const answer = await within(quiz).findByLabelText("Your answer");
    await waitFor(() => expect(document.activeElement).toBe(answer));
    await pause(50);
    expect(document.activeElement).toBe(answer);
    expect(document.activeElement).not.toBe(document.getElementById("ask-input"));
  });
});

describe("N2. a stale request must not unlock a newer one", () => {
  async function twoRequests() {
    const first = deferred<Reply>();
    const second = deferred<Reply>();
    const replies = [first, second];
    const calls = fakeServer({ ...base(), "POST /quiz": () => (replies.shift() ?? deferred<Reply>()).promise });
    render(<App />);
    let setup = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(count(calls, "POST /quiz")).toBe(1));
    await userEvent.click(within(setup).getByRole("button", { name: "Cancel" }));
    setup = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(count(calls, "POST /quiz")).toBe(2));
    return { calls, setup, first, second };
  }

  async function expectStillBusy(calls: { route: string }[], setup: HTMLElement) {
    await pause(100);
    expect(within(setup).getByRole("button", { name: "Start quiz" })).toBeDisabled();
    expect(statusText()).toBeInTheDocument();
    fireEvent.submit(within(setup).getByRole("button", { name: "Start quiz" }).closest("form")!);
    await pause(50);
    expect(count(calls, "POST /quiz")).toBe(2);
  }

  it("stays busy when request 1 succeeds late, then shows the quiz from request 2", async () => {
    const { calls, setup, first, second } = await twoRequests();
    first.resolve({ body: { quiz_id: "quiz-1", questions: [{ question: "Old question?", chunk_id: "doc1:0", document_id: "doc1" }] } });
    await expectStillBusy(calls, setup);
    second.resolve({ body: QUIZ_REPLY });
    expect(await screen.findByText("Why does salt dissolve?")).toBeInTheDocument();
    expect(screen.queryByText("Old question?")).not.toBeInTheDocument();
  });

  it("stays busy when request 1 fails late, then shows the quiz from request 2", async () => {
    const { calls, setup, first, second } = await twoRequests();
    first.resolve({ status: 500, body: { detail: "Old failure" } });
    await expectStillBusy(calls, setup);
    expect(screen.queryByText("Old failure")).not.toBeInTheDocument();
    second.resolve({ body: QUIZ_REPLY });
    expect(await screen.findByText("Why does salt dissolve?")).toBeInTheDocument();
  });
});

describe("A1. a late error after close", () => {
  it("is not shown when the dialog opens again", async () => {
    const reply = deferred<Reply>();
    const calls = fakeServer({ ...base(), "POST /quiz": () => reply.promise });
    render(<App />);
    let setup = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(count(calls, "POST /quiz")).toBe(1));
    await userEvent.click(within(setup).getByRole("button", { name: "Cancel" }));
    reply.resolve({ status: 500, body: { detail: "Late boom" } });
    await pause(100);
    setup = await openSetup();
    expect(within(setup).queryByText("Late boom")).not.toBeInTheDocument();
    expect(screen.queryByText("Late boom")).not.toBeInTheDocument();
  });
});

describe("A2. Progress Refresh while loading", () => {
  it("is disabled while /progress is pending", async () => {
    const reply = deferred<Reply>();
    fakeServer({ ...base(), "GET /progress": () => reply.promise });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    expect(await screen.findByText(/Loading/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Refresh/ })).toBeDisabled();
    reply.resolve({ body: [] });
    await waitFor(() => expect(screen.getByRole("button", { name: /Refresh/ })).toBeEnabled());
  });
});

describe("A3. Refresh also updates the due count on the Review badge", () => {
  it("shows the new number after Refresh", async () => {
    let due = 1;
    fakeServer({ ...base(), "GET /due?limit=1": () => ({ body: { items: [], due_count: due, next_due_at: null } }) });
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await goTo("Progress");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(await within(nav).findByLabelText("1 due")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: /Refresh/ })).toBeEnabled());

    due = 7;
    await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    expect(await within(nav).findByLabelText("7 due")).toBeInTheDocument();
  });
});

describe("A4. /progress fails during the normal page load", () => {
  it("still shows the sources and throws no unhandled error", async () => {
    const unhandled: unknown[] = [];
    const listener = (reason: unknown) => { unhandled.push(reason); };
    process.on("unhandledRejection", listener);
    try {
      fakeServer({ ...base(), "GET /progress": { status: 500, body: { detail: "Progress store is down" } } });
      render(<App />);
      expect((await screen.findAllByText("Biology notes.txt")).length).toBeGreaterThan(0);
      await pause(200);
      expect(unhandled).toEqual([]);
    } finally {
      process.off("unhandledRejection", listener);
    }
  });
});

describe("A5. the setup dialog closes", () => {
  it("Cancel closes the dialog", async () => {
    fakeServer(base());
    render(<App />);
    const setup = (await openSetup()) as HTMLDialogElement;
    expect(setup.open).toBe(true);
    await userEvent.click(within(setup).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(setup.open).toBe(false));
  });

  it("the Close button closes the dialog", async () => {
    fakeServer(base());
    render(<App />);
    const setup = (await openSetup()) as HTMLDialogElement;
    await userEvent.click(within(setup).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(setup.open).toBe(false));
  });

  it("Escape closes the dialog (the browser closes it; the page must stay in step)", async () => {
    fakeServer(base());
    render(<App />);
    const setup = (await openSetup()) as HTMLDialogElement;
    fireEvent(setup, new Event("cancel", { cancelable: true }));
    setup.close();
    await waitFor(() => expect(setup.open).toBe(false));
    // opening again must work: the page state says "closed", so a new click opens it
    await userEvent.click(screen.getByRole("button", { name: "Practice quiz" }));
    await waitFor(() => expect(setup.open).toBe(true));
  });
});
