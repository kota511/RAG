import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Gaps in the module tests (SPEC 25.13, 25.14, 25.15): what Review, the due count, the quiz setup,
// the sources list and the module reload do when the active module changes.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 4, max_sources: 25,
};
type Mod = { module_id: string; name: string; exam_date: string | null };
type Doc = { document_id: string; filename: string; module_id: string | null };
const fullDoc = (item: Doc) => ({
  ...item, content_type: "text/plain", size_bytes: 10, character_count: 10, chunk_count: 2, topics: [], has_file: false,
});
const BIO: Mod = { module_id: "m-bio", name: "Bio303", exam_date: null };
const CHEM: Mod = { module_id: "m-chem", name: "Chem101", exam_date: null };
const DOCS: Doc[] = [
  { document_id: "d1", filename: "Cells.txt", module_id: "m-bio" },
  { document_id: "d2", filename: "Enzymes.txt", module_id: "m-bio" },
  { document_id: "d3", filename: "Acids.txt", module_id: "m-chem" },
  { document_id: "d4", filename: "Loose.txt", module_id: null },
];
const KEY = "shu.module";

type Call = { method: string; path: string; params: URLSearchParams; body: any };

/**
 * A fake server. `modulesReply` is what GET /modules gives (a function, so a test can change it).
 * The module of a request is its `module_id` parameter, read from the raw query string.
 */
function fakeServer(modules: Mod[], modulesReply: () => unknown = () => modules.map((item) => ({ ...item, document_count: 1 }))) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [rawPath, query = ""] = url.split("?");
    const path = decodeURIComponent(rawPath);
    const method = options.method ?? "GET";
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ method, path, params: new URLSearchParams(query), body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    if (method === "GET" && path === "/account") return json(ACCOUNT);
    if (method === "GET" && path === "/documents") return json(DOCS.map(fullDoc));
    if (method === "GET" && path === "/modules") return json(modulesReply());
    if (method === "POST" && path === "/modules") return json({ ...CHEM, module_id: "m-new", name: body.name, document_count: 0 }, 201);
    if (method === "GET" && (path === "/chat" || path === "/progress" || path === "/history")) return json([]);
    if (method === "GET" && path === "/due") return json({ items: [], due_count: 3, next_due_at: null });
    if (method === "GET" && path === "/calibration") return json({ levels: [], sure_but_wrong: [] });
    return json({ detail: "Not found" }, 404);
  }));
  return calls;
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  window.location.hash = "";
  localStorage.clear();
});

const picker = () => screen.findByRole("combobox", { name: "Active module" });
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
async function switchTo(label: string) {
  await userEvent.selectOptions(await picker(), label);
}
const gets = (calls: Call[], path: string, limit?: string) =>
  calls.filter((call) => call.method === "GET" && call.path === path && (limit === undefined || call.params.get("limit") === limit));
const lastModule = (calls: Call[], path: string, limit?: string) => gets(calls, path, limit).at(-1)?.params.get("module_id");

describe("25.13 Review asks for the active module", () => {
  it.each([["m-bio"], ["m-chem"]])("the due list of Review carries module_id=%s", async (id) => {
    localStorage.setItem(KEY, id);
    window.location.hash = "#/review";
    const calls = fakeServer([BIO, CHEM]);
    render(<App />);
    await waitFor(() => expect(gets(calls, "/due", "50").length).toBeGreaterThan(0));
    expect(gets(calls, "/due", "50").every((call) => call.params.get("module_id") === id)).toBe(true);
  });

  it("the due list of Review has no module_id when no module is active", async () => {
    window.location.hash = "#/review";
    const calls = fakeServer([BIO, CHEM]);
    render(<App />);
    await waitFor(() => expect(gets(calls, "/due", "50").length).toBeGreaterThan(0));
    expect(gets(calls, "/due", "50").some((call) => call.params.has("module_id"))).toBe(false);
  });

  it("a module change loads the due list again for the new module, and then for all modules", async () => {
    localStorage.setItem(KEY, "m-bio");
    window.location.hash = "#/review";
    const calls = fakeServer([BIO, CHEM]);
    render(<App />);
    await waitFor(() => expect(lastModule(calls, "/due", "50")).toBe("m-bio"));
    await switchTo("Chem101");
    await waitFor(() => expect(lastModule(calls, "/due", "50")).toBe("m-chem"));
    await switchTo("All modules");
    await waitFor(() => expect(gets(calls, "/due", "50").at(-1)!.params.has("module_id")).toBe(false));
  });

  it("a module change loads the history again for the new module", async () => {
    localStorage.setItem(KEY, "m-bio");
    window.location.hash = "#/review";
    const calls = fakeServer([BIO, CHEM]);
    render(<App />);
    await userEvent.click(await screen.findByRole("tab", { name: "All answered" }));
    await waitFor(() => expect(lastModule(calls, "/history")).toBe("m-bio"));
    await switchTo("Chem101");
    await waitFor(() => expect(lastModule(calls, "/history")).toBe("m-chem"));
  });
});

describe("25.15 a module change loads the progress and the due count again", () => {
  it.each([
    ["Bio303", "m-bio", "m-chem", "Chem101"],
    ["Chem101", "m-chem", "m-bio", "Bio303"],
  ])("from %s: /progress and the due count ask for the new module (%s -> %s)", async (_from, start, next, nextLabel) => {
    localStorage.setItem(KEY, start);
    const calls = fakeServer([BIO, CHEM]);
    render(<App />);
    await picker();
    await waitFor(() => expect(lastModule(calls, "/progress")).toBe(start));
    await waitFor(() => expect(lastModule(calls, "/due", "1")).toBe(start));
    const before = calls.length;
    await switchTo(nextLabel);
    await waitFor(() => expect(calls.slice(before).filter((call) => call.path === "/progress" && call.params.get("module_id") === next)).toHaveLength(1));
    await waitFor(() => expect(calls.slice(before).filter((call) => call.path === "/due" && call.params.get("limit") === "1" && call.params.get("module_id") === next)).toHaveLength(1));
  });

  it("All modules asks for the progress and the due count without a module", async () => {
    localStorage.setItem(KEY, "m-bio");
    const calls = fakeServer([BIO, CHEM]);
    render(<App />);
    await picker();
    await waitFor(() => expect(lastModule(calls, "/progress")).toBe("m-bio"));
    const before = calls.length;
    await switchTo("All modules");
    await waitFor(() => expect(calls.slice(before).filter((call) => call.path === "/progress" && !call.params.has("module_id"))).toHaveLength(1));
    await waitFor(() => expect(calls.slice(before).filter((call) => call.path === "/due" && call.params.get("limit") === "1" && !call.params.has("module_id"))).toHaveLength(1));
  });
});

describe("25.15 the module id in a request is encoded", () => {
  it.each([["m-a&b#c"], ["m+é=1 x"]])("the id %s reaches the server whole", async (id) => {
    localStorage.setItem(KEY, id);
    const calls = fakeServer([{ module_id: id, name: "Odd", exam_date: null }]);
    render(<App />);
    await picker();
    await waitFor(() => expect(lastModule(calls, "/progress")).toBe(id));
    await waitFor(() => expect(lastModule(calls, "/due", "1")).toBe(id));
    // Nothing of the id leaks into other parameters.
    expect([...gets(calls, "/progress")[0].params.keys()]).toEqual(["module_id"]);
  });
});

describe("25.15 the quiz setup starts again with the sources of a new module", () => {
  const openSetup = async () => {
    await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
    return screen.findByRole("dialog", { name: "New practice quiz" });
  };
  const box = (setup: HTMLElement, name: string) => within(setup).getByRole("checkbox", { name });

  it("sources ticked off in one module do not stay in the choice when the module changes and comes back", async () => {
    localStorage.setItem(KEY, "m-bio");
    fakeServer([BIO, CHEM]);
    render(<App />);
    const setup = await openSetup();
    await waitFor(() => expect(box(setup, "Cells.txt")).toBeChecked());
    expect(box(setup, "Enzymes.txt")).toBeChecked();
    await userEvent.click(box(setup, "Enzymes.txt"));
    expect(box(setup, "Enzymes.txt")).not.toBeChecked();

    await switchTo("Chem101");
    await waitFor(() => expect(box(setup, "Acids.txt")).toBeChecked());
    expect(within(setup).queryByRole("checkbox", { name: "Cells.txt" })).not.toBeInTheDocument();

    await switchTo("Bio303");
    await waitFor(() => expect(box(setup, "Cells.txt")).toBeChecked());
    expect(box(setup, "Enzymes.txt")).toBeChecked();
  });
});

describe("25.15 the sources list names only the active module", () => {
  it.each([
    ["Bio303", "Chem101"],
    ["Chem101", "Bio303"],
  ])("with %s active, there is no heading for %s", async (active, other) => {
    localStorage.setItem(KEY, active === "Bio303" ? "m-bio" : "m-chem");
    fakeServer([BIO, CHEM]);
    render(<App />);
    const sources = await screen.findByRole("complementary", { name: "Knowledge base" });
    await within(sources).findByRole("heading", { name: active });
    expect(within(sources).queryByRole("heading", { name: other })).not.toBeInTheDocument();
  });

  it("with all modules, both headings show", async () => {
    fakeServer([BIO, CHEM]);
    render(<App />);
    const sources = await screen.findByRole("complementary", { name: "Knowledge base" });
    await within(sources).findByRole("heading", { name: "Bio303" });
    expect(within(sources).getByRole("heading", { name: "Chem101" })).toBeInTheDocument();
  });
});

describe("a reply to GET /modules that is not a list", () => {
  it.each([
    ["an object", () => ({ detail: "oops" })],
    ["null", () => null],
    ["text", () => "oops"],
  ])("%s keeps the old module list and does not crash the page", async (_label, bad) => {
    let broken = false;
    fakeServer([BIO, CHEM], () => (broken ? bad() : [BIO, CHEM].map((item) => ({ ...item, document_count: 1 }))));
    render(<App />);
    const control = await picker();
    await waitFor(() => expect(within(control).getAllByRole("option").map((option) => option.textContent)).toEqual(["All modules", "Bio303", "Chem101"]));
    broken = true;
    // Adding a module loads the modules again: that reply is the bad one.
    await userEvent.click(screen.getByRole("button", { name: "Modules" }));
    const dialog = await screen.findByRole("dialog", { name: "Modules" });
    await userEvent.type(within(dialog).getByRole("textbox", { name: "New module name" }), "Physics{Enter}");
    await settle();
    expect(within(dialog).getByRole("textbox", { name: "Name of Bio303" })).toBeInTheDocument();
    expect(within(await picker()).getAllByRole("option").map((option) => option.textContent)).toEqual(["All modules", "Bio303", "Chem101"]);
  });
});
