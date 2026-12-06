import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { api } from "./api";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
}];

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

describe("api", () => {
  it("turns the server's error detail into the message", async () => {
    fakeServer({ "GET /x": { status: 400, body: { detail: "You have 25 sources. Delete one to add another." } } });
    await expect(api("GET", "/x")).rejects.toThrow("You have 25 sources. Delete one to add another.");
  });

  it("joins validation errors and explains a proxy's 413", async () => {
    fakeServer({
      "POST /v": { status: 422, body: { detail: [{ msg: "too long" }, { msg: "missing" }] } },
      "POST /big": { status: 413, body: null },
    });
    await expect(api("POST", "/v", {})).rejects.toThrow("too long; missing");
    await expect(api("POST", "/big", {})).rejects.toThrow("File is too large (max 10 MB)");
  });
});

describe("App", () => {
  it("shows the sign-in screen when there is no session", async () => {
    fakeServer({ "GET /account": { status: 401, body: { detail: "Not signed in" } } });
    render(<App />);
    expect(await screen.findByRole("link", { name: /sign in with google/i })).toHaveAttribute("href", "/auth/login");
    expect(screen.queryByRole("button", { name: "Your profile" })).not.toBeInTheDocument();
  });

  it("lists the user's sources and shows their profile", async () => {
    fakeServer({ "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] } });
    render(<App />);
    const sources = await screen.findByRole("complementary", { name: "Knowledge base" });
    expect(await within(sources).findByText("Biology notes.txt")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Your profile" }));
    const profile = screen.getByRole("dialog", { name: "Sam Student" });
    expect(within(profile).getByText(/^4/, { selector: "strong" })).toHaveTextContent("4 of 150");
  });

  it("asks a question and shows the answer with its source passage", async () => {
    const calls = fakeServer({
      "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
      "POST /answers": {
        body: {
          answer: "Light splits **water**.\n- ATP\n- NADPH", insufficient_context: false,
          citations: [{ document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text: "Light splits water.", score: 1, page: null }],
        },
      },
    });
    render(<App />);
    const input = await screen.findByLabelText("Your question");
    await userEvent.type(input, "Why light?{Enter}");

    expect(await screen.findByText("water", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByText("NADPH", { selector: "li" })).toBeInTheDocument();
    expect(calls.find((call) => call.route === "POST /answers")?.body).toEqual({ question: "Why light?", limit: 8, use_chat_history: true });

    await userEvent.click(screen.getByRole("button", { name: /Source 1/ }));
    expect(screen.getByText("Light splits water.")).toBeInTheDocument();
  });

  it("starts one quiz over two sources, with a length and a kind of question", async () => {
    const two = [...DOCUMENTS, { ...DOCUMENTS[0], document_id: "doc2", filename: "Chemistry.pdf" }];
    const calls = fakeServer({
      "GET /account": { body: ACCOUNT }, "GET /documents": { body: two }, "GET /chat": { body: [] },
      "POST /quiz": { body: { quiz_id: "quiz-1", questions: [{ question: "Why does salt dissolve?", chunk_id: "doc2:0", document_id: "doc2" }] } },
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const setup = screen.getByRole("dialog", { name: "New practice quiz" });
    expect(within(setup).getByRole("checkbox", { name: "Biology notes.txt" })).toBeChecked();  // the first source by default
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Chemistry.pdf" }));
    expect(within(setup).getByRole("radio", { name: "One topic" })).toBeDisabled();  // topics belong to one source
    await userEvent.click(within(setup).getByRole("radio", { name: "Why and how" }));
    await userEvent.click(within(setup).getByRole("radio", { name: /Full/ }));
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));

    const quiz = await screen.findByRole("main", { name: "Quiz" });
    expect(within(quiz).getByText("Why does salt dissolve?")).toBeInTheDocument();
    expect(within(quiz).getByText("Chemistry.pdf")).toBeInTheDocument();  // each question names its source
    expect(calls.find((call) => call.route === "POST /quiz")?.body).toEqual({
      document_ids: ["doc1", "doc2"], count: null, mode: "spread", topic: null, depth: "why",
    });
  });

  it("goes back to the sign-in screen when the session ends mid-use", async () => {
    let signedIn = true;
    fakeServer({
      "GET /account": () => (signedIn ? { body: ACCOUNT } : { status: 401 }),
      "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
      "POST /answers": { status: 401, body: { detail: "Not signed in" } },
    });
    render(<App />);
    const input = await screen.findByLabelText("Your question");
    signedIn = false;
    await userEvent.type(input, "Hello?{Enter}");
    expect(await screen.findByRole("link", { name: /sign in with google/i })).toBeInTheDocument();
  });
});
