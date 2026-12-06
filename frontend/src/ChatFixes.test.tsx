import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 0, max_sources: 25,
};
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Reply = { status?: number; body?: unknown };

/** A fake server. `answers` gives the reply to each POST /answers, in order; it may wait (a deferred reply). */
function fakeServer(answers: (() => Reply | Promise<Reply>)[]) {
  let next = 0;
  const asked: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    let reply: Reply = { status: 404, body: { detail: "Not found" } };
    if (route === "GET /account") reply = { body: ACCOUNT };
    else if (route === "GET /documents" || route === "GET /chat" || route === "GET /progress") reply = { body: [] };
    else if (route.startsWith("GET /due")) reply = { body: EMPTY_DUE };
    else if (route === "POST /answers") {
      asked.push(JSON.parse(options.body as string).question);
      reply = await answers[Math.min(next++, answers.length - 1)]();
    }
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return asked;
}

const ok = (text: string): Reply => ({ body: { answer: text, citations: [], insufficient_context: false } });
const fail = (status: number, detail: string): Reply => ({ status, body: { detail } });

const box = async () => (await screen.findByRole("textbox", { name: "Your question" })) as HTMLTextAreaElement;

async function ask(text: string) {
  const input = await box();
  await userEvent.type(input, text);
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
}

describe("24.42 a failed question stays in the box", () => {
  it.each([
    ["The model is busy.", 503, "Why is the sky blue?"],
    ["Daily limit reached.", 429, "What is mitosis?"],
  ])("keeps the typed question when the server says %s", async (detail, status, question) => {
    fakeServer([() => fail(status, detail)]);
    render(<App />);
    await ask(question);
    expect(await screen.findByText(detail)).toBeInTheDocument();
    expect((await box()).value).toBe(question);
  });

  it("keeps the question when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
      const route = `${options.method ?? "GET"} ${path}`;
      if (route === "POST /answers") throw new TypeError("Failed to fetch");
      const body = route === "GET /account" ? ACCOUNT : route.startsWith("GET /due") ? EMPTY_DUE : [];
      return new Response(JSON.stringify(body), { status: 200 });
    }));
    render(<App />);
    await ask("Where is the nucleus?");
    await waitFor(() => expect(screen.queryByRole("status", { name: "Writing an answer" })).not.toBeInTheDocument());
    await screen.findByText("Where is the nucleus?", { ignore: "textarea" });  // the question is in the thread
    expect((await box()).value).toBe("Where is the nucleus?");
  });

  it("keeps a question with several lines exactly as typed", async () => {
    fakeServer([() => fail(500, "Something broke.")]);
    render(<App />);
    const input = await box();
    await userEvent.type(input, "Line one{Shift>}{Enter}{/Shift}Line two");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Something broke.");
    expect(input.value).toBe("Line one\nLine two");
  });

  it("the question that failed can be sent again from the box", async () => {
    const asked = fakeServer([() => fail(503, "The model is busy."), () => ok("Because of Rayleigh scattering.")]);
    render(<App />);
    await ask("Why is the sky blue?");
    await screen.findByText("The model is busy.");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Because of Rayleigh scattering.")).toBeInTheDocument();
    expect(asked).toEqual(["Why is the sky blue?", "Why is the sky blue?"]);
  });

  it.each(["What is osmosis?", "Define entropy."])("a question that succeeds still clears the box (must not change): %s", async (question) => {
    fakeServer([() => ok("An answer.")]);
    render(<App />);
    await ask(question);
    await screen.findByText("An answer.");
    expect((await box()).value).toBe("");
  });

  it("the box is empty while the question is on its way, and holds it again only after it fails", async () => {
    let release!: (reply: Reply) => void;
    fakeServer([() => new Promise<Reply>((resolve) => { release = resolve; })]);
    render(<App />);
    await ask("Slow question");
    await screen.findByRole("status", { name: "Writing an answer" });
    expect((await box()).value).toBe("");
    release(fail(500, "Too slow."));
    await screen.findByText("Too slow.");
    expect((await box()).value).toBe("Slow question");
  });
});

// --- 24.43 -------------------------------------------------------------------------------------

type Move = { bottom: boolean };
const SCROLL_HEIGHT = 2000;
const CLIENT_HEIGHT = 500;
const BOTTOM = SCROLL_HEIGHT - CLIENT_HEIGHT;

/**
 * Makes the chat's scroll area report fixed sizes and records every way the page can move it:
 * a write to scrollTop, scrollTo, and scrollIntoView (on any element). Each move says if it ended at the bottom.
 */
function watchScroll(area: HTMLElement) {
  const moves: Move[] = [];
  const state = { top: 0 };
  Object.defineProperty(area, "scrollHeight", { configurable: true, get: () => SCROLL_HEIGHT });
  Object.defineProperty(area, "clientHeight", { configurable: true, get: () => CLIENT_HEIGHT });
  Object.defineProperty(area, "scrollTop", {
    configurable: true,
    get: () => state.top,
    set: (value: number) => { state.top = value; moves.push({ bottom: value >= BOTTOM }); },
  });
  area.scrollTo = ((first?: number | ScrollToOptions, second?: number) => {
    const top = typeof first === "object" ? first.top : second;
    if (top !== undefined) state.top = top;
    moves.push({ bottom: top !== undefined && top >= BOTTOM });
  }) as typeof area.scrollTo;
  Element.prototype.scrollIntoView = vi.fn(() => { moves.push({ bottom: true }); });
  return {
    moves,
    /** The user scrolls by hand (not a move by the page). */
    userScrollsTo(distanceFromBottom: number) { state.top = BOTTOM - distanceFromBottom; moves.length = 0; },
  };
}

describe("24.43 a new message scrolls the chat only when the user was near the bottom", () => {
  let hadScrollIntoView = false;
  beforeEach(() => { hadScrollIntoView = "scrollIntoView" in Element.prototype; });
  afterEach(() => {
    if (!hadScrollIntoView) delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  async function openChat() {
    render(<App />);
    await box();
    const area = screen.getByRole("log").parentElement as HTMLElement;
    return watchScroll(area);
  }

  it.each([0, 40, 79])("scrolls to the bottom when the user is %i px from it", async (distance) => {
    fakeServer([() => ok("Near answer.")]);
    const scroll = await openChat();
    scroll.userScrollsTo(distance);
    await ask("Near question");
    await screen.findByText("Near answer.");
    expect(scroll.moves.length).toBeGreaterThan(0);
    expect(scroll.moves.at(-1)?.bottom).toBe(true);
  });

  it.each([81, 300, 1500])("does not scroll when the user is %i px from the bottom", async (distance) => {
    fakeServer([() => ok("Far answer.")]);
    const scroll = await openChat();
    scroll.userScrollsTo(distance);
    await ask("Far question");
    await screen.findByText("Far answer.");
    expect(screen.getByText("Far question")).toBeInTheDocument();
    expect(scroll.moves).toEqual([]);
  });

  it("does not pull the user down when the answer arrives after they scrolled up", async () => {
    let release!: (reply: Reply) => void;
    fakeServer([() => new Promise<Reply>((resolve) => { release = resolve; })]);
    const scroll = await openChat();
    scroll.userScrollsTo(0);
    await ask("Waiting question");
    await screen.findByRole("status", { name: "Writing an answer" });
    scroll.userScrollsTo(600);  // the user reads older messages while the answer is written
    release(ok("Late answer."));
    await screen.findByText("Late answer.");
    expect(scroll.moves).toEqual([]);
  });

  it("scrolls for the answer when the user stayed near the bottom while it was written", async () => {
    let release!: (reply: Reply) => void;
    fakeServer([() => new Promise<Reply>((resolve) => { release = resolve; })]);
    const scroll = await openChat();
    scroll.userScrollsTo(10);
    await ask("Waiting question");
    await screen.findByRole("status", { name: "Writing an answer" });
    scroll.userScrollsTo(30);
    release(ok("Prompt answer."));
    await screen.findByText("Prompt answer.");
    expect(scroll.moves.at(-1)?.bottom).toBe(true);
  });
});
