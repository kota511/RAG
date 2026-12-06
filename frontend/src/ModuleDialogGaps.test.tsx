import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// Gaps in the tests of the Modules dialog (SPEC 25.11, 25.14): a name box that is left unchanged sends nothing,
// a failed rename puts the old name back, and the box follows a name that changed elsewhere.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
type Mod = { module_id: string; name: string; exam_date: string | null };
const BIO: Mod = { module_id: "m-bio", name: "Bio303", exam_date: null };
const CHEM: Mod = { module_id: "m-chem", name: "Chem101", exam_date: null };
const DOC = {
  document_id: "d1", filename: "Cells.txt", module_id: null, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
};

type Call = { method: string; path: string; body: any };

/** A fake server that keeps the modules. A PATCH with the name "Taken" gets 409; one with "Broken" gets 500. */
function fakeServer(initial: Mod[]) {
  const state = { modules: initial.map((item) => ({ ...item })) };
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [rawPath] = url.split("?");
    const path = decodeURIComponent(rawPath);
    const method = options.method ?? "GET";
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ method, path, body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    const withCount = (item: Mod) => ({ ...item, document_count: 0 });
    if (method === "GET" && path === "/account") return json(ACCOUNT);
    if (method === "GET" && path === "/documents") return json([DOC]);
    if (method === "GET" && path === "/modules") return json(state.modules.map(withCount));
    if (method === "GET" && ["/chat", "/progress", "/history"].includes(path)) return json([]);
    if (method === "GET" && path === "/due") return json({ items: [], due_count: 0, next_due_at: null });
    if (method === "POST" && path === "/modules") {
      const made = { module_id: `m-new-${state.modules.length}`, name: String(body.name), exam_date: null };
      state.modules.push(made);
      return json(withCount(made), 201);
    }
    const one = /^\/modules\/([^/]+)$/.exec(path);
    if (method === "PATCH" && one) {
      if (body.name === "Taken") return json({ detail: "exists" }, 409);
      if (body.name === "Broken") return json({ detail: "The server broke." }, 500);
      const found = state.modules.find((item) => item.module_id === one[1])!;
      Object.assign(found, body);
      return json(withCount(found));
    }
    return json({ detail: "Not found" }, 404);
  }));
  const patches = () => calls.filter((call) => call.method === "PATCH");
  return { state, calls, patches };
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  window.location.hash = "";
  localStorage.clear();
});

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 60)); });
async function openDialog() {
  render(<App />);
  await screen.findByRole("complementary", { name: "Knowledge base" });
  await userEvent.click(screen.getByRole("button", { name: "Modules" }));
  return screen.findByRole("dialog", { name: "Modules" });
}
const nameBox = (dialog: HTMLElement, name: string) => within(dialog).findByRole("textbox", { name: `Name of ${name}` });

describe("25.14 leaving a name box without a change sends nothing", () => {
  it.each([["Bio303", BIO], ["Chem101", CHEM]])("clicking into the box of %s and leaving sends no PATCH", async (name) => {
    const server = fakeServer([BIO, CHEM]);
    const dialog = await openDialog();
    const box = await nameBox(dialog, name);
    await userEvent.click(box);
    await userEvent.tab();
    await settle();
    expect(server.patches()).toHaveLength(0);
    expect(box).toHaveValue(name);
  });

  it("only spaces added around the name send no PATCH, and the box shows the name again", async () => {
    const server = fakeServer([BIO]);
    const dialog = await openDialog();
    const box = await nameBox(dialog, "Bio303");
    await userEvent.type(box, "   ");
    await userEvent.tab();
    await settle();
    expect(server.patches()).toHaveLength(0);
    expect(box).toHaveValue("Bio303");
  });

  it("a changed name sends one PATCH with the trimmed name (must not change)", async () => {
    const server = fakeServer([BIO]);
    const dialog = await openDialog();
    const box = await nameBox(dialog, "Bio303");
    await userEvent.clear(box);
    await userEvent.type(box, "  Biology  ");
    await userEvent.tab();
    await waitFor(() => expect(server.patches()).toHaveLength(1));
    expect(server.patches()[0]).toMatchObject({ path: "/modules/m-bio", body: { name: "Biology" } });
  });
});

describe("25.14 a failed rename puts the old name back", () => {
  it.each([
    ["Taken", "A module with this name exists already."],
    ["Broken", "The server broke."],
  ])("a name that the server refuses (%s): the box shows the old name and the error shows", async (typed, message) => {
    const server = fakeServer([BIO]);
    const dialog = await openDialog();
    const box = await nameBox(dialog, "Bio303");
    await userEvent.clear(box);
    await userEvent.type(box, typed);
    await userEvent.tab();
    await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent(message));
    expect(server.patches()).toHaveLength(1);
    expect(box).toHaveValue("Bio303");
  });
});

describe("25.14 the name box follows a name that changed outside the box", () => {
  it("a module renamed on the server shows its new name in the dialog after the list is loaded again", async () => {
    const server = fakeServer([BIO, CHEM]);
    const dialog = await openDialog();
    await nameBox(dialog, "Bio303");
    server.state.modules[0].name = "Biology 303";  // another tab renamed it
    // Adding a module loads the list again.
    await userEvent.type(within(dialog).getByRole("textbox", { name: "New module name" }), "Physics{Enter}");
    const renamed = await within(dialog).findByRole("textbox", { name: "Name of Biology 303" });
    expect(renamed).toHaveValue("Biology 303");
    expect(within(dialog).getByRole("textbox", { name: "Name of Chem101" })).toHaveValue("Chem101");
  });
});
