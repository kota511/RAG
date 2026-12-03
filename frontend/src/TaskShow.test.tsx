import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const OLD_PDF = {
  document_id: "old1", filename: "Old lecture.pdf", content_type: "application/pdf", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
};
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Reply = { status?: number; body?: unknown };

function fakeServer(routes: Record<string, Reply | (() => Promise<Reply>)>) {
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const found = routes[`${options.method ?? "GET"} ${path}`];
    const reply = typeof found === "function" ? await found() : found ?? { status: 404, body: { detail: "Not found" } };
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
}

describe("task.show during a running task", () => {
  it("does not hide the error of an upload that fails after the old-PDF note was shown", async () => {
    let fail!: () => void;
    const held = new Promise<Reply>((done) => { fail = () => done({ status: 500, body: { detail: "Upload broke" } }); });
    fakeServer({
      "GET /account": { body: ACCOUNT }, "GET /documents": { body: [OLD_PDF] }, "GET /chat": { body: [] },
      "GET /progress": { body: [] }, "GET /due?limit=1": { body: EMPTY_DUE }, "GET /due?limit=50": { body: EMPTY_DUE },
      "POST /documents": () => held,
    });
    render(<App />);
    const row = await screen.findByTitle("Upload again to open");

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, new File(["hello"], "notes.txt", { type: "text/plain" }));
    expect(await screen.findByText("Reading notes.txt…")).toBeInTheDocument();

    await userEvent.click(row);
    expect(await screen.findByText(/was added before PDFs could be opened/)).toBeInTheDocument();

    fail();
    await waitFor(() => expect(screen.getByText("Upload broke")).toBeInTheDocument());
  });
});
