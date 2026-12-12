import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 24.54 the sources panel has one status line for adding (files or a link) and one for deleting.
// Both show when both have a message. The tests ask only whether a text is in the panel,
// not how many status elements there are or in which order.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 2, max_sources: 25,
};
const EMPTY_DUE = { items: [], due_count: 0, next_due_at: null };

type Summary = {
  document_id: string; filename: string | null; content_type: string | null; size_bytes: number;
  character_count: number; chunk_count: number; topics: string[]; has_file: boolean;
};
const summary = (id: string, filename: string): Summary => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: 2, topics: [], has_file: false,
});
const BIO = summary("bio", "Biology notes.txt");
const CHEM = summary("chem", "Chemistry notes.txt");

type Failure = { status: number; detail: string };

/**
 * A fake server. Each upload and each delete waits until the test ends it by hand
 * (`finish(file)` and `endDelete(id)`), so the test decides the order of events.
 * `uploadFailures` maps a file name, `deleteFailures` maps a source id, to the error the server gives.
 */
function fakeServer(options: { uploadFailures?: Record<string, Failure>; deleteFailures?: Record<string, Failure> } = {}) {
  let documents = [BIO, CHEM];
  const uploads = new Map<string, () => void>();
  const deletes = new Map<string, () => void>();
  const deleted: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit = {}) => {
    const route = `${init.method ?? "GET"} ${path}`;
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
    if (route === "GET /account") return json(ACCOUNT);
    if (route === "GET /documents") return json(documents);
    if (route === "GET /chat" || route === "GET /progress" || route === "GET /modules") return json([]);
    if (route.startsWith("GET /due")) return json(EMPTY_DUE);
    if (route === "POST /documents") {
      const name = ((init.body as FormData).get("file") as File).name;
      await new Promise<void>((resolve) => uploads.set(name, resolve));
      const failure = options.uploadFailures?.[name];
      if (failure) return json({ detail: failure.detail }, failure.status);
      const added = summary(`id-${name}`, name);
      documents = [...documents, added];
      return json({ document_id: added.document_id, filename: name, chunk_count: 2 });
    }
    if (route.startsWith("DELETE /documents/")) {
      const id = decodeURIComponent(path.slice("/documents/".length));
      deleted.push(id);
      await new Promise<void>((resolve) => deletes.set(id, resolve));
      const failure = options.deleteFailures?.[id];
      if (failure) return json({ detail: failure.detail }, failure.status);
      documents = documents.filter((doc) => doc.document_id !== id);
      return new Response(null, { status: 204 });
    }
    return json({ detail: "Not found" }, 404);
  }));
  return {
    deleted,
    async finish(name: string) {
      await waitFor(() => expect(uploads.has(name)).toBe(true));
      uploads.get(name)!();
      uploads.delete(name);
    },
    async endDelete(id: string) {
      await waitFor(() => expect(deletes.has(id)).toBe(true));
      deletes.get(id)!();
      deletes.delete(id);
    },
  };
}

const file = (name: string) => new File(["hello"], name, { type: "text/plain" });
async function panel() {
  render(<App />);
  const sources = await screen.findByRole("complementary", { name: "Knowledge base" });
  await within(sources).findByText("Chemistry notes.txt");
  return sources;
}
const pick = (sources: HTMLElement, ...names: string[]) =>
  userEvent.upload(sources.querySelector('input[type="file"]') as HTMLInputElement, names.map(file));
const remove = async (sources: HTMLElement, name: string) => {
  await userEvent.click(within(sources).getByRole("button", { name: `Delete ${name}` }));
  await userEvent.click(within(await screen.findByRole("dialog", { name: "Delete source" })).getByRole("button", { name: "Delete" }));
};
const adding = (place: number, total: number, name: string) => `Adding ${place} of ${total}: "${name}"`;

/** Waits until the text is in the panel. */
const shows = (sources: HTMLElement, text: string) => waitFor(() => expect(within(sources).queryByText(text)).toBeInTheDocument());
/** Waits until the text is not in the panel. */
const goes = (sources: HTMLElement, text: string) => waitFor(() => expect(within(sources).queryByText(text)).not.toBeInTheDocument());
const settle = () => new Promise((resolve) => setTimeout(resolve, 60));

describe("24.54 a delete and an upload show both their status lines", () => {
  it.each([
    ["Source is in use"],
    ["Could not delete the source"],
  ])("a delete that fails during an upload shows its error (%s) next to the upload line, and the error stays after the uploads end", async (detail) => {
    const server = fakeServer({ deleteFailures: { bio: { status: 500, detail } } });
    const sources = await panel();
    await pick(sources, "a.txt", "b.txt");
    await shows(sources, adding(1, 2, "a.txt"));

    await remove(sources, "Biology notes.txt");
    await shows(sources, "Deleting…");
    expect(within(sources).queryByText(adding(1, 2, "a.txt"))).toBeInTheDocument();

    await server.finish("a.txt");
    await shows(sources, adding(2, 2, "b.txt"));
    expect(within(sources).queryByText("Deleting…")).toBeInTheDocument();  // a progress message of the upload removes nothing

    await server.endDelete("bio");
    await shows(sources, detail);
    expect(within(sources).queryByText("Deleting…")).not.toBeInTheDocument();
    expect(within(sources).queryByText(adding(2, 2, "b.txt"))).toBeInTheDocument();

    await server.finish("b.txt");
    await within(sources).findByText("b.txt");
    await goes(sources, adding(2, 2, "b.txt"));
    await settle();
    expect(within(sources).queryByText(detail)).toBeInTheDocument();
  });

  it("a delete error that is already shown stays when the next file of the queue starts", async () => {
    const server = fakeServer({ deleteFailures: { chem: { status: 500, detail: "Source is in use" } } });
    const sources = await panel();
    await pick(sources, "x.txt", "y.txt", "z.txt");
    await shows(sources, adding(1, 3, "x.txt"));
    await remove(sources, "Chemistry notes.txt");
    await server.endDelete("chem");
    await shows(sources, "Source is in use");

    await server.finish("x.txt");
    await shows(sources, adding(2, 3, "y.txt"));
    expect(within(sources).queryByText("Source is in use")).toBeInTheDocument();
    await server.finish("y.txt");
    await shows(sources, adding(3, 3, "z.txt"));
    expect(within(sources).queryByText("Source is in use")).toBeInTheDocument();
    await server.finish("z.txt");
  });

  it("files picked while a delete runs show next to Deleting…, and the delete error shows when it fails", async () => {
    const server = fakeServer({ deleteFailures: { bio: { status: 500, detail: "Source is in use" } } });
    const sources = await panel();
    await remove(sources, "Biology notes.txt");
    await shows(sources, "Deleting…");

    await pick(sources, "a.txt", "b.txt");
    await shows(sources, adding(1, 2, "a.txt"));
    expect(within(sources).queryByText("Deleting…")).toBeInTheDocument();

    await server.endDelete("bio");
    await shows(sources, "Source is in use");
    expect(within(sources).queryByText(adding(1, 2, "a.txt"))).toBeInTheDocument();

    await server.finish("a.txt");
    await server.finish("b.txt");
    await within(sources).findByText("b.txt");
    expect(within(sources).queryByText("Source is in use")).toBeInTheDocument();
  });

  it("a different batch and a different source give the same result", async () => {
    const server = fakeServer({ deleteFailures: { chem: { status: 500, detail: "Could not delete the source" } } });
    const sources = await panel();
    await remove(sources, "Chemistry notes.txt");
    await shows(sources, "Deleting…");
    await pick(sources, "one.txt", "two.txt", "three.txt");
    await shows(sources, adding(1, 3, "one.txt"));
    expect(within(sources).queryByText("Deleting…")).toBeInTheDocument();
    await server.endDelete("chem");
    await shows(sources, "Could not delete the source");
    expect(within(sources).queryByText(adding(1, 3, "one.txt"))).toBeInTheDocument();
    await server.finish("one.txt");
    await shows(sources, adding(2, 3, "two.txt"));
    expect(within(sources).queryByText("Could not delete the source")).toBeInTheDocument();
    await server.finish("two.txt");
    await server.finish("three.txt");
  });

  it.each([
    ["Biology notes.txt", "bio"],
    ["Chemistry notes.txt", "chem"],
  ])("a delete that succeeds (%s) while files upload leaves the upload line visible the whole time", async (name, id) => {
    const server = fakeServer();
    const sources = await panel();
    await pick(sources, "a.txt", "b.txt");
    await shows(sources, adding(1, 2, "a.txt"));

    await remove(sources, name);
    await shows(sources, "Deleting…");
    expect(within(sources).queryByText(adding(1, 2, "a.txt"))).toBeInTheDocument();

    await server.endDelete(id);
    await goes(sources, name);
    expect(within(sources).queryByText("Deleting…")).not.toBeInTheDocument();
    expect(within(sources).queryByText(adding(1, 2, "a.txt"))).toBeInTheDocument();

    await server.finish("a.txt");
    await shows(sources, adding(2, 2, "b.txt"));
    await server.finish("b.txt");
    await within(sources).findByText("b.txt");
  });
});

describe("24.54 a new action removes the finished message of the other line", () => {
  // These rules held before the change too: they guard behaviour that must not change.
  async function afterDeleteError(detail: string) {
    const server = fakeServer({ deleteFailures: { bio: { status: 500, detail } } });
    const sources = await panel();
    await remove(sources, "Biology notes.txt");
    await server.endDelete("bio");
    await shows(sources, detail);
    return { server, sources };
  }

  it.each([
    ["Source is in use"],
    ["Could not delete the source"],
  ])("files picked after a finished delete error (%s) remove that error", async (detail) => {
    const { server, sources } = await afterDeleteError(detail);
    await pick(sources, "a.txt", "b.txt");
    await shows(sources, adding(1, 2, "a.txt"));
    expect(within(sources).queryByText(detail)).not.toBeInTheDocument();
    await server.finish("a.txt");
    await server.finish("b.txt");
    await within(sources).findByText("b.txt");
  });

  it("another delete after a finished delete error removes that error", async () => {
    const { server, sources } = await afterDeleteError("Source is in use");
    await remove(sources, "Chemistry notes.txt");
    await shows(sources, "Deleting…");
    expect(within(sources).queryByText("Source is in use")).not.toBeInTheDocument();
    await server.endDelete("chem");
    await goes(sources, "Chemistry notes.txt");
    expect(within(sources).queryByText("Source is in use")).not.toBeInTheDocument();
  });

  it("a delete after a finished upload error removes that error", async () => {
    const server = fakeServer({ uploadFailures: { "bad.txt": { status: 400, detail: "Could not read that source." } } });
    const sources = await panel();
    await pick(sources, "bad.txt");
    await server.finish("bad.txt");
    await shows(sources, "Could not read that source.");
    await remove(sources, "Biology notes.txt");
    await shows(sources, "Deleting…");
    expect(within(sources).queryByText("Could not read that source.")).not.toBeInTheDocument();
    await server.endDelete("bio");
    await goes(sources, "Biology notes.txt");
  });
});
