import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 25.4 the confidence rating in the answer box; 25.6 the "Confidence" part of Progress.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const NOTES = {
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: [], has_file: false,
};
const CHUNK = { document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text: "Some passage text.", page: null, topic: null };
const QUESTIONS = ["Q one?", "Q two?"].map((question) => ({
  question, chunk_id: "doc1:0", document_id: "doc1", quote: null, key_points: ["a point"], page: null, topic: null,
}));
const DUE_ITEM = {
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0, answer: "OLD", feedback: "",
  missing_points: [], attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [], confidence: null,
};
const PROGRESS_ROW = {
  document_id: "doc1", filename: "Biology notes.txt", chunk_count: 4, covered_chunks: 2, coverage: 0.5, mastery: 0.5,
  questions_mastered: 1, questions_to_review: 1, weak_parts: 1, topics: [],
};
const level = (confidence: number, count: number, correct: number, partly: number, wrong: number) =>
  ({ confidence, count, correct, partly, wrong });
const sureWrong = (question: string) => ({
  question, chunk_id: "doc1:0", document_id: "doc1", answer: "bad", attempted_at: "2026-12-01T10:00:00Z",
});

type Call = { route: string; body: any };
type Reply = { status?: number; body?: unknown };

function fakeServer(routes: Record<string, Reply> = {}) {
  const calls: Call[] = [];
  const all: Record<string, Reply> = {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: [NOTES] }, "GET /chat": { body: [] },
    "GET /progress": { body: [PROGRESS_ROW] }, "GET /chunks/doc1:0": { body: CHUNK },
    "GET /due": { body: { items: [DUE_ITEM], due_count: 1, next_due_at: null } },
    "GET /calibration": { body: { levels: [level(1, 0, 0, 0, 0), level(2, 0, 0, 0, 0), level(3, 0, 0, 0, 0)], sure_but_wrong: [] } },
    "POST /quiz": { body: { quiz_id: "qz1", questions: QUESTIONS } },
    "POST /quiz/grade": { body: { score: 2, feedback: "Well done.", missing_points: [] } },
    ...routes,
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ route, body });
    const reply = all[route] ?? { status: 404, body: { detail: "Not found" } };
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

beforeEach(() => { window.location.hash = ""; });
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
const grades = (calls: Call[]) => calls.filter((call) => call.route === "POST /quiz/grade");
const answerBox = () => screen.getByRole("textbox", { name: /Your answer/ });
const rating = () => screen.getByRole("radiogroup", { name: "How sure are you?" });
const ratingRadio = (name: string) => within(rating()).getByRole("radio", { name });
const mainNav = () => within(screen.getByRole("navigation", { name: "Main" }));

async function startQuiz() {
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  const setup = screen.getByRole("dialog", { name: "New practice quiz" });
  await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
  await screen.findByRole("main", { name: "Quiz" });
  await screen.findByRole("heading", { name: "Q one?" });
}
async function openReview() {
  await screen.findByRole("button", { name: "Practice quiz" });
  await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
  await screen.findByRole("heading", { name: "Review" });
  await screen.findByText("Why does salt dissolve?");
  await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
}
const gradeRegion = () => screen.findByRole("region", { name: "Grade" });

describe("25.4 the rating in the answer box (quiz)", () => {
  it("shows the group 'How sure are you?' with Guess, Fairly sure and Sure, none chosen", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    const radios = within(rating()).getAllByRole("radio");
    expect(radios).toHaveLength(3);
    for (const name of ["Guess", "Fairly sure", "Sure"]) expect(ratingRadio(name)).toBeInTheDocument();
    radios.forEach((r) => expect(r).not.toBeChecked());
  });

  it.each([["Guess", 1], ["Fairly sure", 2], ["Sure", 3]])("sends %s as confidence %i", async (label, value) => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "my answer");
    await userEvent.click(ratingRadio(label));
    expect(ratingRadio(label)).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await gradeRegion();
    expect(grades(calls)).toHaveLength(1);
    expect(grades(calls)[0].body.confidence).toBe(value);
    expect(grades(calls)[0].body.answer).toBe("my answer");
  });

  it("sends no confidence key when none is chosen", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "my answer");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await gradeRegion();
    expect(grades(calls)).toHaveLength(1);
    expect("confidence" in grades(calls)[0].body).toBe(false);
  });

  it("sends the chosen rating with Ctrl+Enter", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "my answer");
    await userEvent.click(ratingRadio("Fairly sure"));
    await userEvent.click(answerBox());
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await gradeRegion();
    expect(grades(calls)[0].body.confidence).toBe(2);
  });

  it.each([["Guess", /\bGuess\b/], ["Fairly sure", /Fairly sure/], ["Sure", /\bSure\b/]])(
    "shows the chosen level %s in the grade region", async (label, pattern) => {
      fakeServer();
      render(<App />);
      await startQuiz();
      await userEvent.type(answerBox(), "my answer");
      await userEvent.click(ratingRadio(label));
      await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
      const region = await gradeRegion();
      expect(within(region).getByText(pattern)).toBeInTheDocument();
      for (const other of ["Guess", "Fairly sure"].filter((name) => name !== label)) {
        expect(within(region).queryByText(new RegExp(other))).not.toBeInTheDocument();
      }
    });

  it("shows no level in the grade region when none was chosen", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "my answer");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    const region = await gradeRegion();
    for (const word of [/\bGuess\b/, /Fairly sure/, /\bSure\b/]) {
      expect(within(region).queryByText(word)).not.toBeInTheDocument();
    }
  });

  it("starts the next question with no rating chosen", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "one");
    await userEvent.click(ratingRadio("Sure"));
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await gradeRegion();
    await waitFor(() => expect(document.activeElement).toBeInstanceOf(HTMLButtonElement));
    await userEvent.click(document.activeElement as HTMLElement);
    await screen.findByRole("heading", { name: "Q two?" });
    within(rating()).getAllByRole("radio").forEach((r) => expect(r).not.toBeChecked());
    await userEvent.type(answerBox(), "two");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await waitFor(() => expect(grades(calls)).toHaveLength(2));
    expect("confidence" in grades(calls)[1].body).toBe(false);
  });
});

describe("25.4 the rating in a Review card", () => {
  it("has the same group, none chosen, and sends the chosen level", async () => {
    const calls = fakeServer();
    render(<App />);
    await openReview();
    within(rating()).getAllByRole("radio").forEach((r) => expect(r).not.toBeChecked());
    await userEvent.type(answerBox(), "new answer");
    await userEvent.click(ratingRadio("Guess"));
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    const region = await gradeRegion();
    expect(grades(calls)[0].body.confidence).toBe(1);
    expect(within(region).getByText(/\bGuess\b/)).toBeInTheDocument();
  });

  it("sends no confidence key when none is chosen", async () => {
    const calls = fakeServer();
    render(<App />);
    await openReview();
    await userEvent.type(answerBox(), "new answer");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await gradeRegion();
    expect("confidence" in grades(calls)[0].body).toBe(false);
  });
});

async function openProgress(routes: Record<string, Reply> = {}) {
  const calls = fakeServer(routes);
  window.location.hash = "#/progress";
  render(<App />);
  await screen.findByRole("heading", { name: "Progress" });
  await settle();
  return calls;
}
/** The "Confidence" part: a region, or the parent of the heading. */
function confidence() {
  const region = screen.queryByRole("region", { name: "Confidence" });
  if (region) return region;
  const head = screen.getByRole("heading", { name: "Confidence" });
  return head.parentElement as HTMLElement;
}
const flat = (node: HTMLElement) => (node.textContent ?? "").replace(/\s+/g, " ");
const calibration = (levels: unknown[], sure_but_wrong: unknown[] = []): Record<string, Reply> =>
  ({ "GET /calibration": { body: { levels, sure_but_wrong } } });

describe("25.6 the Confidence part of Progress", () => {
  it("asks the server for /calibration", async () => {
    const calls = await openProgress();
    expect(calls.some((call) => call.route === "GET /calibration")).toBe(true);
  });

  it("shows one line for each level that has attempts, with the percent and the counts", async () => {
    await openProgress(calibration([level(1, 4, 1, 1, 2), level(2, 10, 5, 3, 2), level(3, 20, 14, 4, 2)]));
    await screen.findByRole("heading", { name: "Confidence" });
    const text = flat(confidence());
    expect(text).toContain("Guess: 25% correct (1 of 4)");
    expect(text).toContain("Fairly sure: 50% correct (5 of 10)");
    expect(text).toContain("Sure: 70% correct (14 of 20)");
  });

  it("rounds the percent to a whole number", async () => {
    await openProgress(calibration([level(1, 3, 1, 1, 1), level(2, 3, 2, 0, 1), level(3, 8, 0, 0, 8)]));
    await screen.findByRole("heading", { name: "Confidence" });
    const text = flat(confidence());
    expect(text).toContain("Guess: 33% correct (1 of 3)");
    expect(text).toContain("Fairly sure: 67% correct (2 of 3)");
    expect(text).toContain("Sure: 0% correct (0 of 8)");
  });

  it("has no line for a level with count 0", async () => {
    await openProgress(calibration([level(1, 0, 0, 0, 0), level(2, 0, 0, 0, 0), level(3, 5, 5, 0, 0)]));
    await screen.findByRole("heading", { name: "Confidence" });
    const text = flat(confidence());
    expect(text).toContain("Sure: 100% correct (5 of 5)");
    expect(text).not.toContain("Guess:");
    expect(text).not.toContain("Fairly sure:");
    expect(text).not.toContain("Rate how sure you are");
  });

  it("lists the questions answered 'Sure' but wrong under that heading", async () => {
    await openProgress(calibration([level(3, 2, 0, 0, 2)], [sureWrong("Why is the sky blue?"), sureWrong("What is osmosis?")]));
    await screen.findByRole("heading", { name: "Sure, but wrong" });
    const text = flat(confidence());
    expect(text).toContain("Why is the sky blue?");
    expect(text).toContain("What is osmosis?");
    expect(text).not.toContain("No such answers.");
  });

  it("says 'No such answers.' when the list is empty", async () => {
    await openProgress(calibration([level(1, 3, 3, 0, 0), level(2, 0, 0, 0, 0), level(3, 0, 0, 0, 0)], []));
    await screen.findByRole("heading", { name: "Sure, but wrong" });
    expect(flat(confidence())).toContain("No such answers.");
  });

  it("explains how to start when every count is 0, and shows no level lines", async () => {
    await openProgress();  // default reply: all three counts 0
    await screen.findByRole("heading", { name: "Confidence" });
    const text = flat(confidence());
    expect(text).toContain("Rate how sure you are when you answer, and your results show here.");
    expect(text).not.toMatch(/% correct/);
  });

  it("still shows the rest of Progress when /calibration fails", async () => {
    await openProgress({ "GET /calibration": { status: 500, body: { detail: "boom" } } });
    expect(screen.getByRole("heading", { name: "Progress" })).toBeInTheDocument();
    expect((await screen.findAllByRole("heading", { name: "Biology notes.txt" })).length).toBeGreaterThan(0);
    expect(screen.queryByText(/% correct/)).not.toBeInTheDocument();
  });
});
