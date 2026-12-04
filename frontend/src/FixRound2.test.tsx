import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Fix round 2: H2 (new behaviour) and H3-H6 (existing behaviour that must not change).

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const doc = (id: string, filename: string, topics: string[], chunks = 4) => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: chunks, topics, has_file: false,
});
const HISTORY_DOC = doc("doc3", "History.pdf", ["Rome", "Greece", "Egypt"]);
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown, params: URLSearchParams) => Reply | Promise<Reply>);

const NEVER = new Promise<Reply>(() => {});  // a reply that never comes

/** A fake server. A handler may return a promise, so a test can hold a reply back. */
function fakeServer(routes: Record<string, Handler>) {
  const calls: { route: string; body: unknown; params: URLSearchParams }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path, query = ""] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    const params = new URLSearchParams(query);
    calls.push({ route, body, params });
    const found = routes[route];
    const reply = await (typeof found === "function" ? found(body, params) : found ?? { status: 404, body: { detail: "Not found" } });
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

/** A reply that waits until `release` is called. */
function held(reply: Reply) {
  let release!: () => void;
  const promise = new Promise<Reply>((resolve) => { release = () => resolve(reply); });
  return { promise, release };
}

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });

const radio = (setup: HTMLElement, name: string | RegExp) => within(setup).getByRole("radio", { name });
const dialogText = (setup: HTMLElement) => (setup.textContent ?? "").replace(/\s+/g, " ");

const item = (over: Record<string, unknown> = {}) => ({
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0,
  answer: "OLD-ANSWER", feedback: "OLD-FEEDBACK", missing_points: [],
  attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [], ...over,
});
const DOC1 = doc("doc1", "Biology notes.txt", [], 2);

function reviewRoutes(over: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: [DOC1] }, "GET /chat": { body: [] },
    "GET /progress": { body: [] }, "GET /due": { body: EMPTY_DUE }, "GET /history": { body: [] },
    ...over,
  };
}
/** /due with a library count (limit=1) and a Review list (limit=50) that may disagree. */
const dueRoutes = (library: Handler, list: { items: unknown[]; due_count: number }): Record<string, Handler> => ({
  "GET /due": (body, params) => {
    if (params.get("limit") !== "1") return { body: { ...list, next_due_at: null } };
    return typeof library === "function" ? library(body, params) : library;
  },
});
const count = (n: number): Reply => ({ body: { items: [], due_count: n, next_due_at: null } });

const nav = () => screen.getByRole("navigation", { name: "Main" });
async function openReview() {
  await screen.findByRole("button", { name: "Practice quiz" });
  await userEvent.click(within(nav()).getByRole("button", { name: /^Review/ }));
  return screen.findByRole("heading", { name: "Review" });
}
const headerText = () => screen.getByRole("heading", { name: "Review" }).parentElement!.textContent ?? "";
const tab = (name: string) => screen.getByRole("tab", { name });
const filterButton = (name: string) => screen.getByRole("button", { name });

const UNKNOWN = "Questions due for another try.";
const NOTHING = "Nothing due now.";
const LIST = { items: [item({ question: "Due one?" })], due_count: 1 };

describe("H2 the Review header while the due count is unknown", () => {
  const unknownCases: [string, Handler][] = [
    ["the count request has not answered", () => NEVER],
    ["the count request failed", { status: 500, body: { detail: "boom" } }],
  ];

  it.each(unknownCases)("shows the neutral line when %s", async (_label, library) => {
    fakeServer(reviewRoutes(dueRoutes(library, LIST)));
    render(<App />);
    await openReview();
    await screen.findByText("Due one?");
    await settle();
    expect(headerText()).toContain(UNKNOWN);
    expect(headerText()).not.toContain(NOTHING);
    expect(headerText()).not.toMatch(/due now\. Correct/);
  });

  it.each(unknownCases)("shows the neutral line when %s and the list is empty too", async (_label, library) => {
    fakeServer(reviewRoutes(dueRoutes(library, { items: [], due_count: 0 })));
    render(<App />);
    await openReview();
    await settle();
    expect(headerText()).toContain(UNKNOWN);
    expect(headerText()).not.toContain(NOTHING);
  });

  it("shows no badge on the Review button while unknown", async () => {
    fakeServer(reviewRoutes(dueRoutes(() => NEVER, LIST)));
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await settle();
    expect(within(nav()).getByRole("button", { name: "Review" })).toBeInTheDocument();
    expect(within(nav()).queryByLabelText(/due$/)).not.toBeInTheDocument();
  });

  it("the Progress page still opens while the count is unknown", async () => {
    fakeServer(reviewRoutes(dueRoutes({ status: 500, body: { detail: "boom" } }, LIST)));
    render(<App />);
    await screen.findByRole("button", { name: "Practice quiz" });
    await userEvent.click(within(nav()).getByRole("button", { name: "Progress" }));
    expect(await screen.findByRole("heading", { name: "Progress" })).toBeInTheDocument();
    expect(screen.getByText("Questions answered")).toBeInTheDocument();
  });

  it("0 gives 'Nothing due now.' once the count is known", async () => {
    fakeServer(reviewRoutes(dueRoutes(count(0), { items: [], due_count: 0 })));
    render(<App />);
    await openReview();
    await waitFor(() => expect(headerText()).toContain(NOTHING));
    expect(headerText()).not.toContain(UNKNOWN);
  });

  it.each([[1, "1 question"], [3, "3 questions"]])("%i gives the count text", async (n, words) => {
    fakeServer(reviewRoutes(dueRoutes(count(n), LIST)));
    render(<App />);
    await openReview();
    await waitFor(() => expect(headerText()).toContain(`${words} due now. Correct answers come back later, wrong ones sooner.`));
    expect(headerText()).not.toContain(UNKNOWN);
    expect(headerText()).not.toContain(NOTHING);
  });

  it("changes from the neutral line to the count when the count arrives late", async () => {
    const late = held(count(3));
    fakeServer(reviewRoutes(dueRoutes(() => late.promise, LIST)));
    render(<App />);
    await openReview();
    await screen.findByText("Due one?");
    expect(headerText()).toContain(UNKNOWN);
    late.release();
    await waitFor(() => expect(headerText()).toMatch(/3 questions due now/));
    expect(headerText()).not.toContain(UNKNOWN);
  });
});

describe("H3 the Due-tab header uses the library count only", () => {
  it.each([
    [0, 1, NOTHING],
    [0, 7, NOTHING],
    [2, 0, "2 questions due now."],
    [1, 5, "1 question due now."],
  ])("library %i with list due_count %i shows %s", async (library, listCount, expected) => {
    const items = listCount ? [item({ question: "Listed?" })] : [];
    fakeServer(reviewRoutes(dueRoutes(count(library), { items, due_count: listCount })));
    render(<App />);
    await openReview();
    await waitFor(() => expect(headerText()).toContain(expected));
    if (items.length) await screen.findByText("Listed?");
    await settle();
    expect(headerText()).toContain(expected);
  });
});

describe("H4 where the 200 answers note shows", () => {
  const NOTE = "Showing your newest 200 answers.";
  const many = (n: number) => Array.from({ length: n }, (_, i) => item({ question: `Question number ${i}?`, score: (i % 3) as 0 | 1 | 2 }));

  it("shows on All answered, not on Due now", async () => {
    fakeServer(reviewRoutes({ ...dueRoutes(count(1), LIST), "GET /history": { body: many(200) } }));
    render(<App />);
    await openReview();
    await screen.findByText("Due one?");
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Question number 0?");
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it("goes away after switching back to Due now with 200 items loaded", async () => {
    fakeServer(reviewRoutes({ ...dueRoutes(count(1), LIST), "GET /history": { body: many(200) } }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText(NOTE);
    await userEvent.click(tab("Due now"));
    await screen.findByText("Due one?");
    await settle();
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });

  it("shows with a score filter on when exactly 200 items came back", async () => {
    fakeServer(reviewRoutes({ "GET /history": (_b, params) => ({ body: many(params.get("score") === null ? 3 : 200) }) }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Question number 0?");
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
    await userEvent.click(filterButton("Wrong"));
    expect(await screen.findByText(NOTE)).toBeInTheDocument();
  });

  it.each([199, 201])("shows no note for %i items with a filter on", async (n) => {
    fakeServer(reviewRoutes({ "GET /history": (_b, params) => ({ body: many(params.get("score") === null ? 3 : n) }) }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Question number 0?");
    await userEvent.click(filterButton("Correct"));
    await waitFor(() => expect(filterButton("Correct")).toHaveAttribute("aria-pressed", "true"));
    await settle();
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });
});

async function openSetup(source: unknown) {
  fakeServer({
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: [source] }, "GET /chat": { body: [] },
    "GET /progress": { body: [] }, "GET /due": { body: EMPTY_DUE },
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  return screen.getByRole("dialog", { name: "New practice quiz" });
}
const REASON = "One topic needs a source with 2 or more topics.";

describe("H5 the One topic reason matches the disabled state", () => {
  it.each([[0, true], [1, true], [2, false], [3, false]])("with %i topics: reason shown = %s, matching the option", async (n, shown) => {
    const setup = await openSetup(doc("docN", "Source.pdf", ["Rome", "Greece", "Egypt"].slice(0, n)));
    if (shown) expect(radio(setup, "One topic")).toBeDisabled();
    else expect(radio(setup, "One topic")).toBeEnabled();
    expect(dialogText(setup).includes(REASON)).toBe(shown);
  });
});

describe("H6 readable colours (class names only)", () => {
  const READABLE = /^text-(slate-(400|300|200|100|50)|white)$/;
  function colourOf(element: Element | null): string | undefined {
    for (let node = element; node; node = node.parentElement) {
      const found = [...node.classList].find((name) => /^text-(slate|white|wrong|partial|correct|accent)/.test(name));
      if (found) return found;
    }
    return undefined;
  }

  it.each([[0], [1]])("the One topic reason is not dim (%i topics)", async (n) => {
    const setup = await openSetup(doc("docN", "Source.pdf", ["Rome"].slice(0, n)));
    expect(colourOf(within(setup).getByText(REASON))).toMatch(READABLE);
  });

  it.each([["5 questions"], ["10 questions"], ["1 per part"]])("the Length count %s is not dim", async (text) => {
    const setup = await openSetup(HISTORY_DOC);
    expect(colourOf(within(setup).getByText(text))).toMatch(READABLE);
  });
});
