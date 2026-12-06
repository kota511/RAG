import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 25.14 last part: a user with no module sees the plain list, and can add the first module in the "Modules" dialog.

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
  vi.spyOn(window, "confirm").mockReturnValue(true);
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

const EXISTS = "A module with this name exists already.";
const headings = (sources: HTMLElement) => within(sources).queryAllByRole("heading").filter((node) => node.textContent?.trim() !== SKIP);
const moveControls = (sources: HTMLElement) => within(sources).queryAllByLabelText(/^Move .* to module$/);

describe("25.14 a user with no module", () => {
  it.each([
    [[doc("d1", "Cells.txt", null)]],
    [[doc("d1", "Cells.txt", null), doc("d2", "Loose.txt", null), doc("d3", "Notes.txt", null)]],
  ])("shows a plain list: no heading, no Move control, no picker, but the Modules button", async (docs) => {
    fakeServer([], docs);
    const sources = await panel();
    for (const item of docs) await within(sources).findByText(item.filename);
    expect(headings(sources)).toEqual([]);
    expect(within(sources).queryByText("No module")).toBeNull();
    expect(moveControls(sources)).toEqual([]);
    for (const item of docs) expect(within(sources).queryByLabelText(`Move ${item.filename} to module`)).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Active module" })).toBeNull();
    expect(screen.getByRole("button", { name: "Modules" })).toBeTruthy();
  });
});

describe("25.14 a user with a module", () => {
  it("gives every source a Move control and shows the picker", async () => {
    fakeServer([BIO], [CELLS, LOOSE]);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    expect(mover(sources, "Cells.txt")).toBeTruthy();
    expect(mover(sources, "Loose.txt")).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Active module" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Modules" })).toBeTruthy();
  });
});

describe("25.14 the Add box in the Modules dialog", () => {
  async function ready(mods: Mod[], docs: Doc[], fail: Fail = {}) {
    const server = fakeServer(mods, docs, fail);
    const sources = await panel();
    await within(sources).findByText(docs[0].filename);
    const dialog = await openModules();
    return { server, sources, dialog };
  }

  it("has a box named New module name and an Add button when there is no module", async () => {
    const { dialog } = await ready([], [LOOSE]);
    expect(within(dialog).getByRole("textbox", { name: "New module name" })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Add" })).toBeTruthy();
  });

  it.each([["Bio303", "Bio303"], ["  Chem 101  ", "Chem 101"], [" Art  history ", "Art  history"]])(
    "sends POST /modules with the trimmed name for %j", async (typed, sentName) => {
      const { server, dialog } = await ready([], [LOOSE]);
      await userEvent.type(within(dialog).getByRole("textbox", { name: "New module name" }), typed);
      await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(server.sent("POST", "/modules")).toHaveLength(1));
      expect(server.sent("POST", "/modules")[0].body).toEqual({ name: sentName });
    });

  it.each(["Bio303", "Physics 2"])("after Add of %s: reloads the list, shows the module and empties the box", async (name) => {
    const { server, dialog } = await ready([], [LOOSE]);
    const before = server.sent("GET", "/modules").length;
    const box = within(dialog).getByRole("textbox", { name: "New module name" });
    await userEvent.type(box, name);
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    expect(await within(dialog).findByRole("textbox", { name: `Name of ${name}` })).toBeTruthy();
    expect(server.sent("GET", "/modules").length).toBeGreaterThan(before);
    expect((box as HTMLInputElement).value).toBe("");
    expect(within(dialog).queryByRole("alert")).toBeNull();
  });

  it.each(["Bio303", "bio303"])("answers 409 for %s with the message and keeps the typed name", async (typed) => {
    const { server, dialog } = await ready([BIO], [CELLS]);
    const box = within(dialog).getByRole("textbox", { name: "New module name" }) as HTMLInputElement;
    await userEvent.type(box, typed);
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    expect((await within(dialog).findByRole("alert")).textContent).toBe(EXISTS);
    expect(server.sent("POST", "/modules")).toHaveLength(1);
    expect(box.value).toBe(typed);
  });

  it("works when modules exist already", async () => {
    const { server, dialog } = await ready([BIO, CHEM], [CELLS]);
    await userEvent.type(within(dialog).getByRole("textbox", { name: "New module name" }), "Hist202");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    expect(await within(dialog).findByRole("textbox", { name: "Name of Hist202" })).toBeTruthy();
    expect(server.sent("POST", "/modules")[0].body).toEqual({ name: "Hist202" });
    expect(within(dialog).getByRole("textbox", { name: "Name of Bio303" })).toBeTruthy();
  });

  it("sends no request when the box is empty", async () => {
    const { server, dialog } = await ready([], [LOOSE]);
    const box = within(dialog).getByRole("textbox", { name: "New module name" }) as HTMLInputElement;
    expect(box.required).toBe(true);
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await userEvent.type(box, "x{Backspace}{Enter}");
    expect(server.sent("POST", "/modules")).toHaveLength(0);
  });
});
