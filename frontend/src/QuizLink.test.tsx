import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 24.16 a quiz has a link and survives a reload; 24.17 a quiz that is not found.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: [], has_file: false,
}];
const CHUNK = { document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text: "Some passage text.", page: null, topic: null };

type Result = { answer: string; score: number; feedback: string; missing_points: string[] } | null;
const question = (text: string, result: Result = null) => ({
  question: text, chunk_id: "doc1:0", document_id: "doc1", quote: null, key_points: ["a point"], page: null, topic: null, result,
});
const saved = (score: number, answer: string, feedback: string, missing: string[] = []): Result =>
  ({ answer, score, feedback, missing_points: missing });
const stored = (quizId: string, questions: ReturnType<typeof question>[]) =>
  ({ quiz_id: quizId, created_at: "2026-12-05T10:00:00+00:00", document_ids: ["doc1"], questions });

type Reply = { status?: number; body?: unknown };

/** A fake server. Routes match on method and path; "GET /quiz/<id>" routes are given by the test. */
function fakeServer(routes: Record<string, Reply> = {}) {
  const calls: { route: string; body: any }[] = [];
  const all: Record<string, Reply> = {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
    "GET /progress": { body: [] }, "GET /chunks/doc1:0": { body: CHUNK },
    "POST /quiz/grade": { body: { score: 2, feedback: "GRADE-FEEDBACK", missing_points: [] } },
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

const startAt = (hash: string) => window.history.replaceState(null, "", `/${hash}`);
beforeEach(() => startAt(""));
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
const heading = (name: string) => screen.findByRole("heading", { name });
const answerBox = () => screen.getByRole("textbox", { name: /Your answer/ });
const gradeCalls = (calls: { route: string; body: any }[]) => calls.filter((call) => call.route === "POST /quiz/grade");

async function startQuizFromDialog() {
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  await userEvent.click(within(screen.getByRole("dialog", { name: "New practice quiz" })).getByRole("button", { name: "Start quiz" }));
  await screen.findByRole("main", { name: "Quiz" });
}

describe("24.16 starting a quiz sets its link", () => {
  it.each(["abc123", "Zq_9-xY"])("sets #/quiz/%s", async (quizId) => {
    fakeServer({ "POST /quiz": { body: { quiz_id: quizId, questions: [question("First?"), question("Second?")] } } });
    render(<App />);
    await startQuizFromDialog();
    await heading("First?");
    expect(window.location.hash).toBe(`#/quiz/${quizId}`);
  });

  it("sends quiz_id when it grades an answer of a quiz that was just started", async () => {
    const calls = fakeServer({ "POST /quiz": { body: { quiz_id: "abc123", questions: [question("First?"), question("Second?")] } } });
    render(<App />);
    await startQuizFromDialog();
    await userEvent.type(answerBox(), "my answer");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await screen.findByRole("region", { name: "Grade" });
    expect(gradeCalls(calls)).toHaveLength(1);
    expect(gradeCalls(calls)[0].body).toMatchObject({ quiz_id: "abc123", question: "First?", chunk_id: "doc1:0", answer: "my answer" });
  });

  it("sends a different quiz_id for a different quiz", async () => {
    const calls = fakeServer({ "POST /quiz": { body: { quiz_id: "other-77", questions: [question("Only?")] } } });
    render(<App />);
    await startQuizFromDialog();
    await userEvent.type(answerBox(), "x");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await screen.findByRole("region", { name: "Grade" });
    expect(gradeCalls(calls)[0].body.quiz_id).toBe("other-77");
  });
});

describe("24.16 a reload on a quiz link loads the quiz", () => {
  it("asks the server for that quiz by its id and shows the quiz view", async () => {
    const calls = fakeServer({ "GET /quiz/q1": { body: stored("q1", [question("One?"), question("Two?")]) } });
    startAt("#/quiz/q1");
    render(<App />);
    expect(await screen.findByRole("main", { name: "Quiz" })).toBeInTheDocument();
    expect(await heading("One?")).toBeInTheDocument();
    expect(calls.filter((call) => call.route === "GET /quiz/q1")).toHaveLength(1);
    expect(within(screen.getByRole("main", { name: "Quiz" })).getByText(/Biology notes\.txt/)).toBeInTheDocument();
  });

  it("asks for the id that is in the hash", async () => {
    const calls = fakeServer({ "GET /quiz/Zq_9-xY": { body: stored("Zq_9-xY", [question("Other quiz?")]) } });
    startAt("#/quiz/Zq_9-xY");
    render(<App />);
    expect(await heading("Other quiz?")).toBeInTheDocument();
    expect(calls.some((call) => call.route === "GET /quiz/Zq_9-xY")).toBe(true);
  });

  it.each([
    ["first has no result", [null, saved(2, "A2", "F2"), saved(2, "A3", "F3")], "Q1?"],
    ["second is the first with no result", [saved(2, "A1", "F1"), null, saved(0, "A3", "F3")], "Q2?"],
    ["third is the first with no result", [saved(1, "A1", "F1"), saved(2, "A2", "F2"), null], "Q3?"],
    ["a gap: the first of two with no result", [saved(1, "A1", "F1"), null, null], "Q2?"],
  ])("continues at the first question with no result (%s)", async (_name, results, expected) => {
    fakeServer({ "GET /quiz/q1": { body: stored("q1", (results as Result[]).map((result, i) => question(`Q${i + 1}?`, result))) } });
    startAt("#/quiz/q1");
    render(<App />);
    expect(await heading(expected as string)).toBeInTheDocument();
    for (let i = 1; i <= 3; i++) {
      if (`Q${i}?` !== expected) expect(screen.queryByRole("heading", { name: `Q${i}?` })).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("heading", { name: "Quiz finished" })).not.toBeInTheDocument();
  });

  it("shows the saved grade of an answered question (Previous from the next one)", async () => {
    fakeServer({ "GET /quiz/q1": { body: stored("q1", [
      question("One?", saved(1, "SAVED-ANSWER-ONE", "SAVED-FEEDBACK-ONE", ["SAVED-GAP-ONE"])), question("Two?"),
    ]) } });
    startAt("#/quiz/q1");
    render(<App />);
    await heading("Two?");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("One?");
    expect(answerBox()).toHaveValue("SAVED-ANSWER-ONE");
    const grade = screen.getByRole("region", { name: "Grade" });
    expect(within(grade).getByText("Partly right")).toBeInTheDocument();
    expect(within(grade).getByText("SAVED-FEEDBACK-ONE")).toBeInTheDocument();
    expect(within(grade).getByText("SAVED-GAP-ONE")).toBeInTheDocument();
  });

  it("shows a different saved grade for a different question", async () => {
    fakeServer({ "GET /quiz/q1": { body: stored("q1", [
      question("One?", saved(2, "RIGHT-ANSWER", "RIGHT-FEEDBACK")), question("Two?", saved(0, "BAD-ANSWER", "BAD-FEEDBACK", ["BAD-GAP"])),
      question("Three?"),
    ]) } });
    startAt("#/quiz/q1");
    render(<App />);
    await heading("Three?");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Two?");
    expect(answerBox()).toHaveValue("BAD-ANSWER");
    expect(within(screen.getByRole("region", { name: "Grade" })).getByText("Wrong")).toBeInTheDocument();
    expect(screen.getByText("BAD-FEEDBACK")).toBeInTheDocument();
  });

  it.each([
    [[2, 1, 0], "Quiz finished: 1 correct, 1 partly right, 1 wrong."],
    [[2, 2, 2], "Quiz finished: 3 correct, 0 partly right, 0 wrong."],
    [[0, 0, 1], "Quiz finished: 0 correct, 1 partly right, 2 wrong."],
  ])("opens at the summary when every question has a result (scores %j)", async (scores, summary) => {
    fakeServer({ "GET /quiz/q1": { body: stored("q1", scores.map((score, i) =>
      question(`Q${i + 1}?`, saved(score, `SAVED-ANSWER-${i + 1}`, "f")))) } });
    startAt("#/quiz/q1");
    render(<App />);
    expect(await heading("Quiz finished")).toBeInTheDocument();
    expect(screen.getByText(summary)).toBeInTheDocument();
    expect(screen.getByText("Your answer: SAVED-ANSWER-1")).toBeInTheDocument();
    expect(screen.getByText("Your answer: SAVED-ANSWER-3")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: /Your answer/ })).not.toBeInTheDocument();
  });

  it("sends quiz_id when it grades a question of a reloaded quiz", async () => {
    const calls = fakeServer({ "GET /quiz/q1": { body: stored("q1", [question("One?", saved(2, "A", "F")), question("Two?")]) } });
    startAt("#/quiz/q1");
    render(<App />);
    await heading("Two?");
    await userEvent.type(answerBox(), "late answer");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await screen.findByRole("region", { name: "Grade" });
    expect(gradeCalls(calls)).toHaveLength(1);
    expect(gradeCalls(calls)[0].body).toMatchObject({ quiz_id: "q1", question: "Two?", answer: "late answer" });
  });

  it("does not start a new quiz or ask the server to make one", async () => {
    const calls = fakeServer({ "GET /quiz/q1": { body: stored("q1", [question("One?")]) } });
    startAt("#/quiz/q1");
    render(<App />);
    await heading("One?");
    expect(calls.filter((call) => call.route === "POST /quiz")).toHaveLength(0);
  });
});

describe("24.17 a quiz that is not found", () => {
  /** The nearest part of the page around the message that holds a button. */
  function buttonNextTo(message: HTMLElement) {
    for (let node: HTMLElement | null = message; node; node = node.parentElement) {
      const buttons = within(node).queryAllByRole("button");
      if (buttons.length) return buttons[0];
    }
    throw new Error("No button next to the message");
  }

  it.each(["missing", "x9-_Q"])("says so, and offers a way back to the workspace (%s)", async (quizId) => {
    const calls = fakeServer();  // GET /quiz/<id> answers 404
    startAt(`#/quiz/${quizId}`);
    render(<App />);
    const message = await screen.findByText("This quiz was not found.");
    expect(calls.some((call) => call.route === `GET /quiz/${quizId}`)).toBe(true);
    expect(screen.queryByRole("textbox", { name: /Your answer/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Quiz finished" })).not.toBeInTheDocument();

    await userEvent.click(buttonNextTo(message));
    await waitFor(() => expect(screen.queryByText("This quiz was not found.")).not.toBeInTheDocument());
    expect(window.location.hash).not.toMatch(/quiz/);
    expect(window.location.hash).toMatch(/^(#\/?)?$/);
    expect(screen.getByRole("main", { name: "Chat" })).toBeInTheDocument();
  });

  it("does not say it for a quiz that exists", async () => {
    fakeServer({ "GET /quiz/q1": { body: stored("q1", [question("One?")]) } });
    startAt("#/quiz/q1");
    render(<App />);
    await heading("One?");
    expect(screen.queryByText("This quiz was not found.")).not.toBeInTheDocument();
  });
});
