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
const summary = (id: string, filename: string, topics: string[] = []): Summary => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics, has_file: false,
});
const OLD = summary("old", "Biology notes.txt");

/**
 * A fake server. Each POST /documents waits until the test calls finish(name), so the test decides
 * when each upload ends. `failures` maps a file name to the error the server gives for it.
 */
function fakeServer(existing: Summary[], failures: Record<string, { status: number; detail: string }> = {}) {
  let documents = existing;
  const pending = new Map<string, () => void>();
  const requested: string[] = [];
  const deleted: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    let reply: { status?: number; body?: unknown } = { status: 404, body: { detail: "Not found" } };
    if (route === "GET /account") reply = { body: ACCOUNT };
    else if (route === "GET /documents") reply = { body: documents };
    else if (route === "GET /chat" || route === "GET /progress") reply = { body: [] };
    else if (route.startsWith("GET /due")) reply = { body: EMPTY_DUE };
    else if (route === "POST /documents") {
      const name = ((options.body as FormData).get("file") as File).name;
      requested.push(name);
      await new Promise<void>((resolve) => pending.set(name, resolve));
      const failure = failures[name];
      if (failure) reply = { status: failure.status, body: { detail: failure.detail } };
      else {
        const added = summary(`id-${name}`, name);
        documents = [...documents, added];
        reply = { body: { document_id: added.document_id, filename: name, chunk_count: 2 } };
      }
    } else if (route.startsWith("DELETE /documents/")) {
      const id = decodeURIComponent(path.slice("/documents/".length));
      deleted.push(id);
      documents = documents.filter((doc) => doc.document_id !== id);
      return new Response(null, { status: 204 });
    }
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return {
    requested, deleted,
    /** Ends the upload of this file (waits until the page has asked for it). */
    async finish(name: string) {
      await waitFor(() => expect(pending.has(name)).toBe(true));
      pending.get(name)!();
      pending.delete(name);
    },
  };
}

const file = (name: string) => new File(["hello"], name, { type: "text/plain" });

async function panel() {
  render(<App />);
  return screen.findByRole("complementary", { name: "Knowledge base" });
}
const input = (sources: HTMLElement) => sources.querySelector('input[type="file"]') as HTMLInputElement;
const pick = (sources: HTMLElement, ...names: string[]) => userEvent.upload(input(sources), names.map(file));
const statusText = (sources: HTMLElement) => within(sources).queryByRole("status")?.textContent ?? "";
const waitForStatus = (sources: HTMLElement, text: string) => waitFor(() => expect(statusText(sources)).toBe(text));

describe("24.45 several files upload one after the other", () => {
  it("the file picker takes several files", async () => {
    fakeServer([OLD]);
    const sources = await panel();
    expect(input(sources).multiple).toBe(true);
  });

  it("shows the place in the queue and starts the next file only when the last one has ended", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "a.txt", "b.txt", "c.txt");

    await waitForStatus(sources, 'Adding 1 of 3: "a.txt"');
    expect(server.requested).toEqual(["a.txt"]);

    await server.finish("a.txt");
    await waitForStatus(sources, 'Adding 2 of 3: "b.txt"');
    expect(server.requested).toEqual(["a.txt", "b.txt"]);

    await server.finish("b.txt");
    await waitForStatus(sources, 'Adding 3 of 3: "c.txt"');
    expect(server.requested).toEqual(["a.txt", "b.txt", "c.txt"]);

    await server.finish("c.txt");
    for (const name of ["a.txt", "b.txt", "c.txt"]) expect(await within(sources).findByText(name)).toBeInTheDocument();
    await waitFor(() => expect(within(sources).queryByRole("status")).not.toBeInTheDocument());
  });

  it("counts a different batch with its own total", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "x.txt", "y.txt");
    await waitForStatus(sources, 'Adding 1 of 2: "x.txt"');
    await server.finish("x.txt");
    await waitForStatus(sources, 'Adding 2 of 2: "y.txt"');
    await server.finish("y.txt");
    await within(sources).findByText("y.txt");
  });

  it("a failed file in the middle does not stop the rest, and the end names it with its reason", async () => {
    const server = fakeServer([OLD], { "b.txt": { status: 400, detail: "Could not read that source." } });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "a.txt", "b.txt", "c.txt");
    await server.finish("a.txt");
    await server.finish("b.txt");
    await server.finish("c.txt");

    await waitFor(() => {
      expect(statusText(sources)).toContain("b.txt");
      expect(statusText(sources)).toContain("Could not read that source.");
    });
    expect(server.requested).toEqual(["a.txt", "b.txt", "c.txt"]);
    expect(await within(sources).findByText("a.txt")).toBeInTheDocument();
    expect(await within(sources).findByText("c.txt")).toBeInTheDocument();
    expect(within(sources).queryByText("b.txt")).not.toBeInTheDocument();
  });

  it("names every failed file, each with its own reason", async () => {
    const server = fakeServer([OLD], {
      "first.txt": { status: 400, detail: "Reason ONE." },
      "third.txt": { status: 413, detail: "Reason TWO." },
    });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "first.txt", "second.txt", "third.txt");
    for (const name of ["first.txt", "second.txt", "third.txt"]) await server.finish(name);
    await waitFor(() => {
      const text = statusText(sources);
      for (const part of ["first.txt", "Reason ONE.", "third.txt", "Reason TWO."]) expect(text).toContain(part);
    });
    expect(await within(sources).findByText("second.txt")).toBeInTheDocument();
    expect(statusText(sources)).not.toContain("second.txt");
  });

  it("the first file may fail and the last one still goes up", async () => {
    const server = fakeServer([OLD], { "bad.txt": { status: 400, detail: "Could not read that source." } });
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "bad.txt", "good.txt");
    await server.finish("bad.txt");
    await server.finish("good.txt");
    expect(await within(sources).findByText("good.txt")).toBeInTheDocument();
    await waitFor(() => expect(statusText(sources)).toContain("bad.txt"));
  });

  it("a file over 10 MB fails with its reason and the next file still goes up", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    const huge = file("huge.txt");
    Object.defineProperty(huge, "size", { value: 11 * 1024 * 1024 });
    await userEvent.upload(input(sources), [huge, file("small.txt")]);
    await server.finish("small.txt");
    expect(await within(sources).findByText("small.txt")).toBeInTheDocument();
    expect(server.requested).toEqual(["small.txt"]);
    await waitFor(() => {
      expect(statusText(sources)).toContain("huge.txt");
      expect(statusText(sources)).toContain("File is too large (max 10 MB)");
    });
  });

  it("when every file works there is no failure text", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "one.txt", "two.txt");
    await server.finish("one.txt");
    await server.finish("two.txt");
    await within(sources).findByText("two.txt");
    await waitFor(() => expect(within(sources).queryByRole("status")).not.toBeInTheDocument());
  });

  it("files picked while the queue runs join the end of the queue", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "a.txt", "b.txt");
    await waitForStatus(sources, 'Adding 1 of 2: "a.txt"');

    expect(within(sources).getByRole("button", { name: "Add source" })).toBeEnabled();
    await pick(sources, "c.txt");
    expect(server.requested).toEqual(["a.txt"]);  // still one at a time

    await server.finish("a.txt");
    await waitForStatus(sources, 'Adding 2 of 3: "b.txt"');
    await server.finish("b.txt");
    await waitForStatus(sources, 'Adding 3 of 3: "c.txt"');
    await server.finish("c.txt");
    expect(server.requested).toEqual(["a.txt", "b.txt", "c.txt"]);
    for (const name of ["a.txt", "b.txt", "c.txt"]) expect(await within(sources).findByText(name)).toBeInTheDocument();
  });

  it("one file picked while a single upload runs is uploaded after it", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "first.txt");
    await waitFor(() => expect(server.requested).toEqual(["first.txt"]));
    await pick(sources, "second.txt");
    expect(server.requested).toEqual(["first.txt"]);
    await server.finish("first.txt");
    await waitFor(() => expect(server.requested).toEqual(["first.txt", "second.txt"]));
    await server.finish("second.txt");
    expect(await within(sources).findByText("second.txt")).toBeInTheDocument();
  });

  it("another source can be deleted while uploads run, and the queue goes on", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "a.txt", "b.txt");
    await waitFor(() => expect(server.requested).toEqual(["a.txt"]));

    const remove = within(sources).getByRole("button", { name: "Delete Biology notes.txt" });
    expect(remove).toBeEnabled();
    await userEvent.click(remove);
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Delete source" })).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(server.deleted).toEqual(["old"]));
    await waitFor(() => expect(within(sources).queryByText("Biology notes.txt")).not.toBeInTheDocument());

    await server.finish("a.txt");
    await server.finish("b.txt");
    expect(await within(sources).findByText("a.txt")).toBeInTheDocument();
    expect(await within(sources).findByText("b.txt")).toBeInTheDocument();
    expect(server.requested).toEqual(["a.txt", "b.txt"]);
  });

  it("a single file still gets the status line of 23.4 (must not change)", async () => {
    const server = fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await pick(sources, "Solo.txt");
    await server.finish("Solo.txt");
    expect(await within(sources).findByText("Solo.txt")).toBeInTheDocument();
    await waitFor(() => expect(within(sources).queryByRole("status")).not.toBeInTheDocument());
  });
});

describe("24.44 the Add source menu", () => {
  const opener = (sources: HTMLElement) => within(sources).getByRole("button", { name: "Add source" });
  const menuOpen = () => screen.queryByRole("button", { name: "Website link" }) !== null;
  async function open() {
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    await userEvent.click(opener(sources));
    expect(menuOpen()).toBe(true);
    return sources;
  }

  it.each([
    ["the search box", (sources: HTMLElement) => within(sources).getByRole("searchbox", { name: "Search sources" })],
    ["the source list", (sources: HTMLElement) => within(sources).getByText("Biology notes.txt")],
    ["the page header", (sources: HTMLElement) => within(sources).getByRole("heading", { name: "Knowledge base" })],
  ])("closes on a click on %s", async (_name, target) => {
    fakeServer([OLD]);
    const sources = await open();
    await userEvent.click(target(sources));
    expect(menuOpen()).toBe(false);
  });

  it("closes on a click outside the sources panel", async () => {
    fakeServer([OLD]);
    await open();
    await userEvent.click(document.body);
    expect(menuOpen()).toBe(false);
  });

  it("closes on Escape when the focus is on a menu item, and the focus returns to Add source", async () => {
    fakeServer([OLD]);
    const sources = await open();
    await userEvent.keyboard("{Escape}");
    expect(menuOpen()).toBe(false);
    expect(opener(sources)).toHaveFocus();
  });

  it("closes on Escape when the focus is anywhere else in the page, and the focus returns to Add source", async () => {
    fakeServer([OLD]);
    const sources = await open();
    within(sources).getByRole("searchbox", { name: "Search sources" }).focus();
    expect(menuOpen()).toBe(true);
    await userEvent.keyboard("{Escape}");
    expect(menuOpen()).toBe(false);
    expect(opener(sources)).toHaveFocus();
  });

  it("closes on Escape when the focus is outside the sources panel", async () => {
    fakeServer([OLD]);
    const sources = await open();
    (screen.getAllByRole("navigation", { name: "Main" })[0].querySelector("button") as HTMLElement).focus();
    await userEvent.keyboard("{Escape}");
    expect(menuOpen()).toBe(false);
    expect(opener(sources)).toHaveFocus();
  });

  it("a click on the Add source button closes the open menu", async () => {
    fakeServer([OLD]);
    const sources = await open();
    await userEvent.click(opener(sources));
    expect(menuOpen()).toBe(false);
  });

  it("a click on a menu item still works (must not change)", async () => {
    fakeServer([OLD]);
    const sources = await open();
    await userEvent.click(screen.getByRole("button", { name: "Website link" }));
    expect(menuOpen()).toBe(false);
    expect(await within(sources).findByPlaceholderText("https://")).toBeInTheDocument();
  });

  it("Escape with the menu closed does not move the focus", async () => {
    fakeServer([OLD]);
    const sources = await panel();
    await within(sources).findByText("Biology notes.txt");
    const search = within(sources).getByRole("searchbox", { name: "Search sources" });
    search.focus();
    await userEvent.keyboard("{Escape}");
    expect(search).toHaveFocus();
    expect(menuOpen()).toBe(false);
  });

  it("the menu opens again after it was closed by a click outside", async () => {
    fakeServer([OLD]);
    const sources = await open();
    await userEvent.click(document.body);
    await userEvent.click(opener(sources));
    expect(menuOpen()).toBe(true);
  });
});

describe("24.46 the source search also matches topic names", () => {
  const DOCS = [
    summary("cells", "Cells.txt", ["Photosynthesis", "Mitosis"]),
    summary("rome", "History.txt", ["Roman Empire"]),
    summary("plain", "Plain.txt"),
  ];
  async function search(text: string) {
    fakeServer(DOCS);
    const sources = await panel();
    await within(sources).findByText("Cells.txt");
    await userEvent.type(within(sources).getByRole("searchbox", { name: "Search sources" }), text);
    return sources;
  }
  const names = (sources: HTMLElement) => within(sources).queryAllByRole("listitem").map((li) => li.textContent ?? "");
  const shows = (sources: HTMLElement, name: string) => names(sources).some((text) => text.includes(name));

  it.each([["photo"], ["PHOTOSYN"], ["Mitosis"]])("%s finds the source that has that topic", async (text) => {
    const sources = await search(text);
    expect(shows(sources, "Cells.txt")).toBe(true);
    expect(shows(sources, "History.txt")).toBe(false);
    expect(shows(sources, "Plain.txt")).toBe(false);
  });

  it.each([["roman"], ["EMPIRE"]])("%s finds the other source by its topic", async (text) => {
    const sources = await search(text);
    expect(shows(sources, "History.txt")).toBe(true);
    expect(shows(sources, "Cells.txt")).toBe(false);
  });

  it("still matches the file name (must not change)", async () => {
    const sources = await search("plain");
    expect(shows(sources, "Plain.txt")).toBe(true);
    expect(shows(sources, "Cells.txt")).toBe(false);
  });

  it("says no source matches when neither name nor topic matches", async () => {
    const sources = await search("zzz");
    expect(within(sources).getByText("No source matches.")).toBeInTheDocument();
  });
});

describe("24.54 a delete after an upload shows its own status", () => {
  /** An upload that ends with topics (so the status says "Found…"), and a delete the test ends by hand. */
  function topicServer(deleteReply: { status: number; body?: unknown }) {
    let documents = [OLD, summary("other", "Chemistry notes.txt")];
    let endDelete!: () => void;
    const deleteGate = new Promise<void>((resolve) => { endDelete = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
      const route = `${options.method ?? "GET"} ${path}`;
      let reply: { status?: number; body?: unknown } = { status: 404, body: { detail: "Not found" } };
      if (route === "GET /account") reply = { body: ACCOUNT };
      else if (route === "GET /documents") reply = { body: documents };
      else if (route === "GET /chat" || route === "GET /progress") reply = { body: [] };
      else if (route.startsWith("GET /due")) reply = { body: EMPTY_DUE };
      else if (route === "POST /documents") {
        const name = ((options.body as FormData).get("file") as File).name;
        const added = summary(`id-${name}`, name, ["Cells", "Energy"]);
        documents = [...documents, added];
        reply = { body: { document_id: added.document_id, filename: name, chunk_count: 2 } };
      } else if (route.startsWith("DELETE /documents/")) {
        await deleteGate;
        if (deleteReply.status < 300) {
          const id = decodeURIComponent(path.slice("/documents/".length));
          documents = documents.filter((doc) => doc.document_id !== id);
        }
        return new Response(deleteReply.body === undefined ? null : JSON.stringify(deleteReply.body), { status: deleteReply.status });
      }
      return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
    }));
    return { endDelete };
  }

  async function afterUpload() {
    const sources = await panel();
    await within(sources).findByText("Chemistry notes.txt");
    await pick(sources, "Solo.txt");
    await waitForStatus(sources, 'Found 2 topics in "Solo.txt".');
    return sources;
  }

  it("shows Deleting… while the delete runs, instead of the old Found text", async () => {
    const server = topicServer({ status: 204 });
    const sources = await afterUpload();
    await userEvent.click(within(sources).getByRole("button", { name: "Delete Chemistry notes.txt" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Delete source" })).getByRole("button", { name: "Delete" }));
    await waitForStatus(sources, "Deleting…");
    expect(within(sources).queryByText(/Found/)).not.toBeInTheDocument();
    server.endDelete();
    await waitFor(() => expect(within(sources).queryByText("Chemistry notes.txt")).not.toBeInTheDocument());
  });

  it.each([
    ["Source is in use"],
    ["Could not delete the source"],
  ])("shows the server's error (%s) and no Found text when the delete fails", async (detail) => {
    const server = topicServer({ status: 500, body: { detail } });
    const sources = await afterUpload();
    await userEvent.click(within(sources).getByRole("button", { name: "Delete Chemistry notes.txt" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Delete source" })).getByRole("button", { name: "Delete" }));
    await waitForStatus(sources, "Deleting…");
    server.endDelete();
    await waitForStatus(sources, detail);
    expect(within(sources).queryByText(/Found/)).not.toBeInTheDocument();
  });
});
