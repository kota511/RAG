import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const progress = (id: string, covered: number, toReview: number) => ({
  document_id: id, filename: id, chunk_count: 2, covered_chunks: covered, coverage: covered / 2,
  mastery: 0, questions_mastered: 0, questions_to_review: toReview, weak_parts: toReview, topics: [],
});
const doc = (id: string, filename: string, topics: string[]) => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics, has_file: false,
});
const NO_TOPICS = doc("doc1", "Biology notes.txt", []);
const ONE_TOPIC = doc("doc2", "Chemistry.pdf", ["Acids"]);
const MANY_TOPICS = doc("doc3", "History.pdf", ["Rome", "Greece", "Egypt"]);

type Reply = { status?: number; body?: unknown };

/** A fake server: each "METHOD /path" answers with a fixed reply; the calls are recorded. */
function fakeServer(routes: Record<string, Reply | ((body: unknown) => Reply)>) {
  const calls: { route: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ route, body });
    const found = routes[route];
    const reply = typeof found === "function" ? found(body) : found ?? { status: 404, body: { detail: "Not found" } };
    return new Response(reply.status === 204 ? null : JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

/** Opens the quiz dialog over the given sources. (setup.ts removes the fake server after each test.) */
async function openSetup(documents: unknown[], progressRows: unknown[] = []) {
  const calls = fakeServer({
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: documents }, "GET /chat": { body: [] }, "GET /progress": { body: progressRows },
    "POST /quiz": { body: { quiz_id: "quiz-1", questions: [{ question: "Q?", chunk_id: "x:0", document_id: "doc1" }] } },
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });  // progress arrives after the sources
  const setup = screen.getByRole("dialog", { name: "New practice quiz" });
  return { setup, calls };
}
const quizBodies = (calls: { route: string; body: unknown }[]) =>
  calls.filter((call) => call.route === "POST /quiz").map((call) => call.body as Record<string, unknown>);
const start = (setup: HTMLElement) => userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
const submitForm = async (setup: HTMLElement) => {
  fireEvent.submit(setup.querySelector("form")!);
  await new Promise((resolve) => setTimeout(resolve, 50));  // give a wrongly sent request time to show up
};

describe("quiz setup: kind of questions", () => {
  it.each([
    ["Whole source", "spread"], ["Weak spots", "weak"], ["Not done yet", "deep"],
  ])("sends the mode for the choice %s", async (label, mode) => {
    const { setup, calls } = await openSetup([NO_TOPICS], [progress("doc1", 1, 1)]);
    await userEvent.click(within(setup).getByRole("radio", { name: new RegExp(`^${label}`) }));
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)).toEqual([{ document_ids: ["doc1"], count: 5, mode, topic: null, depth: "mixed" }]);
  });

  it("sends mode topic and the picked topic name", async () => {
    const { setup, calls } = await openSetup([MANY_TOPICS]);
    await userEvent.click(within(setup).getByRole("radio", { name: "One topic" }));
    await userEvent.click(within(setup).getByRole("button", { name: /Rome/ }));
    await userEvent.click(screen.getByRole("option", { name: "Greece" }));
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)).toEqual([{ document_ids: ["doc3"], count: 5, mode: "topic", topic: "Greece", depth: "mixed" }]);
  });

  it("sends the first topic when none was picked", async () => {
    const { setup, calls } = await openSetup([MANY_TOPICS]);
    await userEvent.click(within(setup).getByRole("radio", { name: "One topic" }));
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "topic", topic: "Rome" });
  });

  it("sends topic null when the mode is not topic, even if the source has topics", async () => {
    const { setup, calls } = await openSetup([MANY_TOPICS]);
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "spread", topic: null });
  });
});

describe("quiz setup: the topic choice needs 2 topics", () => {
  it("is disabled with no topics and with one topic", async () => {
    const { setup } = await openSetup([NO_TOPICS, ONE_TOPIC]);
    expect(within(setup).getByRole("radio", { name: "One topic" })).toBeDisabled();  // Biology: no topics
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Biology notes.txt" }));
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Chemistry.pdf" }));
    expect(within(setup).getByRole("radio", { name: "One topic" })).toBeDisabled();  // Chemistry: one topic
  });

  it("is enabled with 3 topics and lists them", async () => {
    const { setup } = await openSetup([MANY_TOPICS]);
    const radio = within(setup).getByRole("radio", { name: "One topic" });
    expect(radio).toBeEnabled();
    await userEvent.click(radio);
    await userEvent.click(within(setup).getByRole("button", { name: /Rome/ }));
    expect(within(setup).getAllByRole("option").map((option) => option.textContent)).toEqual(["Rome", "Greece", "Egypt"]);
  });

  it("sends spread and topic null when topic was chosen but the source now has one topic", async () => {
    const { setup, calls } = await openSetup([MANY_TOPICS, ONE_TOPIC]);
    await userEvent.click(within(setup).getByRole("radio", { name: "One topic" }));  // History.pdf: 3 topics
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Chemistry.pdf" }));
    await userEvent.click(within(setup).getByRole("checkbox", { name: "History.pdf" }));  // only Chemistry.pdf: 1 topic
    expect(within(setup).getByRole("radio", { name: "Whole source" })).toBeChecked();
    expect(within(setup).queryByLabelText("Topic")).not.toBeInTheDocument();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)).toEqual([{ document_ids: ["doc2"], count: 5, mode: "spread", topic: null, depth: "mixed" }]);
  });
});

describe("quiz setup: length", () => {
  it.each([["Quick", 5], ["Standard", 10], ["Full", null]])("sends count for %s", async (label, count) => {
    const { setup, calls } = await openSetup([NO_TOPICS]);
    await userEvent.click(within(setup).getByRole("radio", { name: new RegExp(`^${label}`) }));
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)).toEqual([{ document_ids: ["doc1"], count, mode: "spread", topic: null, depth: "mixed" }]);
  });
});

describe("quiz setup: no source ticked", () => {
  it("disables Start and sends nothing when the form is submitted another way", async () => {
    const { setup, calls } = await openSetup([NO_TOPICS, ONE_TOPIC]);
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Biology notes.txt" }));
    expect(within(setup).getByRole("checkbox", { name: "Biology notes.txt" })).not.toBeChecked();
    expect(within(setup).getByRole("button", { name: "Start quiz" })).toBeDisabled();
    await submitForm(setup);
    expect(quizBodies(calls)).toEqual([]);
    expect(screen.queryByRole("main", { name: "Quiz" })).not.toBeInTheDocument();
  });

  it("sends nothing when the last ticked source of three is unticked", async () => {
    const { setup, calls } = await openSetup([NO_TOPICS, ONE_TOPIC, MANY_TOPICS]);
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Biology notes.txt" }));
    await submitForm(setup);
    expect(quizBodies(calls)).toEqual([]);
  });
});
