import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { api } from "./api";

// Guards that no other test locked: each test fails when its guard is removed.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: [], has_file: false,
}];
const CHUNK = { document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text: "Some passage text.", page: null, topic: null };
const QUESTIONS = ["Q one?", "Q two?", "Q three?"].map((text) => ({
  question: text, chunk_id: "doc1:0", document_id: "doc1", quote: null, key_points: ["a point"], page: null, topic: null,
}));
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Reply = { status?: number; body?: unknown };

/**
 * A fake server. Routes match on method and path. `urls` holds every URL the page asked for, exactly as sent.
 * `chat` may be a promise: the saved chat then arrives when the test says so.
 */
function fakeServer(over: { chat?: Promise<unknown[]>; routes?: Record<string, Reply> } = {}) {
  const urls: string[] = [];
  const routes: Record<string, Reply> = {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /progress": { body: [] },
    "GET /due": { body: EMPTY_DUE }, "GET /chunks/doc1:0": { body: CHUNK },
    "POST /quiz": { body: { quiz_id: "qz1", questions: QUESTIONS } },
    ...over.routes,
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    urls.push(`${options.method ?? "GET"} ${url}`);
    const route = `${options.method ?? "GET"} ${decodeURIComponent(url.split("?")[0])}`;
    if (route === "GET /chat") return new Response(JSON.stringify(await (over.chat ?? [])), { status: 200 });
    const reply = routes[route] ?? { status: 404, body: { detail: "Not found" } };
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return urls;
}

beforeEach(() => window.history.replaceState(null, "", "/"));

describe("24.15 a quiz link with an encoded character asks the server for the decoded ID", () => {
  it.each([
    ["#/quiz/a%20b", "GET /quiz/a%20b"],      // the ID is "a b"
    ["#/quiz/%C3%A9", "GET /quiz/%C3%A9"],    // the ID is "é"
  ])("%s", async (hash, expected) => {
    const urls = fakeServer();
    window.history.replaceState(null, "", `/${hash}`);
    render(<App />);
    await waitFor(() => expect(urls.filter((url) => url.startsWith("GET /quiz/"))).toEqual([expected]));
  });
});

describe("24.37 Skip puts the question on the Previous trail", () => {
  it("after Skip, Previous returns to the skipped question", async () => {
    fakeServer();
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
    await userEvent.click(within(screen.getByRole("dialog", { name: "New practice quiz" })).getByRole("button", { name: "Start quiz" }));
    await screen.findByRole("heading", { name: "Q one?" });
    await userEvent.click(screen.getByRole("button", { name: "Skip" }));
    await screen.findByRole("heading", { name: "Q two?" });
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByRole("heading", { name: "Q one?" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Q two?" })).not.toBeInTheDocument();
  });
});

describe("24.40 a 413 with no JSON body gives the too large message", () => {
  it("a bare 413, as a proxy sends it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 413 })));
    await expect(api("POST", "/documents", new FormData())).rejects.toThrow("File is too large (max 10 MB)");
  });

  it("a 413 with a server message shows that message (guard)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Page is too large" }), { status: 413 })));
    await expect(api("POST", "/documents", {})).rejects.toThrow("Page is too large");
  });
});

describe("24.54 the saved chat opens at the bottom", () => {
  const SCROLL_HEIGHT = 2000;

  it("scrolls the list to the bottom after the saved messages load", async () => {
    let release!: (messages: unknown[]) => void;
    fakeServer({ chat: new Promise<unknown[]>((resolve) => { release = resolve; }) });
    render(<App />);
    await screen.findByRole("textbox", { name: "Your question" });
    const area = screen.getByRole("log").parentElement as HTMLElement;
    let top = 0;
    Object.defineProperty(area, "scrollHeight", { configurable: true, get: () => SCROLL_HEIGHT });
    Object.defineProperty(area, "clientHeight", { configurable: true, get: () => 500 });
    Object.defineProperty(area, "scrollTop", { configurable: true, get: () => top, set: (value: number) => { top = value; } });
    release([{
      question: "What is saved?", answer: "A saved answer.", citations: [], insufficient_context: false,
      asked_at: "2026-11-28T14:45:00Z",
    }]);
    await screen.findByText("A saved answer.");
    expect(top).toBe(SCROLL_HEIGHT);
  });
});

describe("24.44 the Add source menu closes on Escape only", () => {
  const opener = (sources: HTMLElement) => within(sources).getByRole("button", { name: "Add source" });
  const menuOpen = () => screen.queryByRole("button", { name: "Website link" }) !== null;
  async function open() {
    fakeServer();
    render(<App />);
    const sources = await screen.findByRole("complementary", { name: "Knowledge base" });
    await within(sources).findByText("Biology notes.txt");
    await userEvent.click(opener(sources));
    expect(menuOpen()).toBe(true);
    return sources;
  }

  it.each(["a", "{ArrowDown}", "{Shift}"])("the key %s leaves the menu open", async (key) => {
    await open();
    await userEvent.keyboard(key);
    expect(menuOpen()).toBe(true);
  });

  it("Escape closes it and the focus returns to Add source (guard)", async () => {
    const sources = await open();
    await userEvent.keyboard("{Escape}");
    expect(menuOpen()).toBe(false);
    expect(opener(sources)).toHaveFocus();
  });
});
