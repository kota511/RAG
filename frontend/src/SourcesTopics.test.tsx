import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Summary = {
  document_id: string; filename: string | null; content_type: string | null; size_bytes: number;
  character_count: number; chunk_count: number; topics: string[]; has_file: boolean;
};
const summary = (id: string, filename: string, over: Partial<Summary> = {}): Summary => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false, ...over,
});
const topics = (n: number) => Array.from({ length: n }, (_, i) => `Topic ${String.fromCharCode(65 + i)}`);
const OLD = summary("old", "Biology notes.txt");

/**
 * A fake server with a stateful library. Before an upload, GET /documents returns `existing`.
 * A successful upload adds `added` to the list. The upload reply has no topics (like the real one).
 */
function fakeServer(existing: Summary[], upload: { route: string; added?: Summary; status?: number }) {
  let documents = existing;
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    let reply: { status?: number; body?: unknown } = { status: 404, body: { detail: "Not found" } };
    if (route === "GET /account") reply = { body: ACCOUNT };
    else if (route === "GET /documents") reply = { body: documents };
    else if (route === "GET /chat" || route === "GET /progress") reply = { body: [] };
    else if (route.startsWith("GET /due")) reply = { body: EMPTY_DUE };
    else if (route === upload.route) {
      if (upload.status && upload.status >= 400) reply = { status: upload.status, body: { detail: "Could not read that source." } };
      else {
        const added = upload.added!;
        documents = [...documents, added];
        reply = { body: { document_id: added.document_id, filename: added.filename, chunk_count: added.chunk_count } };
      }
    }
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
}

async function panel() {
  render(<App />);
  return screen.findByRole("complementary", { name: "Knowledge base" });
}

async function uploadFile(sources: HTMLElement, name: string, type: string) {
  const input = sources.querySelector('input[type="file"]') as HTMLInputElement;
  await userEvent.upload(input, new File(["hello"], name, { type }));
}

async function addLink(sources: HTMLElement, menuItem: "Website link" | "YouTube link", url: string) {
  await userEvent.click(within(sources).getByRole("button", { name: "Add source" }));
  await userEvent.click(await screen.findByRole("button", { name: menuItem }));
  await userEvent.type(await within(sources).findByPlaceholderText("https://"), url);
  await userEvent.click(within(sources).getByRole("button", { name: "Add" }));
}

const row = (sources: HTMLElement, name: string) => within(sources).getByText(name).closest("li") as HTMLElement;

describe("23.4 the status line after an upload", () => {
  it.each([
    ["Book.pdf", 3, 'Found 3 topics in "Book.pdf".'],
    ["Chemistry.pdf", 7, 'Found 7 topics in "Chemistry.pdf".'],
    ["Huge.pdf", 12, 'Found 12 topics in "Huge.pdf".'],
  ])("a file %s with %i topics says how many were found", async (name, n, text) => {
    fakeServer([OLD], { route: "POST /documents", added: summary("new", name, { content_type: "application/pdf", chunk_count: 9, has_file: true, topics: topics(n) }) });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await uploadFile(sources, name, "application/pdf");
    await waitFor(() => expect(within(sources).getByRole("status").textContent).toBe(text));
  });

  it("says '1 topic' (not '1 topics') for one topic", async () => {
    fakeServer([OLD], { route: "POST /documents", added: summary("new", "Short.txt", { topics: topics(1) }) });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await uploadFile(sources, "Short.txt", "text/plain");
    await waitFor(() => expect(within(sources).getByRole("status").textContent).toBe('Found 1 topic in "Short.txt".'));
  });

  it("counts only the topics of the new source, not those of older sources", async () => {
    const older = summary("old2", "Physics.pdf", { content_type: "application/pdf", topics: topics(5) });
    fakeServer([OLD, older], { route: "POST /documents", added: summary("new", "Book.pdf", { content_type: "application/pdf", topics: topics(3) }) });
    const sources = await panel();
    await within(sources).findByText("Physics.pdf");
    await uploadFile(sources, "Book.pdf", "application/pdf");
    await waitFor(() => expect(within(sources).getByRole("status").textContent).toBe('Found 3 topics in "Book.pdf".'));
  });

  it("works for a website link, named as the list shows it", async () => {
    fakeServer([OLD], { route: "POST /documents/url", added: summary("web1", "Photosynthesis - Example", { content_type: "text/html", topics: topics(2) }) });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await addLink(sources, "Website link", "https://example.com/photosynthesis");
    await waitFor(() => expect(within(sources).getByRole("status").textContent).toBe('Found 2 topics in "Photosynthesis - Example".'));
  });

  it("works for a YouTube link", async () => {
    const url = "https://www.youtube.com/watch?v=abc123";
    fakeServer([OLD], { route: "POST /documents/youtube", added: summary("yt1", url, { content_type: "text/plain", topics: topics(1) }) });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await addLink(sources, "YouTube link", url);
    await waitFor(() => expect(within(sources).getByRole("status").textContent).toBe(`Found 1 topic in "${url}".`));
  });

  it.each([
    ["file", "POST /documents"],
    ["link", "POST /documents/url"],
  ])("says nothing new when the new %s has no topics", async (kind, route) => {
    fakeServer([OLD], { route, added: summary("new", "Plain.txt", { topics: [] }) });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    if (kind === "file") await uploadFile(sources, "Plain.txt", "text/plain");
    else await addLink(sources, "Website link", "https://example.com/plain");
    await within(sources).findByText("Plain.txt");  // the list has reloaded
    await waitFor(() => expect(within(sources).queryByRole("status")).not.toBeInTheDocument());
    expect(within(sources).queryByText(/Found/)).not.toBeInTheDocument();
  });

  it("shows the error and no 'Found' text when the upload fails", async () => {
    fakeServer([OLD], { route: "POST /documents", status: 400 });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await uploadFile(sources, "Bad.pdf", "application/pdf");
    expect(await within(sources).findByText("Could not read that source.")).toBeInTheDocument();
    expect(within(sources).queryByText(/Found/)).not.toBeInTheDocument();
  });
});

describe("23.5 the topic count on a source row", () => {
  it("shows parts and topics for a PDF", async () => {
    fakeServer([summary("p", "Big.pdf", { content_type: "application/pdf", chunk_count: 434, has_file: true, topics: topics(19) })], { route: "POST /documents" });
    const sources = await panel();
    await within(sources).findByText("Big.pdf");
    expect(within(row(sources, "Big.pdf")).getByText("PDF · 434 parts · 19 topics")).toBeInTheDocument();
  });

  it("says '1 topic' for one topic", async () => {
    fakeServer([summary("t", "One.txt", { chunk_count: 2, topics: topics(1) })], { route: "POST /documents" });
    const sources = await panel();
    await within(sources).findByText("One.txt");
    expect(within(row(sources, "One.txt")).getByText("Text · 2 parts · 1 topic")).toBeInTheDocument();
  });

  it("shows topics for a web source, and each row has its own count", async () => {
    fakeServer([
      summary("w", "https://example.com/a", { content_type: "text/html", chunk_count: 5, topics: topics(4) }),
      summary("t", "Two.txt", { chunk_count: 1, topics: topics(2) }),
    ], { route: "POST /documents" });
    const sources = await panel();
    await within(sources).findByText("Two.txt");
    expect(within(row(sources, "https://example.com/a")).getByText("Web · 5 parts · 4 topics")).toBeInTheDocument();
    expect(within(row(sources, "Two.txt")).getByText("Text · 1 part · 2 topics")).toBeInTheDocument();
  });

  it.each([
    ["Empty.pdf", "application/pdf", 12, "PDF · 12 parts"],
    ["Empty.txt", "text/plain", 1, "Text · 1 part"],
  ])("shows no word 'topic' when %s has no topics (must not change)", async (name, type, parts, meta) => {
    fakeServer([summary("e", name, { content_type: type, chunk_count: parts, topics: [] })], { route: "POST /documents" });
    const sources = await panel();
    await within(sources).findByText(name);
    expect(within(row(sources, name)).getByText(meta)).toBeInTheDocument();
    expect(row(sources, name).textContent).not.toMatch(/topic/i);
  });
});
