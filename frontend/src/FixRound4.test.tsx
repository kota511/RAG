import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Fix round 4: three existing behaviours that no test caught when broken.

beforeEach(() => { window.location.hash = ""; });

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOC = {
  document_id: "doc3", filename: "History.pdf", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 4, topics: ["Rome", "Greece", "Egypt"], has_file: false,
};
const ITEM = {
  question: "Who founded Rome?", chunk_id: "c1", document_id: "doc3", score: 0, answer: "Nobody",
  feedback: "", attempted_at: "2026-12-01T10:00:00+00:00", attempt_count: 1, missing_points: [],
  quote: null, key_points: [],
};

type Reply = { status?: number; body?: unknown };
type Handler = Reply | ((body: unknown, params: URLSearchParams) => Reply | Promise<Reply>);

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
const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

describe("N1 the Length radios can be reached with the Tab key", () => {
  it("Tab from the mode group lands on the checked Length radio, then an arrow key changes it", async () => {
    fakeServer(routes(count(0)));
    render(<App />);
    await userEvent.click(await ready());
    const setup = await screen.findByRole("dialog", { name: "New practice quiz" });
    const radios = (name: string) =>
      within(setup).getAllByRole("radio").filter((r) => (r as HTMLInputElement).name === name) as HTMLInputElement[];

    const mode = radios("quiz-mode").find((r) => r.checked)!;
    mode.focus();
    expect(mode).toHaveFocus();

    let reached: Element | null = null;
    for (let step = 0; step < 12 && !reached; step++) {
      await userEvent.tab();
      const active = document.activeElement as HTMLInputElement;
      if (active.name === "quiz-size") reached = active;
    }
    const sizes = radios("quiz-size");
    expect(reached).not.toBeNull();
    expect(reached).toBe(sizes.find((r) => r.checked));

    const start = sizes.findIndex((r) => r.checked);
    await userEvent.keyboard("{ArrowRight}");
    const after = sizes.findIndex((r) => r.checked);
    expect(after).toBe((start + 1) % sizes.length);
    expect(sizes[after]).toHaveFocus();
  });
});

describe("N2 a failed progress request does not break the Review page", () => {
  it("still shows the list and raises no unhandled rejection when GET /progress fails on open and on Refresh", async () => {
    const reasons: unknown[] = [];
    const onRejection = (reason: unknown) => { reasons.push(reason); };
    process.on("unhandledRejection", onRejection);
    try {
      let progressDown = false;
      fakeServer(routes(
        (_b, params) => (params.get("limit") === "1" ? count(1) : { body: { items: [ITEM], due_count: 1, next_due_at: null } }),
        { "GET /progress": () => (progressDown ? FAIL : { body: [] }) },
      ));
      render(<App />);
      await ready();
      await within(nav()).findByLabelText("1 due");
      progressDown = true;

      await userEvent.click(within(nav()).getByRole("button", { name: /^Review/ }));
      expect(await screen.findByText("Who founded Rome?")).toBeInTheDocument();
      await settle();
      expect(reasons).toEqual([]);

      await userEvent.click(screen.getByRole("button", { name: /Refresh/ }));
      await settle();
      expect(screen.getByText("Who founded Rome?")).toBeInTheDocument();
      expect(reasons).toEqual([]);
    } finally {
      process.off("unhandledRejection", onRejection);
    }
  });
});

describe("N4 a failed Review list still refreshes the library due count", () => {
  it("shows '3 due' in the nav after the first count and the list both fail", async () => {
    let firstCount = true;
    fakeServer(routes((_b, params) => {
      if (params.get("limit") === "50") return FAIL;
      if (firstCount) { firstCount = false; return FAIL; }
      return count(3);
    }));
    render(<App />);
    await ready();
    await settle();
    expect(within(nav()).queryByLabelText(/due$/)).not.toBeInTheDocument();

    await userEvent.click(within(nav()).getByRole("button", { name: /^Review/ }));
    await waitFor(() => expect(within(nav()).getByLabelText("3 due")).toBeInTheDocument());
  });
});
