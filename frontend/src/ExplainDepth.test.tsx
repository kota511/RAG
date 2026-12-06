import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 25.2 the quiz setup dialog offers the depth "Explain it back" and sends depth: "explain".

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const NOTES = {
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: [], has_file: false,
};
const HINT = "Explain the idea in your own words. Longer answers.";

type Call = { route: string; body: any };

function fakeServer() {
  const calls: Call[] = [];
  const replies: Record<string, unknown> = {
    "GET /account": ACCOUNT, "GET /documents": [NOTES], "GET /chat": [], "GET /progress": [],
    "POST /quiz": { quiz_id: "quiz-1", questions: [{ question: "Q?", chunk_id: "doc1:0", document_id: "doc1" }] },
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path] = url.split("?");
    const route = `${options.method ?? "GET"} ${path}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ route, body });
    if (!(route in replies)) return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    return new Response(JSON.stringify(replies[route]), { status: 200 });
  }));
  return calls;
}

beforeEach(() => { window.location.hash = ""; });
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });

async function openSetup() {
  const calls = fakeServer();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  return { setup: screen.getByRole("dialog", { name: "New practice quiz" }), calls };
}
const depthGroup = (setup: HTMLElement) => within(setup).getByRole("group", { name: "Kind of questions" });
const quizBodies = (calls: Call[]) => calls.filter((call) => call.route === "POST /quiz").map((call) => call.body);
const text = (node: HTMLElement) => (node.textContent ?? "").replace(/\s+/g, " ");

describe("25.2 Explain it back", () => {
  it("is offered as a fifth depth choice, not chosen at first", async () => {
    const { setup } = await openSetup();
    expect(within(depthGroup(setup)).getAllByRole("radio")).toHaveLength(5);
    expect(within(depthGroup(setup)).getByRole("radio", { name: "Explain it back" })).not.toBeChecked();
    expect(within(depthGroup(setup)).getByRole("radio", { name: "Mixed" })).toBeChecked();
  });

  it("shows the hint when it is picked", async () => {
    const { setup } = await openSetup();
    await userEvent.click(within(setup).getByRole("radio", { name: "Explain it back" }));
    expect(within(setup).getByRole("radio", { name: "Explain it back" })).toBeChecked();
    expect(text(setup)).toContain(HINT);
  });

  it("sends depth: explain when it is picked", async () => {
    const { setup, calls } = await openSetup();
    await userEvent.click(within(setup).getByRole("radio", { name: "Explain it back" }));
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)).toHaveLength(1);
    expect(quizBodies(calls)[0]).toMatchObject({ document_ids: ["doc1"], depth: "explain" });
  });

  it.each([["Mixed", "mixed"], ["Key facts", "facts"], ["Why and how", "why"], ["Apply it", "apply"]])(
    "still sends depth %s as %s (guard: passes before the change)", async (label, depth) => {
      const { setup, calls } = await openSetup();
      await userEvent.click(within(setup).getByRole("radio", { name: label }));
      await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
      await screen.findByRole("main", { name: "Quiz" });
      expect(quizBodies(calls)[0].depth).toBe(depth);
    });

  it("sends the old depth again after switching away from Explain it back", async () => {
    const { setup, calls } = await openSetup();
    await userEvent.click(within(setup).getByRole("radio", { name: "Explain it back" }));
    await userEvent.click(within(setup).getByRole("radio", { name: "Apply it" }));
    expect(within(setup).getByRole("radio", { name: "Explain it back" })).not.toBeChecked();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0].depth).toBe("apply");
  });

  it("sends depth mixed when no depth is touched", async () => {
    const { setup, calls } = await openSetup();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0].depth).toBe("mixed");
  });
});
