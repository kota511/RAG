import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 25.15 the active module: the picker, its storage, and what it limits.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 4, max_sources: 25,
};
type Mod = { module_id: string; name: string; exam_date: string | null };
type Doc = { document_id: string; filename: string; module_id: string | null };
const doc = (document_id: string, filename: string, module_id: string | null): Doc => ({ document_id, filename, module_id });
const fullDoc = (item: Doc) => ({
  ...item, content_type: "text/plain", size_bytes: 10, character_count: 10, chunk_count: 2, topics: [], has_file: false,
});

const BIO: Mod = { module_id: "m-bio", name: "Bio303", exam_date: null };
const CHEM: Mod = { module_id: "m-chem", name: "Chem101", exam_date: "2027-01-15" };
const HIST: Mod = { module_id: "m-hist", name: "Hist202", exam_date: null };
const CELLS = doc("d1", "Cells.txt", "m-bio");
const ENZYMES = doc("d2", "Enzymes.txt", "m-bio");
const ACIDS = doc("d3", "Acids.txt", "m-chem");
const LOOSE = doc("d4", "Loose.txt", null);
const DOCS = [CELLS, ENZYMES, ACIDS, LOOSE];
const KEY = "shu.module";

type Call = { method: string; path: string; params: URLSearchParams; body: any };
const dueItem = (question: string) => ({
  question, chunk_id: "d1:0", document_id: "d1", score: 0, answer: "OLD", feedback: "", missing_points: [],
  attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [],
});

/** A fake server. The documents list is not filtered by the server (the page filters it). */
function fakeServer(initialModules: Mod[], initialDocs: Doc[]) {
  let modules = initialModules.map((item) => ({ ...item }));
  let docs = initialDocs.map((item) => ({ ...item }));
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [rawPath, query = ""] = url.split("?");
    const path = decodeURIComponent(rawPath);
    const method = options.method ?? "GET";
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ method, path, params: new URLSearchParams(query), body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    const withCount = (item: Mod) => ({ ...item, document_count: docs.filter((d) => d.module_id === item.module_id).length });
    if (method === "GET" && path === "/account") return json(ACCOUNT);
    if (method === "GET" && path === "/documents") return json(docs.map(fullDoc));
    if (method === "GET" && path === "/modules") return json([...modules].sort((a, b) => a.name.localeCompare(b.name)).map(withCount));
    if (method === "GET" && (path === "/chat" || path === "/progress" || path === "/history")) return json([]);
    if (method === "GET" && path === "/due") return json({ items: [dueItem("Why does salt dissolve?")], due_count: 1, next_due_at: null });
    if (method === "GET" && path === "/calibration") return json({ levels: [], sure_but_wrong: [] });
    if (method === "POST" && path === "/answers") return json({ answer: "Fine.", sources: [], citations: [] });
    if (method === "POST" && path === "/quiz") {
      return json({ quiz_id: "quiz-1", questions: [{ question: "Q?", chunk_id: "d1:0", document_id: "d1" }] });
    }
    const patch = /^\/modules\/([^/]+)$/.exec(path);
    if (method === "DELETE" && patch) {
      modules = modules.filter((item) => item.module_id !== patch[1]);
      docs = docs.map((item) => (item.module_id === patch[1] ? { ...item, module_id: null } : item));
      return new Response(null, { status: 204 });
    }
    return json({ detail: "Not found" }, 404);
  }));
  const sent = (method: string, path: string) => calls.filter((call) => call.method === method && call.path === path);
  return { calls, sent };
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  localStorage.clear();
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

const sourcesPanel = () => screen.findByRole("complementary", { name: "Knowledge base" });
const picker = () => screen.findByRole("combobox", { name: "Active module" });
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
/** Picks an entry in a select, or in a menu that a button opens. */
async function choose(control: HTMLElement, label: string) {
  if (control.tagName === "SELECT") return userEvent.selectOptions(control, label);
  await userEvent.click(control);
  const entry = screen.queryByRole("option", { name: label }) ?? screen.getByRole("menuitem", { name: label });
  return userEvent.click(entry);
}
async function activate(label: string) {
  await choose(await picker(), label);
}
const ALL_FILES = ["Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt"];
const shownFiles = (sources: HTMLElement) => ALL_FILES.filter((name) => within(sources).queryByText(name)).sort();
const filesIn = async (...expected: string[]) => {
  const sources = await sourcesPanel();
  await waitFor(() => expect(shownFiles(sources)).toEqual([...expected].sort()));
};
const pickerShows = async (label: string) => {
  const control = await picker();
  await waitFor(() => {
    if (control.tagName === "SELECT") expect(control).toHaveDisplayValue(label);
    else expect(control).toHaveTextContent(label);
  });
};
const reqs = (calls: Call[], path: string) => calls.filter((call) => call.method === "GET" && call.path === path);

describe("25.15 the module picker", () => {
  it("offers All modules and each module, with All modules chosen at first", async () => {
    fakeServer([HIST, BIO, CHEM], DOCS);
    render(<App />);
    const control = await picker();
    if (control.tagName === "SELECT") {
      await waitFor(() => expect(within(control).getAllByRole("option").map((option) => option.textContent))
        .toEqual(["All modules", "Bio303", "Chem101", "Hist202"]));
    }
    await pickerShows("All modules");
  });

  it("stores the module id under shu.module when a module is chosen", async () => {
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await activate("Chem101");
    await waitFor(() => expect(localStorage.getItem(KEY)).toBe("m-chem"));
    await activate("Bio303");
    await waitFor(() => expect(localStorage.getItem(KEY)).toBe("m-bio"));
  });

  it("All modules clears the stored choice", async () => {
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await activate("Bio303");
    await waitFor(() => expect(localStorage.getItem(KEY)).toBe("m-bio"));
    await activate("All modules");
    await waitFor(() => expect(localStorage.getItem(KEY) ?? "").toBe(""));
  });

  it("a reload keeps the active module: the picker and the list show it", async () => {
    fakeServer([BIO, CHEM], DOCS);
    const first = render(<App />);
    await activate("Chem101");
    await filesIn("Acids.txt");
    first.unmount();
    render(<App />);
    await pickerShows("Chem101");
    await filesIn("Acids.txt");
  });

  it("a stored module that does not exist shows All modules, all sources, and clears the key", async () => {
    localStorage.setItem(KEY, "m-gone");
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await pickerShows("All modules");
    await filesIn("Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt");
    await waitFor(() => expect(localStorage.getItem(KEY) ?? "").toBe(""));
  });

  it("a stored module that exists is the active one on load", async () => {
    localStorage.setItem(KEY, "m-bio");
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await pickerShows("Bio303");
    await filesIn("Cells.txt", "Enzymes.txt");
  });
});

describe("25.15 the sources list", () => {
  it("shows only the sources of the active module, and all again with All modules", async () => {
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await filesIn("Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt");
    await activate("Bio303");
    await filesIn("Cells.txt", "Enzymes.txt");
    await activate("Chem101");
    await filesIn("Acids.txt");
    await activate("All modules");
    await filesIn("Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt");
  });

  it("a module with no sources shows no source", async () => {
    fakeServer([BIO, HIST], DOCS);
    render(<App />);
    await filesIn("Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt");
    await activate("Hist202");
    await filesIn();
  });

  it("deleting the active module falls back to All modules, clears the key and shows every source", async () => {
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await activate("Bio303");
    await filesIn("Cells.txt", "Enzymes.txt");
    await userEvent.click(screen.getByRole("button", { name: "Modules" }));
    const dialog = await screen.findByRole("dialog", { name: "Modules" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete Bio303" }));
    await waitFor(() => expect(server.sent("DELETE", "/modules/m-bio")).toHaveLength(1));
    await pickerShows("All modules");
    await waitFor(() => expect(localStorage.getItem(KEY) ?? "").toBe(""));
    await filesIn("Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt");
  });
});

describe("25.15 chat, Review, Progress, quiz setup", () => {
  async function ask(text: string) {
    await userEvent.type(await screen.findByPlaceholderText("Ask about your sources"), text);
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
  }

  it.each([["Bio303", "m-bio"], ["Chem101", "m-chem"]])("a chat question carries module_id of %s", async (label, id) => {
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await activate(label);
    await ask("What is a cell?");
    await waitFor(() => expect(server.sent("POST", "/answers")).toHaveLength(1));
    expect(server.sent("POST", "/answers")[0].body).toMatchObject({ question: "What is a cell?", module_id: id });
  });

  it("with All modules a chat question has no module_id", async () => {
    const server = fakeServer([BIO], DOCS);
    render(<App />);
    await picker();
    await ask("What is a cell?");
    await waitFor(() => expect(server.sent("POST", "/answers")).toHaveLength(1));
    expect(server.sent("POST", "/answers")[0].body.module_id ?? null).toBeNull();
  });

  it("Review asks GET /due and GET /history with module_id and names the module at the top", async () => {
    localStorage.setItem(KEY, "m-chem");
    window.history.replaceState(null, "", "/#/review");
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    await waitFor(() => expect(reqs(server.calls, "/due").some((call) => call.params.get("module_id") === "m-chem")).toBe(true));
    expect(review.textContent).toContain("Chem101");
    expect(review.textContent).not.toContain("Bio303");
    await userEvent.click(within(review).getByRole("tab", { name: "All answered" }));
    await waitFor(() => expect(reqs(server.calls, "/history").some((call) => call.params.get("module_id") === "m-chem")).toBe(true));
    expect(reqs(server.calls, "/history").every((call) => call.params.get("module_id") === "m-chem")).toBe(true);
  });

  it("Review names another module when that one is active", async () => {
    localStorage.setItem(KEY, "m-bio");
    window.history.replaceState(null, "", "/#/review");
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    await waitFor(() => expect(reqs(server.calls, "/due").some((call) => call.params.get("module_id") === "m-bio")).toBe(true));
    expect(review.textContent).toContain("Bio303");
  });

  it("changing the module while Review is open asks again with the new module_id", async () => {
    window.history.replaceState(null, "", "/#/review");
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await screen.findByRole("region", { name: "Review" });
    await activate("Bio303");
    await waitFor(() => expect(reqs(server.calls, "/due").some((call) => call.params.get("module_id") === "m-bio")).toBe(true));
  });

  it("Progress asks GET /progress with module_id and names the module; a confidence request, if any, carries it too", async () => {
    localStorage.setItem(KEY, "m-bio");
    window.history.replaceState(null, "", "/#/progress");
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    const progress = await screen.findByRole("region", { name: "Progress" });
    await waitFor(() => expect(reqs(server.calls, "/progress").some((call) => call.params.get("module_id") === "m-bio")).toBe(true));
    await settle();
    expect(progress.textContent).toContain("Bio303");
    expect(progress.textContent).not.toContain("Chem101");
    for (const call of reqs(server.calls, "/calibration")) expect(call.params.get("module_id")).toBe("m-bio");
  });

  it("with All modules no request carries module_id, and Review and Progress name no module", async () => {
    window.history.replaceState(null, "", "/#/review");
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    await userEvent.click(within(review).getByRole("tab", { name: "All answered" }));
    await userEvent.click(within(screen.getByRole("navigation", { name: "Main" })).getByRole("button", { name: "Progress" }));
    const progress = await screen.findByRole("region", { name: "Progress" });
    await settle();
    expect(server.calls.filter((call) => call.params.has("module_id"))).toEqual([]);
    for (const text of [review.textContent, progress.textContent]) {
      expect(text).not.toContain("Bio303");
      expect(text).not.toContain("Chem101");
    }
  });

  it("the quiz setup lists only the sources of the active module and has them checked", async () => {
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await activate("Bio303");
    await filesIn("Cells.txt", "Enzymes.txt");
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const setup = await screen.findByRole("dialog", { name: "New practice quiz" });
    const boxes = within(setup).getAllByRole("checkbox").map((box) => [box.parentElement?.textContent?.trim(), (box as HTMLInputElement).checked]);
    expect(boxes.sort()).toEqual([["Cells.txt", true], ["Enzymes.txt", true]]);
  });

  it("another module gives its own sources in the quiz setup, and the quiz request has exactly them", async () => {
    const server = fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await activate("Chem101");
    await filesIn("Acids.txt");
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const setup = await screen.findByRole("dialog", { name: "New practice quiz" });
    expect(within(setup).getAllByRole("checkbox")).toHaveLength(1);
    expect(within(setup).getByRole("checkbox", { name: "Acids.txt" })).toBeChecked();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(server.sent("POST", "/quiz")).toHaveLength(1));
    expect(server.sent("POST", "/quiz")[0].body.document_ids).toEqual(["d3"]);
  });

  it("with All modules the quiz setup lists every source", async () => {
    fakeServer([BIO, CHEM], DOCS);
    render(<App />);
    await filesIn("Cells.txt", "Enzymes.txt", "Acids.txt", "Loose.txt");
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    const setup = await screen.findByRole("dialog", { name: "New practice quiz" });
    expect(within(setup).getAllByRole("checkbox")).toHaveLength(4);
  });
});
