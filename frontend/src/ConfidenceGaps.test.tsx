import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Gaps in the confidence tests (SPEC 25.3, 25.4, 25.6, 25.15): the rating is kept with the saved answer,
// the rating group goes after the grade, and a failed refresh of the Confidence part clears it.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const NOTES = {
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: [], has_file: false, module_id: null,
};
const CHUNK = { document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text: "Some passage text.", page: null, topic: null };
const QUESTIONS = ["Q one?", "Q two?"].map((question) => ({
  question, chunk_id: "doc1:0", document_id: "doc1", quote: null, key_points: ["a point"], page: null, topic: null,
}));
const DUE_ITEM = {
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0, answer: "OLD", feedback: "",
  missing_points: [], attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [], confidence: null,
};
const level = (confidence: number, count: number, correct: number) =>
  ({ confidence, count, correct, partly: 0, wrong: count - correct });
const modules = [{ module_id: "m-a", name: "Alpha", exam_date: null, document_count: 1 }, { module_id: "m-b", name: "Beta", exam_date: null, document_count: 0 }];

/** `calibration` is what GET /calibration gives next; a test changes it between requests. */
const server = {
  calibration: { status: 200, body: {} as unknown },
  calls: [] as { route: string; body: any }[],
};
const rated = (count: number, correct: number) => ({ status: 200, body: { levels: [level(1, 0, 0), level(2, 0, 0), level(3, count, correct)], sure_but_wrong: [] } });

function fakeServer() {
  server.calls = [];
  server.calibration = rated(3, 3);
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    server.calls.push({ route, body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    switch (route) {
      case "GET /account": return json(ACCOUNT);
      case "GET /documents": return json([NOTES]);
      case "GET /modules": return json(modules);
      case "GET /chat": return json([]);
      case "GET /progress": return json([]);
      case "GET /chunks/doc1:0": return json(CHUNK);
      case "GET /due": return json({ items: [DUE_ITEM], due_count: 1, next_due_at: null });
      case "GET /calibration": return json(server.calibration.body, server.calibration.status);
      case "POST /quiz": return json({ quiz_id: "qz1", questions: QUESTIONS });
      case "POST /quiz/grade": return json({ score: 2, feedback: "Well done.", missing_points: [] });
      default: return json({ detail: "Not found" }, 404);
    }
  }));
}

beforeEach(() => {
  window.location.hash = "";
  localStorage.clear();
  fakeServer();
});
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
const answerBox = () => screen.getByRole("textbox", { name: /Your answer/ });
const ratingGroup = () => screen.queryByRole("radiogroup", { name: "How sure are you?" });
const checkAnswer = () => userEvent.click(screen.getByRole("button", { name: "Check answer" }));

async function startQuiz() {
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  const setup = screen.getByRole("dialog", { name: "New practice quiz" });
  await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
  await screen.findByRole("heading", { name: "Q one?" });
}
async function answerFirst(level: string | null) {
  await userEvent.type(answerBox(), "my answer");
  if (level) await userEvent.click(within(screen.getByRole("radiogroup", { name: "How sure are you?" })).getByRole("radio", { name: level }));
  await checkAnswer();
  return screen.findByRole("region", { name: "Grade" });
}

describe("25.4 the rating group after the grade", () => {
  it.each([["Guess"], ["Sure"], [null]])("in a quiz, the group is gone after the grade (rating: %s)", async (level) => {
    render(<App />);
    await startQuiz();
    expect(ratingGroup()).toBeInTheDocument();
    await answerFirst(level);
    expect(ratingGroup()).not.toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("in a Review card, the group is gone after the grade", async () => {
    window.location.hash = "#/review";
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    expect(ratingGroup()).toBeInTheDocument();
    await answerFirst("Fairly sure");
    expect(ratingGroup()).not.toBeInTheDocument();
  });
});

describe("25.3 the rating stays with the answer that comes back with Previous", () => {
  async function backToFirst() {
    // Next question, then Previous: the first answer is shown again, graded.
    await waitFor(() => expect(document.activeElement).toBeInstanceOf(HTMLButtonElement));
    await userEvent.click(document.activeElement as HTMLElement);
    await screen.findByRole("heading", { name: "Q two?" });
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByRole("heading", { name: "Q one?" });
    return screen.findByRole("region", { name: "Grade" });
  }

  it.each([["Guess"], ["Fairly sure"], ["Sure"]])("shows 'How sure: %s' when the first answer is opened again", async (label) => {
    render(<App />);
    await startQuiz();
    await answerFirst(label);
    const region = await backToFirst();
    expect(within(region).getByText(`How sure: ${label}`)).toBeInTheDocument();
    expect(ratingGroup()).not.toBeInTheDocument();
  });

  it("shows no 'How sure' when the answer had no rating", async () => {
    render(<App />);
    await startQuiz();
    await answerFirst(null);
    const region = await backToFirst();
    expect(within(region).queryByText(/How sure/)).not.toBeInTheDocument();
  });

  it("keeps each answer's own rating", async () => {
    render(<App />);
    await startQuiz();
    await answerFirst("Guess");
    await waitFor(() => expect(document.activeElement).toBeInstanceOf(HTMLButtonElement));
    await userEvent.click(document.activeElement as HTMLElement);
    await screen.findByRole("heading", { name: "Q two?" });
    await userEvent.type(answerBox(), "second");
    await userEvent.click(within(screen.getByRole("radiogroup", { name: "How sure are you?" })).getByRole("radio", { name: "Sure" }));
    await checkAnswer();
    expect(within(await screen.findByRole("region", { name: "Grade" })).getByText("How sure: Sure")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByRole("heading", { name: "Q one?" });
    expect(within(screen.getByRole("region", { name: "Grade" })).getByText("How sure: Guess")).toBeInTheDocument();
  });
});

describe("25.6 a failed refresh of the Confidence part clears it", () => {
  async function openProgress() {
    window.location.hash = "#/progress";
    render(<App />);
    await screen.findByRole("heading", { name: "Progress" });
    await screen.findByText("Sure: 100% correct (3 of 3)");
  }

  it("Refresh with a failing /calibration removes the old numbers", async () => {
    await openProgress();
    server.calibration = { status: 500, body: { detail: "boom" } };
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Confidence" })).not.toBeInTheDocument());
    expect(screen.queryByText(/% correct/)).not.toBeInTheDocument();
  });

  it("Refresh with a good reply shows the new numbers (not the old ones)", async () => {
    await openProgress();
    server.calibration = rated(4, 1);
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText("Sure: 25% correct (1 of 4)");
    expect(screen.queryByText("Sure: 100% correct (3 of 3)")).not.toBeInTheDocument();
  });

  it("a module change with a failing /calibration removes the numbers of the old module", async () => {
    localStorage.setItem("shu.module", "m-a");
    await openProgress();
    server.calibration = { status: 500, body: { detail: "boom" } };
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Active module" }), "Beta");
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Confidence" })).not.toBeInTheDocument());
    expect(screen.queryByText(/% correct/)).not.toBeInTheDocument();
  });
});
