import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 24.15 the view lives in the URL hash; 24.36 Review keeps its state; 24.39 phone bar due badge.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
}];
const reviewItem = (question: string, score: number) => ({
  question, chunk_id: "doc1:0", document_id: "doc1", score, answer: "OLD", feedback: "", missing_points: [],
  attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [],
});
const DUE_ITEMS = [reviewItem("Why does salt dissolve?", 0)];
const HISTORY = [reviewItem("Wrong one?", 0), reviewItem("Partly one?", 1), reviewItem("Right one?", 2)];

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown, params: URLSearchParams) => Reply);

/** A fake server. Routes are matched on method and path only. */
function fakeServer(dueCount = 0) {
  const routes: Record<string, Handler> = {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
    "GET /progress": { body: [] },
    "GET /due": { body: { items: DUE_ITEMS, due_count: dueCount, next_due_at: null } },
    "GET /history": (_body, params) => {
      const score = params.get("score");
      return { body: HISTORY.filter((entry) => score === null || entry.score === Number(score)) };
    },
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path, query = ""] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    const found = routes[route];
    const reply = typeof found === "function" ? found(body, new URLSearchParams(query)) : found ?? { status: 404, body: { detail: "Not found" } };
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
}

/** Sets the address before the page starts (no event is sent). */
const startAt = (hash: string) => window.history.replaceState(null, "", `/${hash}`);
beforeEach(() => startAt(""));

const mainNav = () => within(screen.getByRole("navigation", { name: "Main" }));
const phoneNav = () => within(screen.getByRole("navigation", { name: "Views" }));
const waitForApp = () => screen.findByRole("button", { name: "Practice quiz" });
const reviewHeading = () => screen.queryByRole("heading", { name: "Review" });
const progressHeading = () => screen.queryByRole("heading", { name: "Progress" });
const onWorkspace = () => screen.getByRole("main", { name: "Chat" });

describe("24.15 loading the page with a hash opens that view", () => {
  it("#/review opens Review", async () => {
    fakeServer();
    startAt("#/review");
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Review" })).toBeInTheDocument();
    expect(progressHeading()).not.toBeInTheDocument();
  });

  it("#/progress opens Progress", async () => {
    fakeServer();
    startAt("#/progress");
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Progress" })).toBeInTheDocument();
    expect(reviewHeading()).not.toBeInTheDocument();
  });

  it("#/ opens the workspace", async () => {
    fakeServer();
    startAt("#/");
    render(<App />);
    await waitForApp();
    expect(onWorkspace()).toBeInTheDocument();
    expect(reviewHeading()).not.toBeInTheDocument();
    expect(progressHeading()).not.toBeInTheDocument();
  });

  it.each(["#/nonsense", "#/reviews", "#review", "#/review/extra/x", "#/quizzes", "#"])(
    "an unknown hash (%s) opens the workspace", async (hash) => {
      fakeServer();
      startAt(hash);
      render(<App />);
      await waitForApp();
      expect(onWorkspace()).toBeInTheDocument();
      expect(reviewHeading()).not.toBeInTheDocument();
      expect(progressHeading()).not.toBeInTheDocument();
    });
});

describe("24.15 a tab click sets the hash", () => {
  it("sets #/review, #/progress and #/ on the top bar tabs", async () => {
    fakeServer();
    render(<App />);
    await waitForApp();
    await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
    expect(window.location.hash).toBe("#/review");
    await userEvent.click(mainNav().getByRole("button", { name: "Progress" }));
    expect(window.location.hash).toBe("#/progress");
    await userEvent.click(mainNav().getByRole("button", { name: "Workspace" }));
    expect(window.location.hash).toBe("#/");
  });

  it("sets the hash from the phone bar and from the Shu button", async () => {
    fakeServer();
    render(<App />);
    await waitForApp();
    await userEvent.click(phoneNav().getByRole("button", { name: /^Progress/ }));
    expect(window.location.hash).toBe("#/progress");
    expect(await screen.findByRole("heading", { name: "Progress" })).toBeInTheDocument();
    await userEvent.click(phoneNav().getByRole("button", { name: /^Review/ }));
    expect(window.location.hash).toBe("#/review");
    await userEvent.click(screen.getByRole("button", { name: "Shu, back to the workspace" }));
    expect(window.location.hash).toBe("#/");
    expect(onWorkspace()).toBeInTheDocument();
  });

  it("changes the shown view when the hash changes from outside", async () => {
    fakeServer();
    render(<App />);
    await waitForApp();
    window.location.hash = "#/progress";
    expect(await screen.findByRole("heading", { name: "Progress" })).toBeInTheDocument();
    window.location.hash = "#/review";
    expect(await screen.findByRole("heading", { name: "Review" })).toBeInTheDocument();
    expect(progressHeading()).not.toBeInTheDocument();
  });
});

describe("24.15 the browser Back button returns to the view before", () => {
  it("goes back from Progress to Review and then to the workspace", async () => {
    fakeServer();
    render(<App />);
    await waitForApp();
    await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
    await screen.findByRole("heading", { name: "Review" });
    await userEvent.click(mainNav().getByRole("button", { name: "Progress" }));
    await screen.findByRole("heading", { name: "Progress" });

    window.history.back();
    await waitFor(() => expect(window.location.hash).toBe("#/review"));
    expect(await screen.findByRole("heading", { name: "Review" })).toBeInTheDocument();
    expect(progressHeading()).not.toBeInTheDocument();

    window.history.back();
    await waitFor(() => expect(window.location.hash).toMatch(/^(#\/?)?$/));
    await waitFor(() => expect(reviewHeading()).not.toBeInTheDocument());
    expect(onWorkspace()).toBeInTheDocument();
  });

  it("goes back and then forward through the views", async () => {
    fakeServer();
    render(<App />);
    await waitForApp();
    await userEvent.click(mainNav().getByRole("button", { name: "Progress" }));
    await screen.findByRole("heading", { name: "Progress" });
    await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
    await screen.findByRole("heading", { name: "Review" });
    window.history.back();
    expect(await screen.findByRole("heading", { name: "Progress" })).toBeInTheDocument();
    window.history.forward();
    expect(await screen.findByRole("heading", { name: "Review" })).toBeInTheDocument();
  });
});

describe("24.36 Review keeps its state when the user goes to another view and back", () => {
  async function openReview() {
    await waitForApp();
    await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
    await screen.findByRole("heading", { name: "Review" });
  }
  async function awayAndBack() {
    await userEvent.click(mainNav().getByRole("button", { name: "Progress" }));
    await screen.findByRole("heading", { name: "Progress" });
    await userEvent.click(mainNav().getByRole("button", { name: /^Review/ }));
    await screen.findByRole("heading", { name: "Review" });
  }

  it.each(["Wrong", "Partly right", "Correct"])("keeps the All answered tab and the %s filter", async (label) => {
    fakeServer();
    render(<App />);
    await openReview();
    await userEvent.click(screen.getByRole("tab", { name: "All answered" }));
    await userEvent.click(await screen.findByRole("button", { name: label }));
    expect(screen.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
    await awayAndBack();
    expect(screen.getByRole("tab", { name: "All answered" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Due now" })).toHaveAttribute("aria-selected", "false");
    expect(await screen.findByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "false");
  });

  it.each(["half typed answer", "a different draft, with 2 parts"])("keeps a half-typed answer (%s)", async (draft) => {
    fakeServer();
    render(<App />);
    await openReview();
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    await userEvent.type(screen.getByRole("textbox", { name: /Your answer/ }), draft);
    await awayAndBack();
    expect(screen.getByRole("textbox", { name: /Your answer/ })).toHaveValue(draft);
  });

  it("starts with the Due now tab on the first visit (must not change)", async () => {
    fakeServer();
    render(<App />);
    await openReview();
    expect(screen.getByRole("tab", { name: "Due now" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "All answered" })).toHaveAttribute("aria-selected", "false");
  });
});

describe("24.39 the phone bottom bar shows the due count on Review", () => {
  it.each([3, 12])("shows %i on the Review button of the phone bar", async (count) => {
    fakeServer(count);
    render(<App />);
    await waitForApp();
    await waitFor(() => expect(mainNav().getByRole("button", { name: /^Review/ })).toHaveTextContent(String(count)));
    expect(phoneNav().getByRole("button", { name: /^Review/ })).toHaveTextContent(String(count));
    expect(phoneNav().getByRole("button", { name: /^Review/ })).toHaveAccessibleName(new RegExp(`${count} due`));
  });

  it("shows no badge at count 0, on either bar (must not change)", async () => {
    fakeServer(0);
    render(<App />);
    await waitForApp();
    await new Promise((resolve) => setTimeout(resolve, 40));
    expect(phoneNav().getByRole("button", { name: /^Review/ })).toHaveTextContent(/^Review$/);
    expect(mainNav().getByRole("button", { name: /^Review/ })).toHaveTextContent(/^Review$/);
  });

  it("puts no badge on the other phone tabs", async () => {
    fakeServer(5);
    render(<App />);
    await waitForApp();
    await waitFor(() => expect(mainNav().getByRole("button", { name: /^Review/ })).toHaveTextContent("5"));
    for (const name of ["Sources", "Workspace", "Progress"]) {
      expect(phoneNav().getByRole("button", { name })).not.toHaveTextContent(/\d/);
    }
  });
});

describe("24.56 Back and Forward around a quiz link", () => {
  const QUESTIONS = ["Q one?", "Q two?"].map((text) => ({
    question: text, chunk_id: "doc1:0", document_id: "doc1", quote: null, key_points: ["a point"], page: null, topic: null,
  }));
  const STORED = { quiz_id: "qz1", created_at: "2026-12-05T10:00:00+00:00", document_ids: ["doc1"], questions: QUESTIONS };

  /** The fake server of this file, plus the quiz routes. Returns the list of calls. */
  function quizServer() {
    const calls: string[] = [];
    const routes: Record<string, Reply> = {
      "GET /account": { body: ACCOUNT }, "GET /documents": { body: DOCUMENTS }, "GET /chat": { body: [] },
      "GET /progress": { body: [] }, "GET /due": { body: { items: [], due_count: 0, next_due_at: null } },
      "POST /quiz": { body: { quiz_id: "qz1", questions: QUESTIONS } },
      "GET /quiz/qz1": { body: STORED },
    };
    vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
      const route = `${options.method ?? "GET"} ${decodeURIComponent(url.split("?")[0])}`;
      calls.push(route);
      const reply = routes[route] ?? { status: 404, body: { detail: "Not found" } };
      return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
    }));
    return calls;
  }
  const quizOnScreen = () => screen.queryByRole("heading", { name: "Q one?" });

  async function startFromWorkspace() {
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const setup = await screen.findByRole("dialog", { name: "New practice quiz" });
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    expect(await screen.findByRole("heading", { name: "Q one?" })).toBeInTheDocument();
    expect(window.location.hash).toBe("#/quiz/qz1");
  }

  it("Back hides the quiz and shows the workspace chat", async () => {
    quizServer();
    await startFromWorkspace();
    window.location.hash = "#/";
    await waitFor(() => expect(quizOnScreen()).not.toBeInTheDocument());
    expect(screen.queryByRole("main", { name: "Quiz" })).not.toBeInTheDocument();
    expect(onWorkspace()).toBeVisible();
  });

  it("Forward shows the quiz again, loaded with GET /quiz/<id>", async () => {
    const calls = quizServer();
    await startFromWorkspace();
    expect(calls).not.toContain("GET /quiz/qz1");
    window.location.hash = "#/";
    await waitFor(() => expect(quizOnScreen()).not.toBeInTheDocument());
    window.location.hash = "#/quiz/qz1";
    expect(await screen.findByRole("heading", { name: "Q one?" })).toBeInTheDocument();
    expect(calls.filter((route) => route === "GET /quiz/qz1")).toHaveLength(1);
  });

  it.each(["#/quiz/%E0", "#/quiz/%", "#/quiz/%E0%A4%A"])(
    "a hash that cannot be decoded (%s) at load opens the workspace and throws nothing", async (hash) => {
      quizServer();
      startAt(hash);
      expect(() => render(<App />)).not.toThrow();
      await waitForApp();
      expect(onWorkspace()).toBeInTheDocument();
    });

  it("a quiz link with an encoded letter (%71 is q) still loads the quiz (guard)", async () => {
    const calls = quizServer();
    startAt("#/quiz/%71z1");  // %71 is "q"
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Q one?" })).toBeInTheDocument();
    expect(calls).toContain("GET /quiz/qz1");
  });
});
