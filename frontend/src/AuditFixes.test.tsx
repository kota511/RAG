import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { App } from "./App";
import { GradingCard } from "./components/GradingCard";
import { ProfileSheet } from "./components/ProfileSheet";
import { LibraryContext, type Library } from "./library";

// Page fixes of the full audit (SPEC 28.2 page side, 28.15 to 28.24, 28.26, 28.27).
// 28.17 (no sideways scroll at 375 px) is tested through the wrapping classes only: jsdom has no layout,
// so a real-browser check at 375 px is still needed.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const doc = (id: string, filename: string, topics: string[] = []) => ({
  document_id: id, filename, module_id: null, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics, has_file: false,
});
const CELLS = doc("d1", "Cells.txt");
type Mod = { module_id: string; name: string; exam_date: string | null };
const BIO: Mod = { module_id: "m-bio", name: "Bio303", exam_date: null };

const url = (tag: string) => `https://example.com/${tag.repeat(90)}`;  // 110 characters, no space to break at
const LONG_NAME = `${"n".repeat(116)}.txt`;  // 120 characters

type Req = { method: string; path: string; query: string; body: any };
type Extra = (req: Req) => Response | Promise<Response> | undefined;
interface Opts {
  documents?: unknown[]; modules?: Mod[]; chat?: unknown[]; due?: unknown; clients?: unknown[]; extra?: Extra;
}
const json = (data: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(data), { status });

/** A fake server. `extra` answers first; what it leaves open gets a plain default. */
function fakeServer(opts: Opts = {}) {
  const calls: Req[] = [];
  vi.stubGlobal("fetch", vi.fn(async (rawUrl: string, options: RequestInit = {}) => {
    const [rawPath, query = ""] = rawUrl.split("?");
    const req: Req = {
      method: options.method ?? "GET", path: decodeURIComponent(rawPath), query,
      body: typeof options.body === "string" ? JSON.parse(options.body) : options.body,
    };
    calls.push(req);
    const special = opts.extra?.(req);
    if (special) return special;
    if (req.method === "GET") {
      if (req.path === "/account") return json(ACCOUNT);
      if (req.path === "/documents") return json(opts.documents ?? []);
      if (req.path === "/modules") return json((opts.modules ?? []).map((item) => ({ ...item, document_count: 0 })));
      if (req.path === "/chat") return json(opts.chat ?? []);
      if (req.path === "/progress" || req.path === "/history") return json([]);
      if (req.path === "/due") return json(opts.due ?? { items: [], due_count: 0, next_due_at: null });
      if (req.path === "/account/mcp-clients") return json(opts.clients ?? []);
    }
    return json({ detail: "Not found" }, 404);
  }));
  const sent = (method: string, path: string) => calls.filter((call) => call.method === method && call.path === path);
  return { calls, sent };
}

function gate() {
  let open!: () => void;
  const promise = new Promise<void>((resolve) => { open = resolve; });
  return { promise, open };
}

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 60)); });
const sourcesPanel = () => screen.findByRole("complementary", { name: "Knowledge base" });

let confirmSpy: MockInstance;
let alertSpy: MockInstance;
beforeEach(() => {
  window.history.replaceState(null, "", "/");
  window.location.hash = "";
  localStorage.clear();
  confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
  alertSpy = vi.spyOn(window, "alert").mockImplementation(() => {});
});
afterEach(() => { vi.useRealTimers(); });

// ---------------------------------------------------------------- 28.2 (page side)

describe("28.2 sign-in screen after a recent account deletion", () => {
  const WAIT = "This Google account was deleted recently. You can make a new account 30 days after the deletion.";
  const signedOut = () => fakeServer({ extra: (req) => (req.path === "/account" ? json({ detail: "Not signed in" }, 401) : undefined) });

  it("shows the exact wait message when the address has ?signin=wait", async () => {
    window.history.replaceState(null, "", "/?signin=wait");
    signedOut();
    render(<App />);
    expect(await screen.findByText(WAIT)).toBeInTheDocument();
    expect(screen.queryByText(/Sign-in did not work/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /sign in with google/i })).toBeInTheDocument();
  });

  it("shows no wait message without the parameter", async () => {
    signedOut();
    render(<App />);
    await screen.findByRole("link", { name: /sign in with google/i });
    expect(screen.queryByText(WAIT)).not.toBeInTheDocument();
  });

  it("?signin=failed keeps its own message and not the wait message", async () => {
    window.history.replaceState(null, "", "/?signin=failed");
    signedOut();
    render(<App />);
    expect(await screen.findByText(/Sign-in did not work/)).toBeInTheDocument();
    expect(screen.queryByText(WAIT)).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------- 28.15

describe("28.15 the account fails to load", () => {
  const LOAD_ERROR = "Shu could not load. Check your connection.";

  it.each([[500], [503]])("a %s answer shows the message and a Try again button, not a blank page", async (status) => {
    fakeServer({ extra: (req) => (req.path === "/account" ? json({ detail: "Broken" }, status) : undefined) });
    render(<App />);
    expect(await screen.findByText(LOAD_ERROR)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("a network failure shows the same message", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    render(<App />);
    expect(await screen.findByText(LOAD_ERROR)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("Try again asks for the account once more and then shows the page", async () => {
    let fail = true;
    const server = fakeServer({
      documents: [CELLS],
      extra: (req) => (req.path === "/account" && fail ? json({ detail: "Broken" }, 500) : undefined),
    });
    render(<App />);
    await screen.findByText(LOAD_ERROR);
    expect(server.sent("GET", "/account")).toHaveLength(1);

    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await sourcesPanel()).toBeInTheDocument();
    expect(server.sent("GET", "/account").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument();
    expect(await within(await sourcesPanel()).findByText("Cells.txt")).toBeInTheDocument();
  });

  it("when Try again fails again, the message stays", async () => {
    fakeServer({ extra: (req) => (req.path === "/account" ? json({ detail: "Broken" }, 500) : undefined) });
    render(<App />);
    await screen.findByText(LOAD_ERROR);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await settle();
    expect(screen.getByText(LOAD_ERROR)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("a 401 still shows the sign-in screen, not the load error", async () => {
    fakeServer({ extra: (req) => (req.path === "/account" ? json({ detail: "Not signed in" }, 401) : undefined) });
    render(<App />);
    expect(await screen.findByRole("link", { name: /sign in with google/i })).toBeInTheDocument();
    expect(screen.queryByText(LOAD_ERROR)).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------- 28.16

describe("28.16 a question asked before the saved chat has loaded", () => {
  const SAVED = [{
    question: "Old question?", answer: "Old answer.", insufficient_context: false, citations: [], asked_at: "2026-12-01T10:00:00+00:00",
  }];
  const NEW_ANSWER = { answer: "Fresh answer.", insufficient_context: false, citations: [] };

  it.each([["while the new answer is still being written", true], ["after the new answer has arrived", false]])(
    "the question and its answer stay, with the saved chat above them, when the chat arrives %s", async (_label, chatFirst) => {
      const chat = gate();
      const answer = gate();
      const server = fakeServer({
        documents: [CELLS],
        extra: (req) => {
          if (req.method === "GET" && req.path === "/chat") return chat.promise.then(() => json(SAVED));
          if (req.method === "POST" && req.path === "/answers") return answer.promise.then(() => json(NEW_ANSWER));
          return undefined;
        },
      });
      render(<App />);
      const box = await screen.findByRole("textbox", { name: "Your question" });
      await userEvent.type(box, "My question{Enter}");
      await waitFor(() => expect(server.sent("POST", "/answers")).toHaveLength(1));

      if (chatFirst) {
        chat.open();
        await screen.findByText("Old question?");
        answer.open();
      } else {
        answer.open();
        await screen.findByText("Fresh answer.");
        chat.open();
      }
      const old = await screen.findByText("Old question?");
      expect(await screen.findByText("Old answer.")).toBeInTheDocument();
      const mine = screen.getByText("My question");
      expect(await screen.findByText("Fresh answer.")).toBeInTheDocument();
      expect(old.compareDocumentPosition(mine) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(server.sent("POST", "/answers")).toHaveLength(1);
    });
});

// ---------------------------------------------------------------- 28.17

/** True when the element, or a parent, lets a long word wrap (overflow-wrap is inherited). */
function wraps(element: HTMLElement) {
  for (let node: HTMLElement | null = element; node; node = node.parentElement) {
    if (/(^|\s)(wrap-anywhere|break-words|break-all|\[overflow-wrap:[a-z-]+\])(\s|$)/.test(node.className)) return true;
  }
  return false;
}

describe("28.17 long names and links wrap instead of scrolling sideways (class check only; jsdom has no layout)", () => {
  const Q = url("q");
  const A = url("a");
  const P = url("p");
  const chat = [{
    question: Q, answer: A, insufficient_context: false, asked_at: "2026-12-01T10:00:00+00:00",
    citations: [{ document_id: "d1", chunk_id: "c1", chunk_index: 0, text: P, score: 0.9, page: 1 }],
  }];
  const reviewItem = (question: string) => ({
    question, chunk_id: "c1", document_id: "d1", score: 0, answer: "x", feedback: "", attempted_at: "2026-12-01T10:00:00+00:00",
    attempt_count: 1, missing_points: [], quote: null, key_points: [],
  });

  it("a question bubble in the chat wraps", async () => {
    fakeServer({ documents: [doc("d1", LONG_NAME)], chat });
    render(<App />);
    expect(wraps(await screen.findByText(Q))).toBe(true);
  });

  it("answer text wraps", async () => {
    fakeServer({ documents: [doc("d1", LONG_NAME)], chat });
    render(<App />);
    expect(wraps(await screen.findByText(A))).toBe(true);
  });

  it("an opened citation passage wraps", async () => {
    fakeServer({ documents: [doc("d1", LONG_NAME)], chat });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: /^Source 1:/ }));
    expect(wraps(await screen.findByText(P))).toBe(true);
  });

  it("a question in the review list wraps", async () => {
    window.location.hash = "#/review";
    fakeServer({ documents: [doc("d1", LONG_NAME)], due: { items: [reviewItem(Q)], due_count: 1, next_due_at: null } });
    render(<App />);
    expect(wraps(await screen.findByText(Q))).toBe(true);
  });

  it("the question title of a grading card wraps", async () => {
    window.location.hash = "#/review";
    fakeServer({ documents: [doc("d1", LONG_NAME)], due: { items: [reviewItem(Q)], due_count: 1, next_due_at: null } });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    expect(wraps(await screen.findByRole("heading", { name: Q }))).toBe(true);
  });

  it("the source list in the quiz dialog can shrink and cuts a 120-character name", async () => {
    fakeServer({ documents: [doc("d1", LONG_NAME)] });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const dialog = await screen.findByRole("dialog", { name: "New practice quiz" });
    const list = within(dialog).getByRole("group", { name: "Sources" });
    expect(list).toHaveClass("min-w-0");  // a fieldset never shrinks below its content without it
    const name = within(list).getByText(LONG_NAME);
    expect(name).toHaveClass("truncate");
  });
});

// ---------------------------------------------------------------- 28.18, 28.19, 28.20 (module name limit)

async function openModules(server: ReturnType<typeof fakeServer>) {
  render(<App />);
  await sourcesPanel();
  await userEvent.click(screen.getByRole("button", { name: "Modules" }));
  const dialog = await screen.findByRole("dialog", { name: "Modules" });
  expect(server).toBeDefined();
  return dialog;
}

describe("28.18 buttons are disabled while their request runs", () => {
  it("Add module: a double click sends one request, the button is disabled meanwhile, and no error shows", async () => {
    const hold = gate();
    let made = 0;
    const server = fakeServer({
      extra: (req) => {
        if (req.method === "POST" && req.path === "/modules") {
          made++;
          if (made > 1) return json({ detail: "A module with this name exists already." }, 409);
          return hold.promise.then(() => json({ module_id: "m-new", name: req.body.name, exam_date: null, document_count: 0 }, 201));
        }
        return undefined;
      },
    });
    const dialog = await openModules(server);
    await userEvent.type(within(dialog).getByRole("textbox", { name: "New module name" }), "Chem101");
    const add = within(dialog).getByRole("button", { name: "Add" });
    await userEvent.dblClick(add);
    await settle();
    expect(server.sent("POST", "/modules")).toHaveLength(1);
    expect(add).toBeDisabled();

    hold.open();
    await waitFor(() => expect(add).toBeEnabled());
    expect(server.sent("POST", "/modules")).toHaveLength(1);
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("Delete module: a double click sends one DELETE, the button is disabled meanwhile, and no error shows", async () => {
    const hold = gate();
    let modules: Mod[] = [BIO];
    let deletes = 0;
    const server = fakeServer({
      extra: (req) => {
        if (req.method === "GET" && req.path === "/modules") return json(modules.map((item) => ({ ...item, document_count: 0 })));
        if (req.method === "DELETE" && req.path === "/modules/m-bio") {
          deletes++;
          if (deletes > 1) return json({ detail: "Module not found" }, 404);
          return hold.promise.then(() => { modules = []; return json(null, 204); });
        }
        return undefined;
      },
    });
    const dialog = await openModules(server);
    const remove = await within(dialog).findByRole("button", { name: "Delete Bio303" });
    await userEvent.dblClick(remove);
    await settle();
    expect(server.sent("DELETE", "/modules/m-bio")).toHaveLength(1);
    expect(remove).toBeDisabled();

    hold.open();
    await waitFor(() => expect(within(dialog).queryByRole("button", { name: "Delete Bio303" })).not.toBeInTheDocument());
    expect(server.sent("DELETE", "/modules/m-bio")).toHaveLength(1);
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("Disconnect: a double click sends one DELETE, the button is disabled meanwhile, and no error shows", async () => {
    const hold = gate();
    let deletes = 0;
    const server = fakeServer({
      clients: [{ client_id: "client-a", client_name: "Claude", connected_at: "2025-03-14T12:00:00+00:00" }],
      extra: (req) => {
        if (req.method === "DELETE" && req.path === "/account/mcp-clients/client-a") {
          deletes++;
          if (deletes > 1) return json({ detail: "Not found" }, 404);
          return hold.promise.then(() => json(null, 204));
        }
        return undefined;
      },
    });
    render(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
    const button = await screen.findByRole("button", { name: "Disconnect Claude" });
    await userEvent.dblClick(button);
    await settle();
    expect(server.sent("DELETE", "/account/mcp-clients/client-a")).toHaveLength(1);
    expect(button).toBeDisabled();

    hold.open();
    await waitFor(() => expect(screen.queryByText("Claude")).not.toBeInTheDocument());
    expect(server.sent("DELETE", "/account/mcp-clients/client-a")).toHaveLength(1);
    expect(screen.queryByText("Not found")).not.toBeInTheDocument();
  });
});

describe("28.19 the deadline box keeps the typed date and saves a complete date on blur or Enter", () => {
  /** Today is 2026-12-12 (only the clock is faked, so typing and timers stay real). */
  function setToday() {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 12, 12, 0, 0));
  }
  function patchingServer() {
    return fakeServer({
      modules: [BIO],
      extra: (req) => (req.method === "PATCH" && req.path === "/modules/m-bio"
        ? json({ ...BIO, ...req.body, document_count: 0 }) : undefined),
    });
  }
  async function deadlineBox(server: ReturnType<typeof fakeServer>) {
    const dialog = await openModules(server);
    return within(dialog).findByLabelText("Deadline of Bio303") as Promise<HTMLInputElement>;
  }

  it("a partial year such as 0002 is kept in the box and never sent, on change, blur or Enter", async () => {
    setToday();
    const server = patchingServer();
    const box = await deadlineBox(server);
    await userEvent.click(box);
    fireEvent.change(box, { target: { value: "0002-01-15" } });
    await settle();
    expect(box).toHaveValue("0002-01-15");
    await userEvent.keyboard("{Enter}");
    await userEvent.tab();
    await settle();
    expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(0);
  });

  it("a complete date is not saved on change alone, only on blur", async () => {
    setToday();
    const server = patchingServer();
    const box = await deadlineBox(server);
    await userEvent.click(box);
    fireEvent.change(box, { target: { value: "2027-03-04" } });
    await settle();
    expect(box).toHaveValue("2027-03-04");
    expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(0);
    await userEvent.tab();
    await waitFor(() => expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(1));
    expect(server.sent("PATCH", "/modules/m-bio")[0].body).toEqual({ exam_date: "2027-03-04" });
  });

  it("Enter saves a complete date once; leaving the box afterwards sends nothing more", async () => {
    setToday();
    const server = patchingServer();
    const box = await deadlineBox(server);
    await userEvent.click(box);
    fireEvent.change(box, { target: { value: "2027-03-04" } });
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(1));
    await userEvent.tab();
    await settle();
    expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(1);
    expect(server.sent("PATCH", "/modules/m-bio")[0].body).toEqual({ exam_date: "2027-03-04" });
  });

  it.each([
    ["2026-01-01", true], ["2026-12-31", true], ["9999-12-31", true],
    ["2025-12-31", false], ["1999-05-05", false], ["0001-01-01", false],
  ])("the date %s is saved: %s", async (date, saved) => {
    setToday();
    const server = patchingServer();
    const box = await deadlineBox(server);
    await userEvent.click(box);
    fireEvent.change(box, { target: { value: date } });
    await userEvent.tab();
    await settle();
    expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(saved ? 1 : 0);
    if (saved) expect(server.sent("PATCH", "/modules/m-bio")[0].body).toEqual({ exam_date: date });
  });
});

describe("28.20 module names stop at 60 characters", () => {
  it("the new-module box and each rename box have maxlength 60", async () => {
    const server = fakeServer({ modules: [BIO] });
    const dialog = await openModules(server);
    expect(within(dialog).getByRole("textbox", { name: "New module name" })).toHaveAttribute("maxlength", "60");
    expect(await within(dialog).findByRole("textbox", { name: "Name of Bio303" })).toHaveAttribute("maxlength", "60");
  });

  it("typing 61 characters into the new-module box keeps 60, and exactly 60 are sent", async () => {
    const server = fakeServer({
      extra: (req) => (req.method === "POST" && req.path === "/modules"
        ? json({ module_id: "m-new", name: req.body.name, exam_date: null, document_count: 0 }, 201) : undefined),
    });
    const dialog = await openModules(server);
    const box = within(dialog).getByRole("textbox", { name: "New module name" });
    await userEvent.type(box, "a".repeat(61));
    expect(box).toHaveValue("a".repeat(60));
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(server.sent("POST", "/modules")).toHaveLength(1));
    expect(server.sent("POST", "/modules")[0].body).toEqual({ name: "a".repeat(60) });
  });

  it("typing 61 characters into a rename box keeps 60, and exactly 60 are sent", async () => {
    const server = fakeServer({
      modules: [BIO],
      extra: (req) => (req.method === "PATCH" && req.path === "/modules/m-bio"
        ? json({ ...BIO, ...req.body, document_count: 0 }) : undefined),
    });
    const dialog = await openModules(server);
    const box = await within(dialog).findByRole("textbox", { name: "Name of Bio303" });
    await userEvent.clear(box);
    await userEvent.type(box, "b".repeat(61));
    expect(box).toHaveValue("b".repeat(60));
    await userEvent.tab();
    await waitFor(() => expect(server.sent("PATCH", "/modules/m-bio")).toHaveLength(1));
    expect(server.sent("PATCH", "/modules/m-bio")[0].body).toEqual({ name: "b".repeat(60) });
  });
});

// ---------------------------------------------------------------- 28.20 (empty answer) and grading card

const ITEM = { question: "What is a cell?", chunk_id: "c1", document_id: "d1", key_points: ["The unit of life"] };
const LIBRARY: Library = {
  documents: [], progress: [], dueCount: null, reload: async () => undefined, loadProgress: async () => {}, openPdf: () => {},
};
function renderCard() {
  return render(<LibraryContext.Provider value={LIBRARY}><GradingCard item={ITEM} documentId="d1" /></LibraryContext.Provider>);
}
const answerBox = () => screen.getByRole("textbox", { name: "Your answer" });

describe("28.20 an answer of only spaces is not sent", () => {
  it.each([["spaces", "     "], ["tabs and new lines", " \t\n \n\t "]])("%s: Check answer sends nothing and says so", async (_label, text) => {
    const server = fakeServer();
    renderCard();
    fireEvent.change(answerBox(), { target: { value: text } });
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await settle();
    expect(server.sent("POST", "/quiz/grade")).toHaveLength(0);
    expect(screen.getByText("Write an answer first.")).toBeInTheDocument();
  });

  it("Ctrl+Enter with only spaces sends nothing and says so", async () => {
    const server = fakeServer();
    renderCard();
    fireEvent.change(answerBox(), { target: { value: "   " } });
    await userEvent.click(answerBox());
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await settle();
    expect(server.sent("POST", "/quiz/grade")).toHaveLength(0);
    expect(screen.getByText("Write an answer first.")).toBeInTheDocument();
  });

  it("a real answer is still sent once, and the message is not shown", async () => {
    const server = fakeServer({ extra: (req) => (req.path === "/quiz/grade" ? json({ score: 2, feedback: "Good.", missing_points: [] }) : undefined) });
    renderCard();
    await userEvent.type(answerBox(), "The unit of life");
    await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
    await waitFor(() => expect(server.sent("POST", "/quiz/grade")).toHaveLength(1));
    expect(server.sent("POST", "/quiz/grade")[0].body.answer).toBe("The unit of life");
    expect(screen.queryByText("Write an answer first.")).not.toBeInTheDocument();
  });
});

describe("grading card guards (code is already right; these keep it right)", () => {
  it("while a grade request is pending, Ctrl+Enter again sends no second request", async () => {
    const hold = gate();
    const server = fakeServer({
      extra: (req) => (req.path === "/quiz/grade" ? hold.promise.then(() => json({ score: 2, feedback: "Good.", missing_points: [] })) : undefined),
    });
    renderCard();
    await userEvent.type(answerBox(), "The unit of life");
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(server.sent("POST", "/quiz/grade")).toHaveLength(1));
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await userEvent.keyboard("{Meta>}{Enter}{/Meta}");
    await settle();
    expect(server.sent("POST", "/quiz/grade")).toHaveLength(1);
    hold.open();
    await screen.findByLabelText("Grade");
    expect(server.sent("POST", "/quiz/grade")).toHaveLength(1);
  });

  it("the answer box takes at most 4000 characters (the server limit)", () => {
    renderCard();
    expect(answerBox()).toHaveAttribute("maxlength", "4000");
  });

  it("the Due tab with nothing due and no next date says to take a quiz first", async () => {
    window.location.hash = "#/review";
    fakeServer({ due: { items: [], due_count: 0, next_due_at: null } });
    render(<App />);
    expect(await screen.findByText("Nothing to review yet. Take a quiz first.")).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------- 28.21

describe("28.21 the welcome chips have 8 px corners", () => {
  it.each(["What are the main ideas?", "Explain the key terms simply.", "What should I remember for an exam?"])(
    "the chip %s uses rounded-lg and not rounded-full", async (text) => {
      fakeServer({ documents: [CELLS] });
      render(<App />);
      const chip = await screen.findByRole("button", { name: text });
      expect(chip).toHaveClass("rounded-lg");
      expect(chip.className).not.toMatch(/rounded-full/);
      expect(chip.className).not.toMatch(/rounded-(2xl|3xl|xl)/);
    });
});

// ---------------------------------------------------------------- 28.22

describe("28.22 the topic picker names its highlighted option", () => {
  async function openPicker(topics: string[]) {
    fakeServer({ documents: [doc("d1", "Biology.pdf", topics)] });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const setup = await screen.findByRole("dialog", { name: "New practice quiz" });
    await userEvent.click(within(setup).getByRole("radio", { name: "One topic" }));
    return setup;
  }

  it("with a short list, the toggle button points at the highlighted option and follows the arrow keys", async () => {
    const setup = await openPicker(["Cells", "Energy", "Genetics"]);
    const toggle = within(setup).getByRole("button", { name: /Cells/ });
    expect(toggle).not.toHaveAttribute("aria-activedescendant");  // closed
    await userEvent.click(toggle);
    const options = within(setup).getAllByRole("option");
    const ids = options.map((option) => option.id);
    expect(ids.every(Boolean)).toBe(true);
    expect(new Set(ids).size).toBe(3);
    expect(toggle).toHaveAttribute("aria-activedescendant", ids[0]);
    await userEvent.keyboard("{ArrowDown}");
    expect(toggle).toHaveAttribute("aria-activedescendant", ids[1]);
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");  // wraps round to the first
    expect(toggle).toHaveAttribute("aria-activedescendant", ids[0]);
    await userEvent.keyboard("{ArrowUp}");
    expect(toggle).toHaveAttribute("aria-activedescendant", ids[2]);
  });

  it("with a long list, the search box points at the highlighted option, also after filtering", async () => {
    const topics = Array.from({ length: 10 }, (_, i) => `Topic ${i + 1}`);
    const setup = await openPicker(topics);
    await userEvent.click(within(setup).getByRole("button", { name: /Topic 1/ }));
    const search = within(setup).getByRole("searchbox", { name: "Search topics" });
    expect(search).toHaveFocus();
    const options = within(setup).getAllByRole("option");
    const ids = options.map((option) => option.id);
    expect(ids.every(Boolean)).toBe(true);
    expect(new Set(ids).size).toBe(10);
    expect(search).toHaveAttribute("aria-activedescendant", ids[0]);
    await userEvent.keyboard("{ArrowDown}");
    expect(search).toHaveAttribute("aria-activedescendant", ids[1]);

    await userEvent.keyboard("10");
    const only = within(setup).getAllByRole("option");
    expect(only).toHaveLength(1);
    expect(search).toHaveAttribute("aria-activedescendant", only[0].id);
  });

  it("after a pick the list closes and no option is named any more", async () => {
    const setup = await openPicker(["Cells", "Energy", "Genetics"]);
    const toggle = within(setup).getByRole("button", { name: /Cells/ });
    await userEvent.click(toggle);
    await userEvent.click(within(setup).getByRole("option", { name: "Energy" }));
    expect(within(setup).queryByRole("option")).not.toBeInTheDocument();
    expect(within(setup).getByRole("button", { name: /Energy/ })).not.toHaveAttribute("aria-activedescendant");
  });
});

// ---------------------------------------------------------------- 28.23

describe("28.23 Review says when more are due than shown", () => {
  const item = (i: number) => ({
    question: `Question number ${i}?`, chunk_id: `c${i}`, document_id: "d1", score: 0, answer: "x", feedback: "",
    attempted_at: "2026-12-01T10:00:00+00:00", attempt_count: 1, missing_points: [], quote: null, key_points: [],
  });
  const items = (count: number) => Array.from({ length: count }, (_, i) => item(i));

  it.each([[120], [51]])("50 shown, %i due: says Showing 50 of that many due.", async (total) => {
    window.location.hash = "#/review";
    fakeServer({ documents: [CELLS], due: { items: items(50), due_count: total, next_due_at: null } });
    render(<App />);
    expect(await screen.findByText(`Showing 50 of ${total} due.`)).toBeInTheDocument();
  });

  it.each([[50, 50], [3, 3]])("%i shown, %i due: says nothing about a limit", async (shown, total) => {
    window.location.hash = "#/review";
    fakeServer({ documents: [CELLS], due: { items: items(shown), due_count: total, next_due_at: null } });
    render(<App />);
    await screen.findByText("Question number 0?");
    expect(screen.queryByText(/^Showing \d+ of \d+ due\.$/)).not.toBeInTheDocument();
  });

  it("the Disconnect button does not shrink below its text", async () => {
    fakeServer({ clients: [{ client_id: "client-a", client_name: "A very long app name ".repeat(6), connected_at: "2025-03-14T12:00:00+00:00" }] });
    render(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
    const button = await screen.findByRole("button", { name: /^Disconnect / });
    expect(button.className).toMatch(/(^|\s)(shrink-0|flex-none)(\s|$)/);
  });
});

// ---------------------------------------------------------------- 28.24

describe("28.24 a saved module that was deleted costs one progress and one due request", () => {
  async function load(modules: Mod[]) {
    localStorage.setItem("shu.module", "m-gone");
    const server = fakeServer({ documents: [CELLS], modules });
    render(<App />);
    await sourcesPanel();
    await waitFor(() => expect(server.sent("GET", "/modules")).toHaveLength(1));
    await settle();
    return server;
  }

  it("when the module is gone, /progress and /due are each asked once, without the old module", async () => {
    const server = await load([]);
    expect(server.sent("GET", "/progress")).toHaveLength(1);
    expect(server.sent("GET", "/due")).toHaveLength(1);
    expect(server.sent("GET", "/progress")[0].query).not.toContain("m-gone");
    expect(server.sent("GET", "/due")[0].query).not.toContain("m-gone");
    expect(localStorage.getItem("shu.module")).toBeNull();
  });

  it("when the module still exists, they are also asked once, with the module", async () => {
    const server = await load([{ module_id: "m-gone", name: "Kept", exam_date: null }]);
    expect(server.sent("GET", "/progress")).toHaveLength(1);
    expect(server.sent("GET", "/due")).toHaveLength(1);
    expect(server.sent("GET", "/progress")[0].query).toContain("module_id=m-gone");
    expect(localStorage.getItem("shu.module")).toBe("m-gone");
  });
});

// ---------------------------------------------------------------- 28.26 and 28.27

/** The innermost dialog whose text holds `text`. */
async function dialogWith(text: string) {
  return waitFor(() => {
    const all = screen.getAllByRole("dialog").filter((node) => node.textContent?.includes(text));
    const inner = all.filter((node) => !all.some((other) => other !== node && node.contains(other)));
    if (inner.length !== 1) throw new Error(`Expected one dialog with "${text}", found ${inner.length}`);
    return inner[0];
  });
}
const noDialogWith = (text: string) => waitFor(() =>
  expect(screen.queryAllByRole("dialog").filter((node) => node.textContent?.includes(text))).toHaveLength(0));

/** What a browser does on Escape: keydown, then (if not stopped) a cancel event, then close. jsdom does none of it. */
async function pressEscape(dialog: HTMLElement) {
  await act(async () => {
    const target = dialog.contains(document.activeElement) && document.activeElement ? document.activeElement : dialog;
    const keydown = new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true, cancelable: true });
    if (target.dispatchEvent(keydown) && dialog instanceof HTMLDialogElement) {
      if (dialog.dispatchEvent(new Event("cancel", { cancelable: true }))) dialog.close();
    }
  });
}

describe("28.26 confirmations are dialogs inside the page", () => {
  interface Case {
    name: string; open: () => Promise<HTMLElement>; sentences: string[]; action: string;
    done: () => number;  // how many times the confirmed action happened
  }
  const QUIZ = {
    quiz_id: "q1", created_at: "2026-12-12T10:00:00+00:00", document_ids: ["d1"],
    questions: [{ question: "What is a cell?", chunk_id: "c1", document_id: "d1", key_points: [], result: null }],
  };
  const SAVED_CHAT = [{ question: "Old question?", answer: "Old answer.", insufficient_context: false, citations: [], asked_at: "2026-12-01T10:00:00+00:00" }];
  let server: ReturnType<typeof fakeServer>;

  const cases: Case[] = [
    {
      name: "Delete source", sentences: ['"Cells.txt"', "Its quiz attempts are deleted too."], action: "Delete",
      open: async () => {
        server = fakeServer({ documents: [CELLS], extra: (req) => (req.method === "DELETE" ? json(null, 204) : undefined) });
        render(<App />);
        return within(await sourcesPanel()).findByRole("button", { name: "Delete Cells.txt" });
      },
      done: () => server.sent("DELETE", "/documents/d1").length,
    },
    {
      name: "Clear chat", sentences: ["Clear the whole chat?", "Your sources and quiz attempts are kept."], action: "Clear chat",
      open: async () => {
        server = fakeServer({ documents: [CELLS], chat: SAVED_CHAT, extra: (req) => (req.method === "DELETE" ? json(null, 204) : undefined) });
        render(<App />);
        return screen.findByRole("button", { name: "Clear chat" });
      },
      done: () => server.sent("DELETE", "/chat").length,
    },
    {
      name: "End quiz", sentences: ["End this quiz?", "The answers you checked are saved."], action: "End quiz",
      open: async () => {
        window.location.hash = "#/quiz/q1";
        server = fakeServer({ documents: [CELLS], extra: (req) => (req.path === "/quiz/q1" ? json(QUIZ) : undefined) });
        render(<App />);
        return screen.findByRole("button", { name: "End quiz" });
      },
      done: () => (window.location.hash === "#/quiz/q1" ? 0 : 1),
    },
  ];

  describe.each(cases)("$name", (scenario) => {
    it("opens a dialog with the old text, a Cancel button and a red action button, and never calls confirm or alert", async () => {
      const opener = await scenario.open();
      await userEvent.click(opener);
      const dialog = await dialogWith(scenario.sentences[1]);
      for (const sentence of scenario.sentences) expect(dialog.textContent).toContain(sentence);
      expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: scenario.action }).className).toMatch(/wrong|danger|red/);
      expect(confirmSpy).not.toHaveBeenCalled();
      expect(alertSpy).not.toHaveBeenCalled();
      expect(scenario.done()).toBe(0);  // nothing happens before the user confirms
    });

    it("moves focus into the dialog", async () => {
      await userEvent.click(await scenario.open());
      const dialog = await dialogWith(scenario.sentences[1]);
      await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));
    });

    it("Cancel closes it, does nothing and puts focus back on the opening button", async () => {
      const opener = await scenario.open();
      await userEvent.click(opener);
      const dialog = await dialogWith(scenario.sentences[1]);
      await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      await noDialogWith(scenario.sentences[1]);
      await settle();
      expect(scenario.done()).toBe(0);
      expect(opener).toHaveFocus();
      expect(confirmSpy).not.toHaveBeenCalled();
    });

    it("Escape closes it, does nothing and puts focus back on the opening button", async () => {
      const opener = await scenario.open();
      await userEvent.click(opener);
      const dialog = await dialogWith(scenario.sentences[1]);
      await pressEscape(dialog);
      await noDialogWith(scenario.sentences[1]);
      await settle();
      expect(scenario.done()).toBe(0);
      expect(opener).toHaveFocus();
    });

    it("the red button does the action once, even after a double click", async () => {
      await userEvent.click(await scenario.open());
      const dialog = await dialogWith(scenario.sentences[1]);
      await userEvent.dblClick(within(dialog).getByRole("button", { name: scenario.action }));
      await waitFor(() => expect(scenario.done()).toBe(1));
      await settle();
      expect(scenario.done()).toBe(1);
      expect(confirmSpy).not.toHaveBeenCalled();
      expect(alertSpy).not.toHaveBeenCalled();
    });
  });
});

describe("28.27 deleting the account asks for the email", () => {
  const OPENER = "Delete account and all data";
  const KEY = "Type your email to confirm";

  async function openDialog(extra?: Extra) {
    const server = fakeServer({ extra });
    const onClose = vi.fn();
    render(<ProfileSheet account={ACCOUNT} open={true} onClose={onClose} />);
    const opener = screen.getByRole("button", { name: OPENER });
    await userEvent.click(opener);
    const dialog = await dialogWith(KEY);
    return {
      server, opener, dialog,
      box: within(dialog).getByRole("textbox", { name: new RegExp(KEY) }) as HTMLInputElement,
      remove: () => within(dialog).getByRole("button", { name: "Delete account" }),
    };
  }

  it("says what is deleted and the 30-day wait, has Cancel and a disabled Delete account button, and uses no pop-up", async () => {
    const { dialog, remove } = await openDialog();
    const text = dialog.textContent ?? "";
    expect(text).toMatch(/sources/);
    expect(text).toMatch(/files/);
    expect(text).toMatch(/quiz answers/);
    expect(text).toMatch(/chat/);
    expect(text).toMatch(/30[ -]days?/);
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(remove()).toBeDisabled();
    expect(remove().className).toMatch(/wrong|danger|red/);
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(alertSpy).not.toHaveBeenCalled();
  });

  it.each([
    ["sam@example.com", true], ["SAM@Example.COM", true], ["  sam@example.com  ", true], [" Sam@example.com\t", true],
    ["", false], ["sam@example.co", false], ["sam@example.com.au", false], ["sam@exampl.com", false], ["other@example.com", false],
    ["sam @example.com", false],
  ])("the typed text %j enables the button: %s", async (typed, enabled) => {
    const { box, remove } = await openDialog();
    if (typed) fireEvent.change(box, { target: { value: typed } });
    if (enabled) expect(remove()).toBeEnabled();
    else expect(remove()).toBeDisabled();
  });

  it("the button turns on only with the last character of the email", async () => {
    const { box, remove } = await openDialog();
    await userEvent.type(box, "sam@example.co");
    expect(remove()).toBeDisabled();
    await userEvent.type(box, "m");
    expect(remove()).toBeEnabled();
  });

  it("a click on the disabled button, and Enter in the box with a wrong email, send nothing", async () => {
    const { server, box, remove } = await openDialog();
    await userEvent.type(box, "wrong@example.com");
    await userEvent.click(remove());
    await userEvent.keyboard("{Enter}");
    await settle();
    expect(server.sent("DELETE", "/account")).toHaveLength(0);
  });

  it("with the right email, a double click sends one DELETE /account", async () => {
    const hold = gate();
    const { server, box, remove } = await openDialog((req) =>
      (req.method === "DELETE" && req.path === "/account" ? hold.promise.then(() => json(null, 204)) : undefined));
    fireEvent.change(box, { target: { value: "Sam@Example.com " } });
    await userEvent.dblClick(remove());
    await settle();
    expect(server.sent("DELETE", "/account")).toHaveLength(1);
    hold.open();
    await settle();
    expect(server.sent("DELETE", "/account")).toHaveLength(1);
  });

  it("an error from the delete shows inside the dialog and not in a pop-up", async () => {
    const { server, dialog, box, remove } = await openDialog((req) =>
      (req.method === "DELETE" && req.path === "/account" ? json({ detail: "The database is busy." }, 500) : undefined));
    fireEvent.change(box, { target: { value: "sam@example.com" } });
    await userEvent.click(remove());
    await waitFor(() => expect(server.sent("DELETE", "/account")).toHaveLength(1));
    await waitFor(() => expect(dialog.textContent).toContain("The database is busy."));
    expect(dialog.isConnected).toBe(true);
    expect(screen.getAllByRole("dialog")).toContain(dialog);
    expect(alertSpy).not.toHaveBeenCalled();
    expect(confirmSpy).not.toHaveBeenCalled();
  });

  it("Cancel closes it, sends nothing and puts focus back on the opening button", async () => {
    const { server, opener, dialog, box } = await openDialog();
    fireEvent.change(box, { target: { value: "sam@example.com" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await noDialogWith(KEY);
    await settle();
    expect(server.sent("DELETE", "/account")).toHaveLength(0);
    expect(opener).toHaveFocus();
  });

  it("Escape closes it, sends nothing and puts focus back on the opening button", async () => {
    const { server, opener, dialog } = await openDialog();
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));  // focus starts inside
    await pressEscape(dialog);
    await noDialogWith(KEY);
    await settle();
    expect(server.sent("DELETE", "/account")).toHaveLength(0);
    expect(opener).toHaveFocus();
  });

  it("opening it again starts with an empty box and a disabled button", async () => {
    const { opener, dialog, box } = await openDialog();
    fireEvent.change(box, { target: { value: "sam@example.com" } });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await noDialogWith(KEY);
    await userEvent.click(opener);
    const again = await dialogWith(KEY);
    expect(within(again).getByRole("textbox", { name: new RegExp(KEY) })).toHaveValue("");
    expect(within(again).getByRole("button", { name: "Delete account" })).toBeDisabled();
  });
});
