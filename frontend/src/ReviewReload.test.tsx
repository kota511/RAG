import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 24.48 coming back to Review from another view loads its lists again; the chosen tab,
// the score filter and a half-typed answer stay.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
}];
const item = (question: string, score = 0) => ({
  question, chunk_id: `doc1:${question}`, document_id: "doc1", score, answer: "OLD", feedback: "", missing_points: [],
  attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [],
});

type Item = ReturnType<typeof item>;
/** A fake server whose due list and answered list can change between requests. */
function fakeServer(state: { due: Item[]; history: Item[] }) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path, query = ""] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    calls.push(route);
    const params = new URLSearchParams(query);
    let body: unknown = null;
    if (route === "GET /account") body = ACCOUNT;
    else if (route === "GET /documents") body = DOCUMENTS;
    else if (route === "GET /chat" || route === "GET /progress") body = [];
    else if (route === "GET /due") body = { items: state.due, due_count: state.due.length, next_due_at: null };
    else if (route === "GET /history") {
      const score = params.get("score");
      body = state.history.filter((entry) => score === null || entry.score === Number(score));
    } else return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    return new Response(JSON.stringify(body), { status: 200 });
  }));
  return { count: (route: string) => calls.filter((call) => call === route).length };
}

beforeEach(() => window.history.replaceState(null, "", "/#/review"));

const mainNav = () => within(screen.getByRole("navigation", { name: "Main" }));
async function away(view: "Progress" | "Workspace") {
  await userEvent.click(mainNav().getByRole("button", { name: view }));
  if (view === "Progress") await screen.findByRole("heading", { name: "Progress" });
  else await screen.findByRole("button", { name: "Practice quiz" });
}
async function back() {
  await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
  await screen.findByRole("heading", { name: "Review" });
}

describe("24.48 Review loads its due list again when the user comes back", () => {
  it.each([
    ["Progress" as const, ["Old due?"], ["Brand new due?"]],
    ["Workspace" as const, ["First due?", "Second due?"], ["Third due?"]],
  ])("after %s, a changed due list shows and GET /due is asked again", async (view, before, after) => {
    const state = { due: before.map((q) => item(q)), history: [] as Item[] };
    const server = fakeServer(state);
    render(<App />);
    expect(await screen.findByText(before[0])).toBeInTheDocument();
    const firstCount = server.count("GET /due");

    state.due = after.map((q) => item(q));
    await away(view);
    await back();

    expect(await screen.findByText(after[0])).toBeInTheDocument();
    for (const gone of before) expect(screen.queryByText(gone)).not.toBeInTheDocument();
    expect(server.count("GET /due")).toBeGreaterThan(firstCount);
  });

  it("drops an item that was done in between", async () => {
    const state = { due: [item("Only one?")], history: [] as Item[] };
    fakeServer(state);
    render(<App />);
    expect(await screen.findByText("Only one?")).toBeInTheDocument();
    state.due = [];
    await away("Progress");
    await back();
    await waitFor(() => expect(screen.queryByText("Only one?")).not.toBeInTheDocument());
  });
});

describe("24.48 the answered list is loaded again when All answered is open", () => {
  it.each([
    ["Progress" as const, [item("Old answered?", 2)], [item("Old answered?", 2), item("Fresh answered?", 2)]],
    ["Workspace" as const, [item("Alpha?", 1), item("Beta?", 1)], [item("Gamma?", 1)]],
  ])("after %s, a changed answered list shows and GET /history is asked again", async (view, before, after) => {
    const state = { due: [] as Item[], history: before };
    const server = fakeServer(state);
    render(<App />);
    await userEvent.click(await screen.findByRole("tab", { name: "All answered" }));
    expect(await screen.findByText(before[0].question)).toBeInTheDocument();
    const firstCount = server.count("GET /history");

    state.history = after;
    await away(view);
    await back();

    expect(screen.getByRole("tab", { name: "All answered" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText(after[after.length - 1].question)).toBeInTheDocument();
    for (const gone of before.filter((b) => !after.some((a) => a.question === b.question))) {
      expect(screen.queryByText(gone.question)).not.toBeInTheDocument();
    }
    expect(server.count("GET /history")).toBeGreaterThan(firstCount);
  });

  it.each([
    ["Wrong", [item("W one?", 0), item("R one?", 2)], [item("W one?", 0), item("W two?", 0), item("R one?", 2)], "W two?", "R one?"],
    ["Correct", [item("R one?", 2), item("W one?", 0)], [item("R one?", 2), item("R two?", 2), item("W one?", 0)], "R two?", "W one?"],
  ])("keeps the %s filter and applies it to the new list", async (label, before, after, fresh, other) => {
    const state = { due: [] as Item[], history: before };
    fakeServer(state);
    render(<App />);
    await userEvent.click(await screen.findByRole("tab", { name: "All answered" }));
    await userEvent.click(await screen.findByRole("button", { name: label }));
    await screen.findByText(label === "Wrong" ? "W one?" : "R one?");

    state.history = after;
    await away("Progress");
    await back();

    expect(await screen.findByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByText(fresh)).toBeInTheDocument();
    expect(screen.queryByText(other)).not.toBeInTheDocument();
  });

  it("does not ask for the answered list when the Due now tab is open", async () => {
    const state = { due: [item("Due one?")], history: [item("Hidden?", 2)] };
    const server = fakeServer(state);
    render(<App />);
    expect(await screen.findByText("Due one?")).toBeInTheDocument();
    const before = server.count("GET /history");
    await away("Progress");
    await back();
    expect(screen.getByRole("tab", { name: "Due now" })).toHaveAttribute("aria-selected", "true");
    expect(server.count("GET /history")).toBe(before);
  });
});

describe("24.48 a half-typed answer stays when its question is still in the list", () => {
  it.each(["half typed answer", "another draft, 2 parts"])("keeps %s after the due list is loaded again", async (draft) => {
    const state = { due: [item("Stays?"), item("Goes?")], history: [] as Item[] };
    const server = fakeServer(state);
    render(<App />);
    await screen.findByText("Stays?");
    await userEvent.click((await screen.findAllByRole("button", { name: "Answer again" }))[0]);
    await userEvent.type(screen.getByRole("textbox", { name: /Your answer/ }), draft);
    const firstCount = server.count("GET /due");

    state.due = [item("Stays?"), item("New one?")];
    await away("Progress");
    await back();

    expect(await screen.findByText("New one?")).toBeInTheDocument();
    expect(server.count("GET /due")).toBeGreaterThan(firstCount);
    expect(screen.getByRole("textbox", { name: /Your answer/ })).toHaveValue(draft);
  });
});
