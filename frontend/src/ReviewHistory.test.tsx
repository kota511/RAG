import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
}];

const PASSAGE = "If not, it queries the database, stores the response in cache, and sends it back to the client. "
  + "This caching strategy is called a read-through cache.";
const CHUNK = (id: string, text: string) => ({ document_id: "doc1", chunk_id: id, chunk_index: 0, text, page: null, topic: null });

const item = (over: Record<string, unknown> = {}) => ({
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0,
  answer: "OLD-ANSWER-TEXT", feedback: "OLD-FEEDBACK-TEXT", missing_points: ["OLD-MISSING-POINT"],
  attempted_at: "2026-11-28T14:45:00Z", attempt_count: 2, quote: null, key_points: [], ...over,
});
const DUE_ITEM = item({ quote: "this caching  strategy is called a READ-THROUGH cache", key_points: ["kp one", "kp two"] });
const NEW_GRADE = { score: 2, feedback: "NEW-FEEDBACK-TEXT", missing_points: [] };

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown, params: URLSearchParams) => Reply);

/** A fake server. Routes are matched on method and path only; a handler also gets the query string. */
function fakeServer(routes: Record<string, Handler>) {
  const calls: { route: string; body: unknown; params: URLSearchParams }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path, query = ""] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    const params = new URLSearchParams(query);
    calls.push({ route, body, params });
    const found = routes[route];
    const reply = typeof found === "function" ? found(body, params) : found ?? { status: 404, body: { detail: "Not found" } };
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

const dueReply = (items: unknown[]) => ({ body: { items, due_count: items.length, next_due_at: null } });

/** A history server that applies the `score` filter itself, as the real one does. */
function historyFrom(items: { score: number }[]): Handler {
  return (_body, params) => {
    const score = params.get("score");
    return { body: items.filter((entry) => score === null || entry.score === Number(score)) };
  };
}

const base = (due: unknown[], history: Handler, chunks: Record<string, unknown> = {}): Record<string, Handler> => ({
  "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
  "GET /progress": { body: [] },
  "GET /due": dueReply(due),
  "GET /history": history,
  "GET /chunks/doc1:0": { body: CHUNK("doc1:0", PASSAGE) },
  "POST /quiz/grade": { body: NEW_GRADE },
  ...Object.fromEntries(Object.entries(chunks).map(([id, body]) => [`GET /chunks/${id}`, { body }])),
});

async function openReview() {
  await screen.findByRole("button", { name: "Practice quiz" });
  await userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("button", { name: /^Review/ }));
  return screen.findByRole("heading", { name: "Review" });
}

/** The filter control may be a button, a radio or a tab: find it by its exact name in any of them. */
function filter(name: string) {
  for (const role of ["button", "radio", "tab"] as const) {
    const found = screen.queryByRole(role, { name });
    if (found) return found;
  }
  throw new Error(`No filter named ${name}`);
}

const answerBox = () => screen.getByRole("textbox", { name: /Your answer/ });
async function answerAndCheck(text = "my new answer") {
  await userEvent.type(answerBox(), text);
  await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
  return screen.findByRole("region", { name: "Grade" });
}

describe("23.6 the review card hides the old answer until the new one is checked", () => {
  it("shows only the question, the meta line and the last score before answering", async () => {
    fakeServer(base([DUE_ITEM], { body: [] }));
    render(<App />);
    await openReview();
    expect(await screen.findByText("Why does salt dissolve?")).toBeInTheDocument();
    expect(screen.getByText("Last time: Wrong")).toBeInTheDocument();
    expect(screen.getByText(/Biology notes\.txt · 2 attempts · last on /)).toBeInTheDocument();
    for (const old of ["OLD-ANSWER-TEXT", "OLD-FEEDBACK-TEXT", "OLD-MISSING-POINT"]) {
      expect(screen.queryByText(new RegExp(old))).not.toBeInTheDocument();
    }
  });

  it("still hides the old answer, feedback and missing points after Answer again, before Check answer", async () => {
    fakeServer(base([DUE_ITEM], { body: [] }));
    render(<App />);
    await openReview();
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    expect(answerBox()).toBeInTheDocument();
    expect(answerBox()).toHaveValue("");
    for (const old of ["OLD-ANSWER-TEXT", "OLD-FEEDBACK-TEXT", "OLD-MISSING-POINT"]) {
      expect(screen.queryByText(new RegExp(old))).not.toBeInTheDocument();
    }
    expect(document.body.textContent).not.toMatch(/Last time you said/);
  });

  it("shows 'Last time you said: <old answer>' with the old feedback and points after Check answer", async () => {
    fakeServer(base([DUE_ITEM], { body: [] }));
    render(<App />);
    await openReview();
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    const grade = await answerAndCheck();
    expect(within(grade).getByText("NEW-FEEDBACK-TEXT")).toBeInTheDocument();
    expect(screen.getByText(/Last time you said/)).toBeInTheDocument();
    expect(screen.getByText(/OLD-ANSWER-TEXT/)).toBeInTheDocument();
    expect(screen.getByText(/OLD-FEEDBACK-TEXT/)).toBeInTheDocument();
    expect(screen.getByText(/OLD-MISSING-POINT/)).toBeInTheDocument();
  });

  it("works the same for a Partly right item with other texts", async () => {
    const other = item({ score: 1, answer: "SECOND-OLD-ANSWER", feedback: "SECOND-OLD-FEEDBACK", missing_points: [] });
    fakeServer(base([other], { body: [] }));
    render(<App />);
    await openReview();
    expect(await screen.findByText("Last time: Partly right")).toBeInTheDocument();
    expect(screen.queryByText(/SECOND-OLD-ANSWER/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Answer again" }));
    expect(screen.queryByText(/SECOND-OLD-ANSWER/)).not.toBeInTheDocument();
    await answerAndCheck("x");
    expect(screen.getByText(/SECOND-OLD-ANSWER/)).toBeInTheDocument();
    expect(screen.getByText(/SECOND-OLD-FEEDBACK/)).toBeInTheDocument();
  });
});

describe("23.7 answering a review item sends its stored quote and key points back", () => {
  it("sends the key points and quote of a due item", async () => {
    const calls = fakeServer(base([DUE_ITEM], { body: [] }));
    render(<App />);
    await openReview();
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    await answerAndCheck("my new answer");
    const sent = calls.find((call) => call.route === "POST /quiz/grade")!.body;
    expect(sent).toMatchObject({
      question: "Why does salt dissolve?", chunk_id: "doc1:0", answer: "my new answer",
      key_points: ["kp one", "kp two"], quote: "this caching  strategy is called a READ-THROUGH cache",
    });
  });

  it("sends the key points and quote of another item (no mix-up with the first)", async () => {
    const calls = fakeServer(base([item({ quote: "other quote", key_points: ["solo"] })], { body: [] }));
    render(<App />);
    await openReview();
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    await answerAndCheck();
    const sent = calls.find((call) => call.route === "POST /quiz/grade")!.body as Record<string, unknown>;
    expect(sent.key_points).toEqual(["solo"]);
    expect(sent.quote).toBe("other quote");
  });
});

describe("23.8 the source passage marks the quote inside the full text", () => {
  async function gradeWith(quote: string | null, passage: string) {
    fakeServer(base([item({ quote })], { body: [] }, { "doc1:0": CHUNK("doc1:0", passage) }));
    render(<App />);
    await openReview();
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    return answerAndCheck();
  }

  it("marks the matching text, ignoring case and runs of white space (worked example)", async () => {
    const grade = await gradeWith("this caching  strategy is called a READ-THROUGH cache", PASSAGE);
    await waitFor(() => expect(grade.querySelectorAll("mark")).toHaveLength(1));
    const mark = grade.querySelector("mark")!;
    expect(mark.textContent).toBe("This caching strategy is called a read-through cache");
    // The whole passage is shown in one place, with the plain text before the mark.
    const passage = mark.parentElement!;
    expect(passage.textContent).toBe(PASSAGE);
    expect(passage.textContent!.startsWith("If not, it queries the database")).toBe(true);
    expect(mark.previousSibling?.textContent).toBe("If not, it queries the database, stores the response in cache, and sends it back to the client. ");
  });

  it("marks a quote that spans a line break in the passage", async () => {
    const grade = await gradeWith("water BOILS at 100   degrees", "Fact: Water boils at\n100 degrees.\nAt sea level.");
    await waitFor(() => expect(grade.querySelectorAll("mark")).toHaveLength(1));
    expect(grade.querySelector("mark")!.textContent).toBe("Water boils at\n100 degrees");
    expect(grade.querySelector("mark")!.parentElement!.textContent).toBe("Fact: Water boils at\n100 degrees.\nAt sea level.");
  });

  it("shows the quote above an unmarked passage when the quote is not found", async () => {
    const grade = await gradeWith("not in the text", PASSAGE);
    const passage = await within(grade).findByText(PASSAGE);
    expect(passage.querySelector("mark")).toBeNull();
    const quote = within(grade).getByText("not in the text");
    expect(quote.compareDocumentPosition(passage) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(passage.contains(quote)).toBe(false);
  });

  it("shows the plain passage, with no mark, when there is no quote", async () => {
    const grade = await gradeWith(null, PASSAGE);
    const passage = await within(grade).findByText(PASSAGE);
    expect(grade.querySelectorAll("mark")).toHaveLength(0);
    expect(passage).toBeVisible();
  });
});

describe("23.10 the Review page has two tabs", () => {
  const HISTORY = [
    item({ question: "Wrong question?", score: 0, chunk_id: "doc1:0" }),
    item({ question: "Partly question?", score: 1, chunk_id: "doc1:0", answer: "PARTLY-OLD", feedback: "", missing_points: [] }),
    item({ question: "Correct question?", score: 2, chunk_id: "doc1:0", answer: "CORRECT-OLD", feedback: "", missing_points: [], quote: "hist quote", key_points: ["hist kp"] }),
  ];
  const DUE_ONLY = item({ question: "Due only question?" });

  it("has tabs named Due now and All answered, with Due now selected first", async () => {
    fakeServer(base([DUE_ONLY], historyFrom(HISTORY)));
    render(<App />);
    await openReview();
    const due = screen.getByRole("tab", { name: "Due now" });
    const all = screen.getByRole("tab", { name: "All answered" });
    expect(due).toHaveAttribute("aria-selected", "true");
    expect(all).toHaveAttribute("aria-selected", "false");
    expect(await screen.findByText("Due only question?")).toBeInTheDocument();
    expect(screen.queryByText("Correct question?")).not.toBeInTheDocument();
  });

  it("lists every answered question in All answered, correct ones too", async () => {
    fakeServer(base([DUE_ONLY], historyFrom(HISTORY)));
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    for (const question of ["Wrong question?", "Partly question?", "Correct question?"]) {
      expect(await screen.findByText(question)).toBeInTheDocument();
    }
    expect(screen.getByRole("tab", { name: "All answered" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("Due only question?")).not.toBeInTheDocument();
    // The old answer is hidden here too.
    expect(screen.queryByText(/PARTLY-OLD/)).not.toBeInTheDocument();
  });

  it("goes back to the due list with the Due now tab", async () => {
    fakeServer(base([DUE_ONLY], historyFrom(HISTORY)));
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    await screen.findByText("Correct question?");
    await userEvent.click(screen.getByRole("tab", { name: "Due now" }));
    expect(await screen.findByText("Due only question?")).toBeInTheDocument();
    expect(screen.queryByText("Correct question?")).not.toBeInTheDocument();
  });

  it.each([
    ["Correct", ["Correct question?"], ["Wrong question?", "Partly question?"]],
    ["Partly right", ["Partly question?"], ["Wrong question?", "Correct question?"]],
    ["Wrong", ["Wrong question?"], ["Partly question?", "Correct question?"]],
  ])("the %s filter shows only those answers", async (name, shown, hidden) => {
    fakeServer(base([DUE_ONLY], historyFrom(HISTORY)));
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    await screen.findByText("Correct question?");
    await userEvent.click(filter(name));
    for (const question of shown) expect(await screen.findByText(question)).toBeInTheDocument();
    await waitFor(() => {
      for (const question of hidden) expect(screen.queryByText(question)).not.toBeInTheDocument();
    });
  });

  it("the All filter brings every answer back after a filter", async () => {
    fakeServer(base([DUE_ONLY], historyFrom(HISTORY)));
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    await screen.findByText("Correct question?");
    await userEvent.click(filter("Wrong"));
    await waitFor(() => expect(screen.queryByText("Correct question?")).not.toBeInTheDocument());
    await userEvent.click(filter("All"));
    for (const question of ["Wrong question?", "Partly question?", "Correct question?"]) {
      expect(await screen.findByText(question)).toBeInTheDocument();
    }
  });

  it("a history card can be answered again: the old answer shows only after checking, and quote and key points go back", async () => {
    const calls = fakeServer(base([DUE_ONLY], historyFrom(HISTORY)));
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    const card = (await screen.findByText("Correct question?")).closest("li")!;
    expect(within(card).getByText("Last time: Correct")).toBeInTheDocument();
    expect(screen.queryByText(/CORRECT-OLD/)).not.toBeInTheDocument();
    await userEvent.click(within(card).getByRole("button", { name: "Answer again" }));
    expect(screen.queryByText(/CORRECT-OLD/)).not.toBeInTheDocument();
    await answerAndCheck("again");
    expect(screen.getByText(/CORRECT-OLD/)).toBeInTheDocument();
    const sent = calls.find((call) => call.route === "POST /quiz/grade")!.body;
    expect(sent).toMatchObject({
      question: "Correct question?", chunk_id: "doc1:0", answer: "again", quote: "hist quote", key_points: ["hist kp"],
    });
  });

  it("shows no answered cards when the history is empty", async () => {
    fakeServer(base([DUE_ONLY], { body: [] }));
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    await waitFor(() => expect(screen.queryByText("Due only question?")).not.toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Answer again" })).not.toBeInTheDocument();
  });
});
