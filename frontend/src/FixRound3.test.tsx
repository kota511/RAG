import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Fix round 3: J2 (new behaviour) and K1-K3 (existing behaviour that must not break).

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOC = {
  document_id: "doc3", filename: "History.pdf", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: ["Rome", "Greece", "Egypt"], has_file: false,
};

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown, params: URLSearchParams) => Reply | Promise<Reply>);

const NEVER = new Promise<Reply>(() => {});

function fakeServer(routes: Record<string, Handler>) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path, query = ""] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    const found = routes[route];
    const reply = await (typeof found === "function" ? found(body, new URLSearchParams(query)) : found ?? { status: 404, body: { detail: "Not found" } });
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
}

const count = (n: number): Reply => ({ body: { items: [], due_count: n, next_due_at: null } });
const FAIL: Reply = { status: 500, body: { detail: "boom" } };

function routes(due: Handler, over: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: [DOC] }, "GET /chat": { body: [] },
    "GET /progress": { body: [] }, "GET /due": due, "GET /history": { body: [] }, ...over,
  };
}

const nav = () => screen.getByRole("navigation", { name: "Main" });
const ready = () => screen.findByRole("button", { name: "Practice quiz" });
async function goTo(page: string | RegExp, heading: string) {
  await ready();
  await userEvent.click(within(nav()).getByRole("button", { name: page }));
  return screen.findByRole("heading", { name: heading });
}
const headerText = () => screen.getByRole("heading", { name: "Review" }).parentElement!.textContent ?? "";
const UNKNOWN = "Questions due for another try.";
const THREE = "3 questions due now. Correct answers come back later, wrong ones sooner.";
const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

describe("J2 the Review page updates the library due count", () => {
  it("a successful Refresh after a failed first count shows the real count in header and badge", async () => {
    let recovered = false;
    fakeServer(routes(() => (recovered ? count(3) : FAIL)));
    render(<App />);
    await goTo(/^Review/, "Review");
    await waitFor(() => expect(headerText()).toContain(UNKNOWN));
    await settle();
    expect(headerText()).toContain(UNKNOWN);
    expect(within(nav()).queryByLabelText(/due$/)).not.toBeInTheDocument();

    recovered = true;
    await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await waitFor(() => expect(headerText()).toContain(THREE));
    expect(within(nav()).getByLabelText("3 due")).toBeInTheDocument();
    expect(headerText()).not.toContain(UNKNOWN);
  });

  it("opening the Review page after a failed first count also gives the real count", async () => {
    let calls = 0;
    fakeServer(routes(() => (++calls === 1 ? FAIL : count(3))));
    render(<App />);
    await goTo(/^Review/, "Review");
    await waitFor(() => expect(headerText()).toContain(THREE));
    expect(within(nav()).getByLabelText("3 due")).toBeInTheDocument();
  });

  it.each([[2], [5]])("Refresh moves a known count of 1 to %i", async (later) => {
    let current = 1;
    fakeServer(routes(() => count(current)));
    render(<App />);
    await goTo(/^Review/, "Review");
    await waitFor(() => expect(within(nav()).getByLabelText("1 due")).toBeInTheDocument());
    current = later;
    await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await waitFor(() => expect(within(nav()).getByLabelText(`${later} due`)).toBeInTheDocument());
  });
});

describe("K1 the Review nav badge", () => {
  it.each([[3, "3 due"], [1, "1 due"]])("known count %i shows the badge '%s'", async (n, label) => {
    fakeServer(routes(count(n)));
    render(<App />);
    await ready();
    expect(await within(nav()).findByLabelText(label)).toBeInTheDocument();
  });

  it("known count 0 shows no badge", async () => {
    fakeServer(routes(count(0)));
    render(<App />);
    await ready();
    await settle();
    expect(within(nav()).queryByLabelText("0 due")).not.toBeInTheDocument();
    expect(within(nav()).queryByLabelText(/due$/)).not.toBeInTheDocument();
    expect(within(nav()).getByRole("button", { name: "Review" })).toBeInTheDocument();
  });

  it.each([["pending", () => NEVER], ["failed", FAIL]] as [string, Handler][])("unknown count (%s) shows no badge", async (_l, due) => {
    fakeServer(routes(due));
    render(<App />);
    await ready();
    await settle();
    expect(within(nav()).queryByLabelText(/due$/)).not.toBeInTheDocument();
    expect(within(nav()).getByRole("button", { name: "Review" })).toBeInTheDocument();
  });
});

describe("K2 the Progress 'Due for review' tile", () => {
  const tileValue = () => screen.getByText("Due for review").parentElement!.querySelector("p:last-child")!.textContent;

  it.each([[0, "0"], [2, "2"], [7, "7"]])("known count %i shows %s", async (n, shown) => {
    fakeServer(routes(count(n)));
    render(<App />);
    await ready();
    if (n > 0) await within(nav()).findByLabelText(`${n} due`);
    else await settle();
    await goTo("Progress", "Progress");
    await waitFor(() => expect(tileValue()).toBe(shown));
    await settle();
    expect(tileValue()).toBe(shown);
  });

  it.each([["pending", () => NEVER], ["failed", FAIL]] as [string, Handler][])("unknown count (%s) shows a dash", async (_l, due) => {
    fakeServer(routes(due));
    render(<App />);
    await goTo("Progress", "Progress");
    await settle();
    expect(tileValue()).toBe("–");
  });
});

describe("K3 the Length tiles stay keyboard-reachable and show focus", () => {
  async function openSetup() {
    fakeServer(routes(count(0)));
    render(<App />);
    await userEvent.click(await ready());
    return screen.findByRole("dialog", { name: "New practice quiz" });
  }
  const radiosNamed = (setup: HTMLElement, name: string) =>
    within(setup).getAllByRole("radio").filter((r) => (r as HTMLInputElement).name === name) as HTMLInputElement[];

  it("has three Length radios with their names and counts", async () => {
    const setup = await openSetup();
    expect(radiosNamed(setup, "quiz-size")).toHaveLength(3);
    [/^Quick.*5 questions/, /^Standard.*10 questions/, /^Full.*1 per part/].forEach((name) =>
      expect(within(setup).getByRole("radio", { name })).toBeInTheDocument());
  });

  it("hides each Length input visually with sr-only", async () => {
    const setup = await openSetup();
    radiosNamed(setup, "quiz-size").forEach((input) => expect(input).toHaveClass("sr-only"));
  });

  it("gives each Length tile a focus-visible ring with a colour", async () => {
    const setup = await openSetup();
    for (const input of radiosNamed(setup, "quiz-size")) {
      const label = input.closest("label")!;
      expect(label).toHaveClass("has-[:focus-visible]:ring-2");
      expect([...label.classList].some((c) => /^has-\[:focus-visible\]:ring-(?!2$)\S+/.test(c))).toBe(true);
    }
  });

  it("keeps the mode tiles' inputs visible (no sr-only)", async () => {
    const setup = await openSetup();
    const modes = radiosNamed(setup, "quiz-mode");
    expect(modes.length).toBeGreaterThan(0);
    modes.forEach((input) => expect(input).not.toHaveClass("sr-only"));
  });

  it("changes the checked Length with the arrow key", async () => {
    const setup = await openSetup();
    const [quick, standard] = radiosNamed(setup, "quiz-size");
    await userEvent.click(quick);
    expect(quick).toBeChecked();
    await userEvent.keyboard("{ArrowRight}");
    expect(standard).toBeChecked();
    expect(quick).not.toBeChecked();
  });

  it("checks a focused Length tile with Space", async () => {
    const setup = await openSetup();
    const full = within(setup).getByRole("radio", { name: /^Full/ });
    full.focus();
    await userEvent.keyboard(" ");
    expect(full).toBeChecked();
  });
});
