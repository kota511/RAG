import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const DOCUMENTS = [{
  document_id: "doc1", filename: "Biology notes.txt", content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
}];
const DUE_ITEM = {
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0,
  answer: "a", feedback: "f", missing_points: [], attempted_at: "2026-11-28T14:45:00Z",
  attempt_count: 2, quote: null, key_points: [],
};

function fakeServer(history: unknown[] = []) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const path = url.split("?")[0];
    const route = `${options.method ?? "GET"} ${path}`;
    calls.push(route);
    const bodies: Record<string, unknown> = {
      "GET /account": ACCOUNT, "GET /documents": DOCUMENTS, "GET /chat": [], "GET /progress": [],
      "GET /due": { items: [DUE_ITEM], due_count: 1, next_due_at: null },
      "GET /history": history,
    };
    if (!(route in bodies)) return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    return new Response(JSON.stringify(bodies[route]), { status: 200 });
  }));
  return calls;
}

async function openReview() {
  render(<App />);
  await screen.findByRole("button", { name: "Practice quiz" });
  await userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("button", { name: /^Review/ }));
  await screen.findByRole("heading", { name: "Review" });
  await screen.findByText("Why does salt dissolve?");
  return {
    due: screen.getByRole("tab", { name: "Due now" }),
    all: screen.getByRole("tab", { name: "All answered" }),
  };
}

describe("24.47 the Review tabs follow the standard tab pattern", () => {
  it("is a tablist with two tabs, and the selected one is marked (must not change)", async () => {
    fakeServer();
    const { due, all } = await openReview();
    expect(screen.getByRole("tablist", { name: "Review lists" })).toContainElement(due);
    expect(due).toHaveAttribute("aria-selected", "true");
    expect(all).toHaveAttribute("aria-selected", "false");
  });

  it("only the selected tab is in the Tab order", async () => {
    fakeServer();
    const { due, all } = await openReview();
    expect(due).toHaveAttribute("tabindex", "0");
    expect(all).toHaveAttribute("tabindex", "-1");
  });

  it("Arrow Right selects and focuses the next tab, and the Tab order follows", async () => {
    fakeServer();
    const { due, all } = await openReview();
    due.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(all).toHaveAttribute("aria-selected", "true");
    expect(due).toHaveAttribute("aria-selected", "false");
    expect(all).toHaveAttribute("tabindex", "0");
    expect(due).toHaveAttribute("tabindex", "-1");
    expect(all).toHaveFocus();
  });

  it("Arrow Left goes back to the first tab", async () => {
    fakeServer();
    const { due, all } = await openReview();
    await userEvent.click(all);
    expect(all).toHaveAttribute("aria-selected", "true");
    await userEvent.keyboard("{ArrowLeft}");
    expect(due).toHaveAttribute("aria-selected", "true");
    expect(all).toHaveAttribute("aria-selected", "false");
    expect(due).toHaveAttribute("tabindex", "0");
    expect(all).toHaveAttribute("tabindex", "-1");
    expect(due).toHaveFocus();
  });

  it("an arrow key shows the other list, not only the mark", async () => {
    const calls = fakeServer([]);
    const { due } = await openReview();
    due.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(await screen.findByText("Nothing answered yet. Take a quiz first.")).toBeInTheDocument();
    expect(calls).toContain("GET /history");
    expect(screen.queryByText("Why does salt dissolve?")).not.toBeInTheDocument();
    await userEvent.keyboard("{ArrowLeft}");
    expect(await screen.findByText("Why does salt dissolve?")).toBeInTheDocument();
  });

  it("Tab leaves the tab list and does not step to the other tab", async () => {
    fakeServer();
    const { due, all } = await openReview();
    due.focus();
    await userEvent.tab();
    expect(all).not.toHaveFocus();
    expect(due).not.toHaveFocus();
    expect(screen.getByRole("tablist").contains(document.activeElement)).toBe(false);
    await userEvent.tab({ shift: true });
    expect(due).toHaveFocus();
  });

  it("a click still selects a tab and moves the Tab stop with it", async () => {
    fakeServer();
    const { due, all } = await openReview();
    await userEvent.click(all);
    expect(all).toHaveAttribute("aria-selected", "true");
    expect(all).toHaveAttribute("tabindex", "0");
    expect(due).toHaveAttribute("tabindex", "-1");
  });
});
