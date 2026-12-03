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
    const sources = await screen.findByRole("complementary", { name: "Sources" });
    expect(await within(sources).findByText("Biology notes.txt")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Your profile" }));
    expect(screen.getByText("Sam Student")).toBeInTheDocument();
    expect(screen.getByText(/4/, { selector: ".meter-row strong" })).toHaveTextContent("4 of 150");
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
    expect(calls.find((call) => call.route === "POST /answers")?.body).toEqual({ question: "Why light?", limit: 5, use_chat_history: true });

    await userEvent.click(screen.getByRole("button", { name: /Source 1/ }));
    expect(screen.getByText("Light splits water.")).toBeInTheDocument();
  });

  it("goes back to the sign-in screen when the session ends mid-use", async () => {
    let signedIn = true;
    fakeServer({
      "GET /account": () => (signedIn ? { body: ACCOUNT } : { status: 401 }),
      "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
      "POST /answers": { status: 401, body: { detail: "Not signed in" } },
    });
    render(<App />);
    signedIn = false;
    await userEvent.type(await screen.findByLabelText("Your question"), "Hello?{Enter}");
    expect(await screen.findByRole("link", { name: /sign in with google/i })).toBeInTheDocument();
  });
});
