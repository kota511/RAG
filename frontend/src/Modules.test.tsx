import { render, screen, waitFor, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 25.14 the sources panel groups sources under module names; a source moves between modules;
// the "Modules" dialog renames, sets the exam date, and deletes. (25.11 to 25.13 give the server shapes.)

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

type Fail = Record<string, { status: number; detail: string }>;
type Call = { method: string; path: string; params: URLSearchParams; body: any };

/** A fake server that keeps the modules and the module of each source. `fail` maps "METHOD /path" to an error. */
function fakeServer(initialModules: Mod[], initialDocs: Doc[], fail: Fail = {}) {
  let modules = initialModules.map((item) => ({ ...item }));
  let docs = initialDocs.map((item) => ({ ...item }));
  let created = 0;
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [rawPath, query = ""] = url.split("?");
    const path = decodeURIComponent(rawPath);
    const method = options.method ?? "GET";
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ method, path, params: new URLSearchParams(query), body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    const failure = fail[`${method} ${path}`];
    if (failure) return json({ detail: failure.detail }, failure.status);
    const withCount = (item: Mod) => ({ ...item, document_count: docs.filter((d) => d.module_id === item.module_id).length });
    if (method === "GET" && path === "/account") return json(ACCOUNT);
    if (method === "GET" && path === "/documents") return json(docs.map(fullDoc));
    if (method === "GET" && path === "/modules") return json([...modules].sort((a, b) => a.name.localeCompare(b.name)).map(withCount));
    if (method === "GET" && (path === "/chat" || path === "/progress")) return json([]);
    if (method === "GET" && path === "/due") return json({ items: [], due_count: 0, next_due_at: null });
    if (method === "POST" && path === "/modules") {
      if (modules.some((item) => item.name.toLowerCase() === String(body.name).toLowerCase())) return json({ detail: "Exists" }, 409);
      const made = { module_id: `m-new-${++created}`, name: String(body.name), exam_date: null };
      modules = [...modules, made];
      return json(withCount(made));
    }
    const patch = /^\/modules\/([^/]+)$/.exec(path);
    if (method === "PATCH" && patch) {
      if (body.name && modules.some((item) => item.module_id !== patch[1] && item.name.toLowerCase() === body.name.toLowerCase())) {
        return json({ detail: "Exists" }, 409);
      }
      modules = modules.map((item) => (item.module_id === patch[1] ? { ...item, ...body } : item));
      return json(withCount(modules.find((item) => item.module_id === patch[1])!));
    }
    if (method === "DELETE" && patch) {
      modules = modules.filter((item) => item.module_id !== patch[1]);
      docs = docs.map((item) => (item.module_id === patch[1] ? { ...item, module_id: null } : item));
      return new Response(null, { status: 204 });
    }
    const move = /^\/documents\/([^/]+)\/module$/.exec(path);
    if (method === "PUT" && move) {
      docs = docs.map((item) => (item.document_id === move[1] ? { ...item, module_id: body.module_id } : item));
      return json(fullDoc(docs.find((item) => item.document_id === move[1])!));
    }
    return json({ detail: "Not found" }, 404);
  }));
  const sent = (method: string, path: string) => calls.filter((call) => call.method === method && call.path === path);
  return { calls, sent };
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  localStorage.clear();
});

async function panel() {
  render(<App />);
  return screen.findByRole("complementary", { name: "Knowledge base" });
}
const SKIP = "Knowledge base";
/** The sources of each group, in page order: heading text -> file names. */
function groups(sources: HTMLElement) {
  const heads = within(sources).queryAllByRole("heading").filter((node) => node.textContent?.trim() !== SKIP);
  const controls = within(sources).queryAllByLabelText(/^Move .* to module$/);
  const nodes = [...heads, ...controls].sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
  const result: [string, string[]][] = [];
  for (const node of nodes) {
    if (heads.includes(node)) result.push([node.textContent!.trim(), []]);
    else {
      const label = node.getAttribute("aria-label") ?? (node as HTMLInputElement).labels?.[0]?.textContent ?? "";
      result.at(-1)![1].push(/^Move (.*) to module$/.exec(label.trim())![1]);
    }
  }
  return result;
}
const names = (sources: HTMLElement) => groups(sources).map(([name]) => name);
const filesOf = (sources: HTMLElement, group: string) => groups(sources).find(([name]) => name === group)?.[1].slice().sort();
const mover = (sources: HTMLElement, file: string) => within(sources).getByLabelText(`Move ${file} to module`);

/** Picks an entry in a select, or in a menu that a button opens. */
async function choose(control: HTMLElement, label: string) {
  if (control.tagName === "SELECT") return userEvent.selectOptions(control, label);
  await userEvent.click(control);
  const entry = screen.queryByRole("option", { name: label }) ?? screen.getByRole("menuitem", { name: label });
  return userEvent.click(entry);
}

async function openModules() {
  await userEvent.click(screen.getByRole("button", { name: "Modules" }));
  return screen.findByRole("dialog", { name: "Modules" });
}
/** Types in a field, then presses Enter and leaves the field: a page may save on either. */
async function typeAndSave(field: HTMLElement, text: string) {
  await userEvent.clear(field);
  await userEvent.type(field, `${text}{Enter}`);
  await userEvent.tab();
}

describe("25.14 groups in the sources panel", () => {
  it("groups the sources under module names sorted by name, then No module last", async () => {
    fakeServer([HIST, CHEM, BIO], [LOOSE, ACIDS, CELLS, ENZYMES]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    expect(names(sources)).toEqual(["Bio303", "Chem101", "Hist202", "No module"]);
    expect(filesOf(sources, "Bio303")).toEqual(["Cells.txt", "Enzymes.txt"]);
    expect(filesOf(sources, "Chem101")).toEqual(["Acids.txt"]);
    expect(filesOf(sources, "No module")).toEqual(["Loose.txt"]);
  });

  it("a module with no sources still has its heading, with no sources under it", async () => {
    fakeServer([BIO, HIST], [CELLS, LOOSE]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    expect(filesOf(sources, "Hist202")).toEqual([]);
    expect(filesOf(sources, "Bio303")).toEqual(["Cells.txt"]);
  });

  it("shows No module only when it has sources", async () => {
    fakeServer([BIO, CHEM], [CELLS, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    expect(names(sources)).toEqual(["Bio303", "Chem101"]);
  });

  it("with no modules at all there are no group headings, as before", async () => {
    fakeServer([], [LOOSE, doc("d5", "Other.txt", null)]);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    expect(names(sources)).toEqual([]);
    expect(within(sources).queryByRole("heading", { name: "No module" })).not.toBeInTheDocument();
    expect(within(sources).getByText("Other.txt")).toBeInTheDocument();
  });

  it("each source row has a Move control named with its file name", async () => {
    fakeServer([BIO, CHEM], [CELLS, ACIDS, LOOSE]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    for (const file of ["Cells.txt", "Acids.txt", "Loose.txt"]) expect(mover(sources, file)).toBeInTheDocument();
  });

  it("a select (if used) offers each module, No module and New module…", async () => {
    fakeServer([BIO, CHEM], [CELLS]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    const control = mover(sources, "Cells.txt");
    if (control.tagName !== "SELECT") return;  // a menu button: its entries are checked in the move tests
    const options = within(control).getAllByRole("option").map((option) => option.textContent);
    expect(options).toEqual(expect.arrayContaining(["Bio303", "Chem101", "No module", "New module…"]));
  });
});

describe("25.14 moving a source to a module", () => {
  it("sends PUT /documents/<id>/module with the module id, and the source changes group", async () => {
    const server = fakeServer([BIO, CHEM], [CELLS, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    await choose(mover(sources, "Cells.txt"), "Chem101");
    await waitFor(() => expect(filesOf(sources, "Chem101")).toEqual(["Acids.txt", "Cells.txt"]));
    expect(server.sent("PUT", "/documents/d1/module").map((call) => call.body)).toEqual([{ module_id: "m-chem" }]);
    expect(filesOf(sources, "Bio303")).toEqual([]);
  });

  it("another source and another module send their own id and module", async () => {
    const server = fakeServer([BIO, CHEM, HIST], [CELLS, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Acids.txt");
    await choose(mover(sources, "Acids.txt"), "Hist202");
    await waitFor(() => expect(filesOf(sources, "Hist202")).toEqual(["Acids.txt"]));
    expect(server.sent("PUT", "/documents/d3/module").map((call) => call.body)).toEqual([{ module_id: "m-hist" }]);
  });

  it("No module sends module_id null and moves the source to the last group", async () => {
    const server = fakeServer([BIO], [CELLS, ENZYMES]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    await choose(mover(sources, "Cells.txt"), "No module");
    await waitFor(() => expect(names(sources)).toEqual(["Bio303", "No module"]));
    expect(server.sent("PUT", "/documents/d1/module").map((call) => call.body)).toEqual([{ module_id: null }]);
    expect(filesOf(sources, "No module")).toEqual(["Cells.txt"]);
    expect(filesOf(sources, "Bio303")).toEqual(["Enzymes.txt"]);
  });

  it("the last source leaving a module does not remove the module heading", async () => {
    fakeServer([BIO, CHEM], [CELLS, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Acids.txt");
    await choose(mover(sources, "Acids.txt"), "Bio303");
    await waitFor(() => expect(filesOf(sources, "Bio303")).toEqual(["Acids.txt", "Cells.txt"]));
    expect(filesOf(sources, "Chem101")).toEqual([]);
  });

  it("a failed move shows the error and the source stays in its group", async () => {
    const server = fakeServer([BIO, CHEM], [CELLS, ACIDS], { "PUT /documents/d1/module": { status: 500, detail: "Move failed on purpose." } });
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    await choose(mover(sources, "Cells.txt"), "Chem101");
    await waitFor(() => expect(sources.textContent).toContain("Move failed on purpose."));
    expect(server.sent("PUT", "/documents/d1/module")).toHaveLength(1);
    expect(filesOf(sources, "Bio303")).toEqual(["Cells.txt"]);
    expect(filesOf(sources, "Chem101")).toEqual(["Acids.txt"]);
  });
});

describe("25.14 New module…", () => {
  it("asks for a name, then sends POST /modules and then PUT with the new id", async () => {
    const server = fakeServer([BIO], [CELLS, LOOSE]);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    await choose(mover(sources, "Loose.txt"), "New module…");
    const field = await screen.findByRole("textbox", { name: "Module name" });
    await userEvent.type(field, "Physics{Enter}");
    await waitFor(() => expect(filesOf(sources, "Physics")).toEqual(["Loose.txt"]));
    expect(server.sent("POST", "/modules").map((call) => call.body)).toEqual([{ name: "Physics" }]);
    expect(server.sent("PUT", "/documents/d4/module").map((call) => call.body)).toEqual([{ module_id: "m-new-1" }]);
    const order = server.calls.map((call) => `${call.method} ${call.path}`);
    expect(order.indexOf("POST /modules")).toBeLessThan(order.indexOf("PUT /documents/d4/module"));
  });

  it("works with no module yet, and a second name makes a second module", async () => {
    const server = fakeServer([], [CELLS, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    await choose(mover(sources, "Cells.txt"), "New module…");
    await userEvent.type(await screen.findByRole("textbox", { name: "Module name" }), "Algebra{Enter}");
    await waitFor(() => expect(filesOf(sources, "Algebra")).toEqual(["Cells.txt"]));
    await choose(mover(sources, "Acids.txt"), "New module…");
    await userEvent.type(await screen.findByRole("textbox", { name: "Module name" }), "Poetry{Enter}");
    await waitFor(() => expect(filesOf(sources, "Poetry")).toEqual(["Acids.txt"]));
    expect(server.sent("POST", "/modules").map((call) => call.body)).toEqual([{ name: "Algebra" }, { name: "Poetry" }]);
  });

  it("a name that exists already shows the message and does not move the source", async () => {
    const server = fakeServer([BIO], [CELLS, LOOSE]);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    await choose(mover(sources, "Loose.txt"), "New module…");
    await userEvent.type(await screen.findByRole("textbox", { name: "Module name" }), "bio303{Enter}");
    expect(await screen.findByText("A module with this name exists already.")).toBeInTheDocument();
    expect(server.sent("PUT", "/documents/d4/module")).toHaveLength(0);
    expect(filesOf(sources, "No module")).toEqual(["Loose.txt"]);
  });
});

describe("25.14 the Modules dialog", () => {
  it("lists each module with its name and exam date in fields, and a Delete button", async () => {
    fakeServer([CHEM, BIO], [CELLS]);
    await panel();
    const dialog = await openModules();
    expect(within(dialog).getByRole("textbox", { name: "Name of Chem101" })).toHaveValue("Chem101");
    expect(within(dialog).getByLabelText("Deadline of Chem101")).toHaveValue("2027-01-15");
    expect(within(dialog).getByRole("textbox", { name: "Name of Bio303" })).toHaveValue("Bio303");
    expect(within(dialog).getByLabelText("Deadline of Bio303")).toHaveValue("");
    expect(within(dialog).getByRole("button", { name: "Delete Chem101" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Delete Bio303" })).toBeInTheDocument();
    expect(within(dialog).getByText("The sources stay.")).toBeInTheDocument();
  });

  it("renaming sends PATCH with the new name and the groups show it", async () => {
    const server = fakeServer([BIO, CHEM], [CELLS, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    const dialog = await openModules();
    await typeAndSave(within(dialog).getByRole("textbox", { name: "Name of Bio303" }), "Biology II");
    await waitFor(() => expect(server.sent("PATCH", "/modules/m-bio").some((call) => call.body.name === "Biology II")).toBe(true));
    await waitFor(() => expect(names(sources)).toEqual(["Biology II", "Chem101"]));
    expect(filesOf(sources, "Biology II")).toEqual(["Cells.txt"]);
    expect(server.sent("PATCH", "/modules/m-chem")).toHaveLength(0);
  });

  it("renaming to a name that exists shows the message", async () => {
    fakeServer([BIO, CHEM], [CELLS]);
    await panel();
    const dialog = await openModules();
    await typeAndSave(within(dialog).getByRole("textbox", { name: "Name of Bio303" }), "CHEM101");
    expect(await screen.findByText("A module with this name exists already.")).toBeInTheDocument();
  });

  it("setting an exam date sends PATCH exam_date as YYYY-MM-DD", async () => {
    const server = fakeServer([BIO, CHEM], [CELLS]);
    await panel();
    const dialog = await openModules();
    const field = within(dialog).getByLabelText("Deadline of Bio303");
    await userEvent.click(field);  // focus the box first, as a user does: leaving it saves (28.19)
    fireEvent.change(field, { target: { value: "2027-03-09" } });
    await userEvent.tab();
    await waitFor(() => expect(server.sent("PATCH", "/modules/m-bio").some((call) => call.body.exam_date === "2027-03-09")).toBe(true));
  });

  it("clearing the exam date sends exam_date null", async () => {
    const server = fakeServer([BIO, CHEM], [ACIDS]);
    await panel();
    const dialog = await openModules();
    await userEvent.click(within(dialog).getByLabelText("Deadline of Chem101"));  // focus the box first, as a user does: leaving it saves (28.19)
    fireEvent.change(within(dialog).getByLabelText("Deadline of Chem101"), { target: { value: "" } });
    await userEvent.tab();
    await waitFor(() => expect(server.sent("PATCH", "/modules/m-chem").some((call) => call.body.exam_date === null)).toBe(true));
  });

  it("Delete sends DELETE; the sources stay and move to No module", async () => {
    const server = fakeServer([BIO, CHEM], [CELLS, ENZYMES, ACIDS]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    const dialog = await openModules();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete Bio303" }));
    await waitFor(() => expect(server.sent("DELETE", "/modules/m-bio")).toHaveLength(1));
    await waitFor(() => expect(names(sources)).toEqual(["Chem101", "No module"]));
    expect(filesOf(sources, "No module")).toEqual(["Cells.txt", "Enzymes.txt"]);
    expect(filesOf(sources, "Chem101")).toEqual(["Acids.txt"]);
    expect(within(dialog).queryByRole("button", { name: "Delete Bio303" })).not.toBeInTheDocument();
  });

  it("Delete of another module sends the id of that module", async () => {
    const server = fakeServer([BIO, CHEM], [CELLS]);
    await panel();
    const dialog = await openModules();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete Chem101" }));
    await waitFor(() => expect(server.sent("DELETE", "/modules/m-chem")).toHaveLength(1));
    expect(server.sent("DELETE", "/modules/m-bio")).toHaveLength(0);
  });
});
