import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Fix round 1: F1-F9 (new behaviour) and G1-G7 (existing behaviour that had no test).

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const doc = (id: string, filename: string, topics: string[], chunks = 4) => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: chunks, topics, has_file: false,
});
const progress = (id: string, covered: number, toReview: number, weak: number, chunks = 4) => ({
  document_id: id, filename: id, chunk_count: chunks, covered_chunks: covered, coverage: covered / chunks,
  mastery: 0, questions_mastered: 0, questions_to_review: toReview, weak_parts: weak, topics: [],
});

const NOTES = doc("doc1", "Biology notes.txt", []);
const HISTORY = doc("doc3", "History.pdf", ["Rome", "Greece", "Egypt"]);
const CHEM = doc("doc2", "Chemistry.pdf", ["Acids", "Bases"]);
const ONE_TOPIC = doc("doc4", "Physics.pdf", ["Motion"]);
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown, params: URLSearchParams) => Reply | Promise<Reply>);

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

// ------------------------------------------------------------------ quiz dialog

function setupRoutes(documents: unknown[], progressRows: unknown[]): Record<string, Handler> {
  return {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: documents }, "GET /chat": { body: [] },
    "GET /progress": { body: progressRows }, "GET /due": { body: EMPTY_DUE },
    "POST /quiz": { body: { quiz_id: "quiz-1", questions: [{ question: "Q?", chunk_id: "x:0", document_id: "doc1" }] } },
  };
}

async function openSetup(documents: unknown[], progressRows: unknown[] = []) {
  const calls = fakeServer(setupRoutes(documents, progressRows));
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  const setup = screen.getByRole("dialog", { name: "New practice quiz" });
  return { setup, calls };
}
const radio = (setup: HTMLElement, name: string | RegExp) => within(setup).getByRole("radio", { name });
const box = (setup: HTMLElement, name: string) => within(setup).getByRole("checkbox", { name });
const dialogText = (setup: HTMLElement) => (setup.textContent ?? "").replace(/\s+/g, " ");
const start = (setup: HTMLElement) => userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
const quizBodies = (calls: { route: string; body: unknown }[]) =>
  calls.filter((call) => call.route === "POST /quiz").map((call) => call.body as Record<string, unknown>);
const pickerButton = (setup: HTMLElement, shown: RegExp) => within(setup).getByRole("button", { name: shown });

describe("F1 Weak spots follows the latest answer of each part", () => {
  it("is disabled when no part is weak, even if a question is still to review", async () => {
    const { setup } = await openSetup([HISTORY], [progress("doc3", 2, 1, 0)]);
    expect(radio(setup, "Weak spots")).toBeDisabled();
    expect(radio(setup, "Not done yet")).toBeEnabled();
  });

  it.each([1, 3])("is enabled when %i part(s) are weak", async (weak) => {
    const { setup } = await openSetup([HISTORY], [progress("doc3", 4, weak, weak)]);
    expect(radio(setup, "Weak spots")).toBeEnabled();
  });

  it("is disabled when the source has no progress row", async () => {
    const { setup } = await openSetup([HISTORY], []);
    expect(radio(setup, "Weak spots")).toBeDisabled();
  });

  it("looks at all chosen sources: one source with a weak part is enough", async () => {
    const rows = [progress("doc1", 4, 2, 0), progress("doc3", 2, 1, 1)];
    const { setup } = await openSetup([NOTES, HISTORY], rows);
    expect(radio(setup, "Weak spots")).toBeDisabled();  // Biology only (the first source)
    await userEvent.click(box(setup, "History.pdf"));
    expect(radio(setup, "Weak spots")).toBeEnabled();  // both chosen
    await userEvent.click(box(setup, "Biology notes.txt"));
    expect(radio(setup, "Weak spots")).toBeEnabled();  // History only
  });

  it("falls back to Whole source when the picked Weak spots becomes disabled", async () => {
    const rows = [progress("doc1", 4, 2, 0), progress("doc3", 2, 1, 1)];
    const { setup, calls } = await openSetup([NOTES, HISTORY], rows);
    await userEvent.click(box(setup, "History.pdf"));
    await userEvent.click(radio(setup, "Weak spots"));
    await userEvent.click(box(setup, "History.pdf"));  // only Biology: no weak part
    expect(radio(setup, "Whole source")).toBeChecked();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "spread" });
  });
});

describe("F3 One topic gives a reason when it is disabled", () => {
  const FEW = "One topic needs a source with 2 or more topics.";
  const SINGLE = "One topic needs a single source.";

  it.each([
    ["a source with one topic", ONE_TOPIC],
    ["a source with no topics", NOTES],
  ])("says the source needs 2 or more topics for %s", async (_label, source) => {
    const { setup } = await openSetup([source], []);
    expect(radio(setup, "One topic")).toBeDisabled();
    expect(dialogText(setup)).toContain(FEW);
    expect(dialogText(setup)).not.toContain(SINGLE);
  });

  it("says One topic needs a single source when two sources are ticked", async () => {
    const { setup } = await openSetup([HISTORY, CHEM], []);
    await userEvent.click(box(setup, "Chemistry.pdf"));
    expect(radio(setup, "One topic")).toBeDisabled();
    expect(dialogText(setup)).toContain(SINGLE);
    expect(dialogText(setup)).not.toContain(FEW);
  });

  it("says the single-source reason (not the topic count) for two sources even when one has few topics", async () => {
    const { setup } = await openSetup([ONE_TOPIC, HISTORY], []);
    await userEvent.click(box(setup, "History.pdf"));
    expect(dialogText(setup)).toContain(SINGLE);
    expect(dialogText(setup)).not.toContain(FEW);
  });

  it("shows no One topic reason when it is enabled", async () => {
    const { setup } = await openSetup([HISTORY], []);
    expect(radio(setup, "One topic")).toBeEnabled();
    expect(dialogText(setup)).not.toContain(FEW);
    expect(dialogText(setup)).not.toContain(SINGLE);
  });

  it("shows no One topic reason when no source is ticked", async () => {
    const { setup } = await openSetup([HISTORY], []);
    await userEvent.click(box(setup, "History.pdf"));
    expect(dialogText(setup)).not.toContain(FEW);
    expect(dialogText(setup)).not.toContain(SINGLE);
  });
});

describe("F5 the disabled-mode reasons are readable (class names only: kept minimal)", () => {
  const READABLE = /^text-(slate-(400|300|200|100|50)|white)$/;

  /** The colour class that applies: the nearest one on the element or its parents. */
  function colourOf(element: Element | null): string | undefined {
    for (let node = element; node; node = node.parentElement) {
      const found = [...node.classList].find((name) => /^text-(slate|white|wrong|partial|correct|accent)/.test(name));
      if (found) return found;
    }
    return undefined;
  }

  it.each([
    ["weak", /No wrong or partly right answers yet/, [progress("doc3", 2, 0, 0)]],
    ["deep", /Every part is covered already/, [progress("doc3", 4, 1, 1)]],
  ])("the %s reason is not dim", async (_key, text, rows) => {
    const { setup } = await openSetup([HISTORY], rows);
    expect(colourOf(within(setup).getByText(text))).toMatch(READABLE);
  });
});

describe("F9 the Length tiles show the name and the count on two lines", () => {
  it.each([
    [/^Quick/, "Quick", "5 questions"],
    [/^Standard/, "Standard", "10 questions"],
    [/^Full/, "Full", "1 per part"],
  ])("tile %s has two separate lines", async (name, title, count) => {
    const { setup } = await openSetup([HISTORY], []);
    const label = radio(setup, name).closest("label")!;
    const first = within(label).getByText(title);
    const second = within(label).getByText(count);
    expect(first).not.toBe(second);
    expect(first.contains(second) || second.contains(first)).toBe(false);
    expect(label.textContent).not.toContain("·");
  });

  it.each([[/^Quick/, 5], [/^Standard/, 10], [/^Full/, null]])("tile %s still sends count %s", async (name, count) => {
    const { setup, calls } = await openSetup([HISTORY], []);
    await userEvent.click(radio(setup, name));
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ count });
  });
});

describe("G2 and G3 the topic picker keys", () => {
  async function openTopics() {
    const opened = await openSetup([HISTORY], []);
    await userEvent.click(radio(opened.setup, "One topic"));
    return opened;
  }

  it("G2 Arrow Down on the last topic wraps to the first", async () => {
    const { setup } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}{Enter}");  // Rome, Greece, Egypt, then wrap
    expect(pickerButton(setup, /Rome/)).toBeInTheDocument();
  });

  it("G2 Arrow Up on the first topic wraps to the last", async () => {
    const { setup } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.keyboard("{ArrowUp}{Enter}");
    expect(pickerButton(setup, /Egypt/)).toBeInTheDocument();
  });

  it("G3 after picking the 3rd topic, reopening and pressing Enter keeps it", async () => {
    const { setup } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.click(screen.getByRole("option", { name: "Egypt" }));
    await userEvent.click(pickerButton(setup, /Egypt/));
    await userEvent.keyboard("{Enter}");
    expect(pickerButton(setup, /Egypt/)).toBeInTheDocument();
  });
});

describe("G4 and G5", () => {
  it("G4 One topic is enabled with exactly 2 topics", async () => {
    const { setup } = await openSetup([CHEM], []);
    expect(radio(setup, "One topic")).toBeEnabled();
  });

  it("G5 the Not done yet reason says every part is covered", async () => {
    const { setup } = await openSetup([HISTORY], [progress("doc3", 4, 1, 1)]);
    expect(radio(setup, "Not done yet")).toBeDisabled();
    expect(dialogText(setup)).toMatch(/every part/i);
  });
});

// ------------------------------------------------------------------ Review page

const PASSAGE = "Use C++ (templates) for generics. Let f(x = 2 be the start. The end.";
const CHUNK = (text: string) => ({ document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text, page: null, topic: null });
const item = (over: Record<string, unknown> = {}) => ({
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0,
  answer: "OLD-ANSWER", feedback: "OLD-FEEDBACK", missing_points: [],
  attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [], ...over,
});
const DOC1 = doc("doc1", "Biology notes.txt", [], 2);

function reviewRoutes(over: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: [DOC1] }, "GET /chat": { body: [] },
    "GET /progress": { body: [] },
    "GET /due": { body: EMPTY_DUE },
    "GET /history": { body: [] },
    "GET /chunks/doc1:0": { body: CHUNK(PASSAGE) },
    "POST /quiz/grade": { body: { score: 2, feedback: "NEW-FEEDBACK", missing_points: [] } },
    ...over,
  };
}

async function openReview() {
  await screen.findByRole("button", { name: "Practice quiz" });
  await userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("button", { name: /^Review/ }));
  return screen.findByRole("heading", { name: "Review" });
}
const headerText = () => screen.getByRole("heading", { name: "Review" }).parentElement!.textContent ?? "";
const tab = (name: string) => screen.getByRole("tab", { name });
const filterButton = (name: string) => screen.getByRole("button", { name });

/** Answers a quote item in Review and gives the Grade region. */
async function gradedWithQuote(quote: string, passage: string) {
  fakeServer(reviewRoutes({
    "GET /due": { body: { items: [item({ quote })], due_count: 1, next_due_at: null } },
    "GET /chunks/doc1:0": { body: CHUNK(passage) },
  }));
  render(<App />);
  await openReview();
  await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
  await userEvent.type(screen.getByRole("textbox", { name: /Your answer/ }), "x");
  await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
  return screen.findByRole("region", { name: "Grade" });
}

describe("F2 an older reply never replaces a newer request's list", () => {
  const ALL = [
    item({ question: "Wrong question?", score: 0 }),
    item({ question: "Correct question?", score: 2 }),
  ];
  const byScore = (params: URLSearchParams) =>
    ALL.filter((entry) => params.get("score") === null || entry.score === Number(params.get("score")));

  it("keeps only the Wrong items when the Correct reply arrives late", async () => {
    const correctReply = held({ body: [ALL[1]] });
    fakeServer(reviewRoutes({
      "GET /history": (_body, params) => (params.get("score") === "2" ? correctReply.promise : { body: byScore(params) }),
    }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Wrong question?");
    await userEvent.click(filterButton("Correct"));  // held back
    await userEvent.click(filterButton("Wrong"));
    await waitFor(() => expect(screen.queryByText("Correct question?")).not.toBeInTheDocument());
    expect(screen.getByText("Wrong question?")).toBeInTheDocument();
    correctReply.release();
    await settle();
    expect(screen.queryByText("Correct question?")).not.toBeInTheDocument();
    expect(screen.getByText("Wrong question?")).toBeInTheDocument();
  });

  it("works the other way round too: a late Wrong reply does not replace the Correct items", async () => {
    const wrongReply = held({ body: [ALL[0]] });
    fakeServer(reviewRoutes({
      "GET /history": (_body, params) => (params.get("score") === "0" ? wrongReply.promise : { body: byScore(params) }),
    }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Wrong question?");
    await userEvent.click(filterButton("Wrong"));  // held back
    await userEvent.click(filterButton("Correct"));
    await screen.findByText("Correct question?");
    wrongReply.release();
    await settle();
    expect(screen.getByText("Correct question?")).toBeInTheDocument();
    expect(screen.queryByText("Wrong question?")).not.toBeInTheDocument();
  });

  it("a late due reply does not replace the due list loaded after a tab switch", async () => {
    const first = held({ body: { items: [item({ question: "OLD-DUE?" })], due_count: 1, next_due_at: null } });
    let listCalls = 0;
    fakeServer(reviewRoutes({
      "GET /due": (_body, params) => {
        if (params.get("limit") === "1") return { body: { items: [], due_count: 1, next_due_at: null } };
        listCalls++;
        return listCalls === 1 ? first.promise : { body: { items: [item({ question: "NEW-DUE?" })], due_count: 1, next_due_at: null } };
      },
      "GET /history": { body: [item({ question: "Any?" })] },
    }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Any?");
    await userEvent.click(tab("Due now"));
    await screen.findByText("NEW-DUE?");
    first.release();
    await settle();
    expect(screen.getByText("NEW-DUE?")).toBeInTheDocument();
    expect(screen.queryByText("OLD-DUE?")).not.toBeInTheDocument();
  });
});

describe("F6 the Review header follows the tab", () => {
  const dueRoutes = (libraryCount: () => number): Record<string, Handler> => ({
    "GET /due": (_body, params) => (params.get("limit") === "1"
      ? { body: { items: [], due_count: libraryCount(), next_due_at: null } }
      : { body: { items: [item({ question: "Due one?" })], due_count: 3, next_due_at: null } }),
  });

  it("Due now shows the due count of the library", async () => {
    fakeServer(reviewRoutes(dueRoutes(() => 5)));
    render(<App />);
    await openReview();
    await waitFor(() => expect(headerText()).toMatch(/\b5 questions due now/));
  });

  it("Due now shows the new count after an answer is graded", async () => {
    let count = 3;
    fakeServer(reviewRoutes(dueRoutes(() => count)));
    render(<App />);
    await openReview();
    await waitFor(() => expect(headerText()).toMatch(/\b3 questions due now/));
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    await userEvent.type(screen.getByRole("textbox", { name: /Your answer/ }), "x");
    count = 2;  // the server has one question less due after the grade
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await screen.findByRole("region", { name: "Grade" });
    await waitFor(() => expect(headerText()).toMatch(/\b2 questions due now/));
  });

  it("All answered says what the list is and shows no due count", async () => {
    fakeServer(reviewRoutes({ ...dueRoutes(() => 5), "GET /history": { body: [item()] } }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Why does salt dissolve?");
    expect(headerText()).toMatch(/Every question you answered, newest first\./);
    expect(headerText()).not.toMatch(/due now/i);
    expect(headerText()).not.toMatch(/\b5\b/);
  });

  it("goes back to the due count with the Due now tab", async () => {
    fakeServer(reviewRoutes({ ...dueRoutes(() => 4), "GET /history": { body: [item()] } }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Why does salt dissolve?");
    await userEvent.click(tab("Due now"));
    await waitFor(() => expect(headerText()).toMatch(/\b4 questions due now/));
  });
});

describe("F8 the All answered tab asks for 200 answers", () => {
  const many = (n: number) => Array.from({ length: n }, (_, i) => item({ question: `Question number ${i}?`, score: (i % 3) as 0 | 1 | 2 }));
  const NOTE = "Showing your newest 200 answers.";

  it("sends limit=200 and shows the note when 200 come back", async () => {
    const calls = fakeServer(reviewRoutes({ "GET /history": { body: many(200) } }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Question number 0?");
    expect(calls.filter((call) => call.route === "GET /history").every((call) => call.params.get("limit") === "200")).toBe(true);
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it("shows no note when fewer than 200 come back", async () => {
    fakeServer(reviewRoutes({ "GET /history": { body: many(199) } }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Question number 0?");
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });

  it("keeps limit=200 together with a score filter", async () => {
    const calls = fakeServer(reviewRoutes({ "GET /history": { body: many(3) } }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Question number 0?");
    await userEvent.click(filterButton("Wrong"));
    await waitFor(() => expect(calls.some((call) => call.route === "GET /history" && call.params.get("score") === "0")).toBe(true));
    const filtered = calls.find((call) => call.route === "GET /history" && call.params.get("score") === "0")!;
    expect(filtered.params.get("limit")).toBe("200");
  });
});

describe("F7 the quote mark is clearly visible (class names only: kept minimal)", () => {
  /** The classes of the mark, with the `@apply` list of a `.quote` rule in styles.css added. */
  function classesOf(mark: Element): string[] {
    const names = [...mark.classList];
    const css = readFileSync(join(process.cwd(), "src", "styles.css"), "utf8");
    for (const name of [...names]) {
      const rule = new RegExp(`\\.${name}\\s*\\{\\s*@apply([^;}]*)`).exec(css);
      if (rule) names.push(...rule[1].trim().split(/\s+/));
    }
    return names;
  }

  it("has an accent background of at least 30% and white text", async () => {
    const grade = await gradedWithQuote("C++ (templates)", PASSAGE);
    await waitFor(() => expect(grade.querySelectorAll("mark")).toHaveLength(1));
    const names = classesOf(grade.querySelector("mark")!);
    const alphas = names.flatMap((name) => {
      const found = /^bg-accent-\d+(?:\/(\d+))?$/.exec(name);
      return found ? [found[1] === undefined ? 100 : Number(found[1])] : [];
    });
    expect(alphas.length).toBeGreaterThan(0);
    expect(Math.max(...alphas)).toBeGreaterThanOrEqual(30);
    expect(names).toContain("text-white");
  });
});

describe("G1 quotes with regular-expression characters are marked", () => {
  it.each([
    ["C++ (templates)"],
    ["f(x"],
  ])("marks %s", async (quote) => {
    const grade = await gradedWithQuote(quote, PASSAGE);
    await waitFor(() => expect(grade.querySelectorAll("mark")).toHaveLength(1));
    expect(grade.querySelector("mark")!.textContent).toBe(quote);
    expect(grade.querySelector("mark")!.parentElement!.textContent).toBe(PASSAGE);
  });
});

describe("G6 and G7 the All answered list", () => {
  it("G6 shows 'No answers with this score.' for a filter with no answers", async () => {
    fakeServer(reviewRoutes({ "GET /history": (_body, params) => ({ body: params.get("score") === null ? [item()] : [] }) }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("Why does salt dissolve?");
    await userEvent.click(filterButton("Wrong"));
    expect(await screen.findByText("No answers with this score.")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing answered yet/)).not.toBeInTheDocument();
  });

  it("G6 shows 'Nothing answered yet' with no filter and no answers", async () => {
    fakeServer(reviewRoutes());
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    expect(await screen.findByText(/Nothing answered yet/)).toBeInTheDocument();
    expect(screen.queryByText("No answers with this score.")).not.toBeInTheDocument();
  });

  it("G7 two questions on the same part keep their own answer boxes", async () => {
    const first = item({ question: "First question?" });
    const second = item({ question: "Second question?" });
    let reply = [first, second];
    fakeServer(reviewRoutes({ "GET /history": () => ({ body: reply }) }));
    render(<App />);
    await openReview();
    await userEvent.click(tab("All answered"));
    await screen.findByText("First question?");
    const buttons = screen.getAllByRole("button", { name: "Answer again" });
    expect(buttons).toHaveLength(2);
    await userEvent.click(buttons[0]);
    const boxes = screen.getAllByRole("textbox", { name: /Your answer/ });
    expect(boxes).toHaveLength(1);
    await userEvent.type(boxes[0], "ONLY-IN-FIRST");
    expect(boxes[0].closest("li")).toHaveTextContent("First question?");
    // The list comes back in another order: the open card with its text moves with its question.
    reply = [second, first];
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => {
      const [top] = within(screen.getByRole("region", { name: "Review" })).getAllByRole("listitem");
      expect(top).toHaveTextContent("Second question?");
    });
    const box = screen.getByRole("textbox", { name: /Your answer/ });
    expect(box).toHaveValue("ONLY-IN-FIRST");
    expect(box.closest("li")).toHaveTextContent("First question?");
    expect(screen.getAllByRole("button", { name: "Answer again" })).toHaveLength(1);
  });
});

// ------------------------------------------------------------------ Sources panel

describe("F4 Delete is disabled while another sources action runs", () => {
  const B = doc("b", "Biology notes.txt", []);
  const C = doc("c", "Chemistry.pdf", []);

  async function panel(routes: Record<string, Handler>) {
    fakeServer({
      "GET /account": { body: ACCOUNT }, "GET /documents": { body: [B, C] }, "GET /chat": { body: [] },
      "GET /progress": { body: [] }, "GET /due": { body: EMPTY_DUE }, ...routes,
    });
    render(<App />);
    return screen.findByRole("complementary", { name: "Knowledge base" });
  }
  const del = (sources: HTMLElement, name: string) => within(sources).getByRole("button", { name: `Delete ${name}` });

  it("disables every Delete button while a link is being added, then enables them", async () => {
    const link = held({ body: { document_id: "n", filename: "n", chunk_count: 1 } });
    const sources = await panel({ "POST /documents/url": () => link.promise });
    await within(sources).findByText("Biology notes.txt");
    await userEvent.click(within(sources).getByRole("button", { name: "Add source" }));
    await userEvent.click(await screen.findByRole("button", { name: "Website link" }));
    await userEvent.type(await within(sources).findByPlaceholderText("https://"), "https://example.com/a");
    await userEvent.click(within(sources).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(del(sources, "Biology notes.txt")).toBeDisabled());
    expect(del(sources, "Chemistry.pdf")).toBeDisabled();
    link.release();
    await waitFor(() => expect(del(sources, "Biology notes.txt")).toBeEnabled());
    expect(del(sources, "Chemistry.pdf")).toBeEnabled();
  });

  it("keeps the other sources' Delete buttons enabled while a file is being uploaded", async () => {
    const upload = held({ body: { document_id: "n", filename: "n", chunk_count: 1 } });
    let started = false;
    const sources = await panel({ "POST /documents": () => { started = true; return upload.promise; } });
    await within(sources).findByText("Biology notes.txt");
    const input = sources.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, new File(["hello"], "New.txt", { type: "text/plain" }));
    await waitFor(() => expect(started).toBe(true));
    expect(del(sources, "Biology notes.txt")).toBeEnabled();
    expect(del(sources, "Chemistry.pdf")).toBeEnabled();
    upload.release();
  });

  it("disables the other Delete buttons while one delete runs", async () => {
    const removal = held({ body: null });
    const sources = await panel({ "DELETE /documents/b": () => removal.promise });
    await within(sources).findByText("Biology notes.txt");
    await userEvent.click(del(sources, "Biology notes.txt"));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Delete source" })).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del(sources, "Chemistry.pdf")).toBeDisabled());
    removal.release();
    await waitFor(() => expect(del(sources, "Chemistry.pdf")).toBeEnabled());
  });

  it("keeps Delete enabled when nothing runs", async () => {
    const sources = await panel({});
    await within(sources).findByText("Biology notes.txt");
    expect(del(sources, "Biology notes.txt")).toBeEnabled();
    expect(del(sources, "Chemistry.pdf")).toBeEnabled();
  });
});
