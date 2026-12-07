import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Fixes of 25.14 (the Modules dialog note, names of only spaces, "New module…" that fails halfway)
// and of 25.15 (a reply for an earlier module choice is ignored).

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
const LOOSE: Doc = { document_id: "d4", filename: "Loose.txt", module_id: null };

type Call = { method: string; path: string; query: string; body: any };

/**
 * A fake server that keeps the modules. POST /modules answers 201 with the new module and adds it to its list.
 * `movePut` is the answer of PUT /documents/{id}/module (an error status makes the move fail).
 */
function modulesServer(initialModules: Mod[], docs: Doc[] = [LOOSE], movePut: { status: number; detail?: string } = { status: 200 }) {
  let modules = initialModules.map((item) => ({ ...item }));
  let created = 0;
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [rawPath, query = ""] = url.split("?");
    const path = decodeURIComponent(rawPath);
    const method = options.method ?? "GET";
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ method, path, query, body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    const withCount = (item: Mod) => ({ ...item, document_count: 0 });
    if (method === "GET" && path === "/account") return json(ACCOUNT);
    if (method === "GET" && path === "/documents") return json(docs.map(fullDoc));
    if (method === "GET" && path === "/modules") return json([...modules].sort((a, b) => a.name.localeCompare(b.name)).map(withCount));
    if (method === "GET" && (path === "/chat" || path === "/progress" || path === "/history")) return json([]);
    if (method === "GET" && path === "/due") return json({ items: [], due_count: 0, next_due_at: null });
    if (method === "POST" && path === "/modules") {
      const made = { module_id: `m-new-${++created}`, name: String(body.name), exam_date: null };
      modules = [...modules, made];
      return json(withCount(made), 201);
    }
    const patch = /^\/modules\/([^/]+)$/.exec(path);
    if (method === "DELETE" && patch) {
      modules = modules.filter((item) => item.module_id !== patch[1]);
      return new Response(null, { status: 204 });
    }
    if (method === "PUT" && /^\/documents\/[^/]+\/module$/.test(path)) {
      if (movePut.status >= 300) return json({ detail: movePut.detail }, movePut.status);
      return json(fullDoc(docs[0]));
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
async function openModules() {
  await userEvent.click(screen.getByRole("button", { name: "Modules" }));
  return screen.findByRole("dialog", { name: "Modules" });
}
const mover = (sources: HTMLElement, file: string) => within(sources).getByLabelText(`Move ${file} to module`);
const optionsOf = (control: HTMLElement) => within(control).getAllByRole("option").map((option) => option.textContent);
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 60)); });

describe("25.14 the note about the sources in the Modules dialog", () => {
  it("is not in the dialog when there is no module", async () => {
    modulesServer([]);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    const dialog = await openModules();
    expect(within(dialog).queryByText("The sources stay.")).not.toBeInTheDocument();
  });

  it.each([
    [[BIO]],
    [[BIO, CHEM]],
  ])("is in the dialog when it lists modules (%j)", async (modules) => {
    modulesServer(modules);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    const dialog = await openModules();
    await within(dialog).findByRole("textbox", { name: `Name of ${modules[0].name}` });
    expect(within(dialog).getByText("The sources stay.")).toBeInTheDocument();
  });

  it("appears when the first module is added in the dialog, and goes when the last one is deleted", async () => {
    modulesServer([]);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    const dialog = await openModules();
    expect(within(dialog).queryByText("The sources stay.")).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByRole("textbox", { name: "New module name" }), "Physics{Enter}");
    await within(dialog).findByRole("textbox", { name: "Name of Physics" });
    expect(within(dialog).getByText("The sources stay.")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete Physics" }));
    await waitFor(() => expect(within(dialog).queryByRole("textbox", { name: "Name of Physics" })).not.toBeInTheDocument());
    expect(within(dialog).queryByText("The sources stay.")).not.toBeInTheDocument();
  });
});

describe("25.14 a name of only spaces sends no request", () => {
  const EMPTY_NAMES = [["spaces", "   "], ["one space", " "], ["a tab", "\t"], ["spaces and tabs", " \t  \t "]] as const;

  async function dialogField(initial: Mod[]) {
    const server = modulesServer(initial);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    const dialog = await openModules();
    return { server, dialog, field: within(dialog).getByRole("textbox", { name: "New module name" }) };
  }
  /** Sets the whole value at once: a tab key in userEvent.type would move the focus. */
  const setValue = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });

  it.each(EMPTY_NAMES)("in the dialog, %s and the Add button send no POST /modules", async (_label, value) => {
    const { server, dialog, field } = await dialogField([BIO]);
    setValue(field, value);
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await settle();
    expect(server.sent("POST", "/modules")).toHaveLength(0);
  });

  it.each(EMPTY_NAMES)("in the dialog, %s and Enter send no POST /modules", async (_label, value) => {
    const { server, field } = await dialogField([BIO]);
    setValue(field, value);
    await userEvent.type(field, "{Enter}");
    await settle();
    expect(server.sent("POST", "/modules")).toHaveLength(0);
  });

  it("in the dialog, typed spaces send no POST /modules (with no module yet as well)", async () => {
    const { server, dialog, field } = await dialogField([]);
    await userEvent.type(field, "     ");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await userEvent.type(field, "{Enter}");
    await settle();
    expect(server.sent("POST", "/modules")).toHaveLength(0);
  });

  it("in the dialog, a name with spaces around it is still sent, trimmed (must not change)", async () => {
    const { server, dialog, field } = await dialogField([BIO]);
    setValue(field, "  Physics  ");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(server.sent("POST", "/modules").map((call) => call.body)).toEqual([{ name: "Physics" }]));
  });

  async function newModuleForm(initial: Mod[]) {
    const server = modulesServer(initial);
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    await userEvent.selectOptions(mover(sources, "Loose.txt"), "New module…");
    const field = await screen.findByRole("textbox", { name: "Module name" });
    return { server, sources, field, form: field.closest("form") as HTMLElement };
  }

  it.each(EMPTY_NAMES)("in New module…, %s and the Add button send no POST /modules and no move", async (_label, value) => {
    const { server, form, field } = await newModuleForm([BIO]);
    fireEvent.change(field, { target: { value } });
    await userEvent.click(within(form).getByRole("button", { name: "Add" }));
    await settle();
    expect(server.sent("POST", "/modules")).toHaveLength(0);
    expect(server.sent("PUT", "/documents/d4/module")).toHaveLength(0);
  });

  it.each(EMPTY_NAMES)("in New module…, %s and Enter send no POST /modules and no move", async (_label, value) => {
    const { server, field } = await newModuleForm([BIO]);
    fireEvent.change(field, { target: { value } });
    await userEvent.type(field, "{Enter}");
    await settle();
    expect(server.sent("POST", "/modules")).toHaveLength(0);
    expect(server.sent("PUT", "/documents/d4/module")).toHaveLength(0);
  });

  it("in New module…, a name with spaces around it is still sent, trimmed (must not change)", async () => {
    const { server, field } = await newModuleForm([BIO]);
    fireEvent.change(field, { target: { value: "  Physics " } });
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(server.sent("POST", "/modules").map((call) => call.body)).toEqual([{ name: "Physics" }]));
    await waitFor(() => expect(server.sent("PUT", "/documents/d4/module")).toHaveLength(1));
  });
});

describe("25.14 New module… makes the module but the move fails", () => {
  it.each([
    ["Physics", "Move failed on purpose."],
    ["Algebra", "The server could not move it."],
  ])("shows the error, loads the modules again, and %s is in the picker and in the move controls", async (name, detail) => {
    const server = modulesServer([BIO], [LOOSE], { status: 500, detail });
    const sources = await panel();
    await within(sources).findByText("Loose.txt");
    expect(optionsOf(mover(sources, "Loose.txt"))).not.toContain(name);

    await userEvent.selectOptions(mover(sources, "Loose.txt"), "New module…");
    await userEvent.type(await screen.findByRole("textbox", { name: "Module name" }), `${name}{Enter}`);

    await waitFor(() => expect(sources.textContent).toContain(detail));
    expect(server.sent("POST", "/modules").map((call) => call.body)).toEqual([{ name }]);
    expect(server.sent("PUT", "/documents/d4/module")).toHaveLength(1);

    // A new GET /modules was sent after the failed PUT.
    await waitFor(() => {
      const order = server.calls.map((call) => `${call.method} ${call.path}`);
      expect(order.lastIndexOf("GET /modules")).toBeGreaterThan(order.indexOf("PUT /documents/d4/module"));
    });

    const picker = within(sources).getByRole("combobox", { name: "Active module" });
    await waitFor(() => expect(optionsOf(picker)).toContain(name));
    expect(optionsOf(mover(sources, "Loose.txt"))).toContain(name);
    expect(sources.textContent).toContain(detail);  // the error stays
  });
});

describe("25.15 a reply for an earlier module choice is ignored", () => {
  const A: Mod = { module_id: "m-a", name: "Alpha101", exam_date: null };
  const B: Mod = { module_id: "m-b", name: "Beta202", exam_date: null };
  const NAME = { "m-a": A.name, "m-b": B.name } as Record<string, string>;
  const DOC = { document_id: "d1", filename: "Cells.txt", module_id: null };

  // Clearly different numbers for the two modules.
  const DATA = {
    "m-a": { mastered: 7, review: 2, source: "Alpha notes.txt", due: 9, rate: "90% correct (9 of 10)", wrong: "Alpha wrong question?" },
    "m-b": { mastered: 3, review: 1, source: "Beta notes.txt", due: 4, rate: "20% correct (1 of 5)", wrong: "Beta wrong question?" },
  } as Record<string, { mastered: number; review: number; source: string; due: number; rate: string; wrong: string }>;
  const progressRow = (id: string) => ({
    document_id: `doc-${id}`, filename: DATA[id].source, chunk_count: 4, covered_chunks: 2, coverage: 0.5, mastery: 0.5,
    questions_mastered: DATA[id].mastered, questions_to_review: DATA[id].review, weak_parts: 0, topics: [],
  });
  const calibration = (id: string) => ({
    levels: [{ confidence: 3, count: id === "m-a" ? 10 : 5, correct: id === "m-a" ? 9 : 1, partly: 0, wrong: 0 }],
    sure_but_wrong: [{ question: DATA[id].wrong, chunk_id: "c", document_id: "d1", answer: "x", attempted_at: "2026-11-28T14:45:00Z" }],
  });

  /**
   * The replies for `slow` (progress, due, confidence) wait until the test calls release().
   * The replies for the other module come at once.
   */
  function server(slow: string) {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    let held = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
      const [path, query = ""] = url.split("?");
      const method = options.method ?? "GET";
      const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
      const module = new URLSearchParams(query).get("module_id");
      if (method === "GET" && module && ["/progress", "/due", "/calibration"].includes(path) && module === slow) {
        held++;
        await gate;
      }
      if (method === "GET" && path === "/account") return json(ACCOUNT);
      if (method === "GET" && path === "/documents") return json([fullDoc(DOC)]);
      if (method === "GET" && path === "/modules") return json([A, B].map((item) => ({ ...item, document_count: 0 })));
      if (method === "GET" && (path === "/chat" || path === "/history")) return json([]);
      if (method === "GET" && path === "/progress") return json(module ? [progressRow(module)] : []);
      if (method === "GET" && path === "/due") return json({ items: [], due_count: module ? DATA[module].due : 0, next_due_at: null });
      if (method === "GET" && path === "/calibration") return json(module ? calibration(module) : { levels: [], sure_but_wrong: [] });
      return json({ detail: "Not found" }, 404);
    }));
    return { release: () => release(), held: () => held };
  }

  async function start(view: string, from: string) {
    localStorage.setItem("shu.module", from);
    window.history.replaceState(null, "", view);
    return server(from);
  }
  async function switchTo(to: string) {
    const picker = await screen.findByRole("combobox", { name: "Active module" });
    await waitFor(() => expect(within(picker).getAllByRole("option")).toHaveLength(3));
    await userEvent.selectOptions(picker, NAME[to]);
  }

  const CHANGES = [["m-a", "m-b"], ["m-b", "m-a"]] as const;

  it.each(CHANGES)("Progress numbers: after a change from %s to %s the old reply does not replace them", async (from, to) => {
    const fake = await start("/#/progress", from);
    render(<App />);
    const progress = await screen.findByRole("region", { name: "Progress" });
    await waitFor(() => expect(fake.held()).toBeGreaterThan(0));
    await switchTo(to);

    const answered = () => within(progress).getByText("Questions answered").nextElementSibling!.textContent;
    const wanted = String(DATA[to].mastered + DATA[to].review);
    await waitFor(() => expect(answered()).toBe(wanted));
    expect(within(progress).getByRole("heading", { name: DATA[to].source })).toBeInTheDocument();

    fake.release();
    await settle();
    expect(answered()).toBe(wanted);
    expect(within(progress).getByRole("heading", { name: DATA[to].source })).toBeInTheDocument();
    expect(within(progress).queryByRole("heading", { name: DATA[from].source })).not.toBeInTheDocument();
  });

  it.each(CHANGES)("the due count: after a change from %s to %s the old reply does not replace it", async (from, to) => {
    const fake = await start("/#/progress", from);
    render(<App />);
    await screen.findByRole("region", { name: "Progress" });
    await waitFor(() => expect(fake.held()).toBeGreaterThan(0));
    await switchTo(to);
    await waitFor(() => expect(screen.getAllByLabelText(`${DATA[to].due} due`).length).toBeGreaterThan(0));

    fake.release();
    await settle();
    expect(screen.getAllByLabelText(`${DATA[to].due} due`).length).toBeGreaterThan(0);
    expect(screen.queryAllByLabelText(`${DATA[from].due} due`)).toHaveLength(0);
  });

  it.each(CHANGES)("the Confidence part: after a change from %s to %s the old reply does not replace it", async (from, to) => {
    const fake = await start("/#/progress", from);
    render(<App />);
    await screen.findByRole("region", { name: "Progress" });
    await waitFor(() => expect(fake.held()).toBeGreaterThan(0));
    await switchTo(to);

    const part = async () => screen.findByRole("region", { name: "Confidence" });
    await waitFor(async () => expect(within(await part()).getByText(new RegExp(DATA[to].rate.replace(/[()]/g, "\\$&")))).toBeInTheDocument());
    expect(within(await part()).getByText(DATA[to].wrong)).toBeInTheDocument();

    fake.release();
    await settle();
    const after = await part();
    expect(within(after).getByText(new RegExp(DATA[to].rate.replace(/[()]/g, "\\$&")))).toBeInTheDocument();
    expect(within(after).getByText(DATA[to].wrong)).toBeInTheDocument();
    expect(within(after).queryByText(DATA[from].wrong)).not.toBeInTheDocument();
  });
});
