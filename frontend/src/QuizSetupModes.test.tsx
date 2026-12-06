import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const doc = (id: string, filename: string, topics: string[], chunks = 4) => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10,
  character_count: 10, chunk_count: chunks, topics, has_file: false,
});
const progress = (id: string, covered: number, toReview: number, chunks = 4) => ({
  document_id: id, filename: id, chunk_count: chunks, covered_chunks: covered, coverage: covered / chunks,
  mastery: 0, questions_mastered: 0, questions_to_review: toReview, weak_parts: toReview, topics: [],
});

const NOTES = doc("doc1", "Biology notes.txt", []);
const HISTORY = doc("doc3", "History.pdf", ["Rome", "Greece", "Egypt"]);
const CHEM = doc("doc2", "Chemistry.pdf", ["Acids", "Bases"]);
const ONE_TOPIC = doc("doc4", "Physics.pdf", ["Motion"]);

const MODE_NAMES = ["Whole source", "Not done yet", "Weak spots", "One topic"];

/** A fake server: the calls are recorded. (setup.ts removes it after each test.) */
function fakeServer(documents: unknown[], progressRows: unknown[]) {
  const calls: { route: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ route, body });
    const replies: Record<string, unknown> = {
      "GET /account": ACCOUNT, "GET /documents": documents, "GET /chat": [], "GET /progress": progressRows,
      "POST /quiz": { quiz_id: "quiz-1", questions: [{ question: "Q?", chunk_id: "x:0", document_id: "doc1" }] },
    };
    if (!(route in replies)) return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    return new Response(JSON.stringify(replies[route]), { status: 200 });
  }));
  return calls;
}

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });

/** Opens the quiz dialog over the given sources, with the given progress rows. */
async function openSetup(documents: unknown[], progressRows: unknown[] = []) {
  const calls = fakeServer(documents, progressRows);
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();  // the progress rows arrive after the sources
  const setup = screen.getByRole("dialog", { name: "New practice quiz" });
  return { setup, calls };
}
const quizBodies = (calls: { route: string; body: unknown }[]) =>
  calls.filter((call) => call.route === "POST /quiz").map((call) => call.body as Record<string, unknown>);
const radio = (setup: HTMLElement, name: string) => within(setup).getByRole("radio", { name });
const modeGroup = (setup: HTMLElement) => within(setup).getByRole("group", { name: "Questions about" });
const start = (setup: HTMLElement) => userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
const pickerButton = (setup: HTMLElement, shown: RegExp) => within(setup).getByRole("button", { name: shown });
const topicOptions = () => screen.getAllByRole("option").map((option) => option.textContent);

/** The text of the mode group without the four mode names: what is left is the hint. */
function hintOf(setup: HTMLElement) {
  let text = modeGroup(setup).textContent ?? "";
  for (const name of [...MODE_NAMES, "Questions about"]) text = text.replace(name, "");
  return text.trim();
}
const dialogText = (setup: HTMLElement) => (setup.textContent ?? "").replace(/\s+/g, " ");

describe("23.2 the four modes", () => {
  it("offers exactly four modes, in order, and not New material", async () => {
    const { setup } = await openSetup([HISTORY], [progress("doc3", 2, 1)]);
    const radios = within(modeGroup(setup)).getAllByRole("radio");
    expect(radios).toHaveLength(4);
    radios.forEach((input, i) => expect(input).toHaveAccessibleName(MODE_NAMES[i]));
    expect(within(setup).queryByRole("radio", { name: "New material" })).not.toBeInTheDocument();
    expect(within(setup).queryByRole("radio", { name: "Deep pass" })).not.toBeInTheDocument();
  });

  it.each([["Whole source", "spread"], ["Not done yet", "deep"], ["Weak spots", "weak"], ["One topic", "topic"]])(
    "sends the mode for %s", async (label, mode) => {
      const { setup, calls } = await openSetup([HISTORY], [progress("doc3", 2, 1)]);
      await userEvent.click(radio(setup, label));
      expect(radio(setup, label)).toBeChecked();
      await start(setup);
      await screen.findByRole("main", { name: "Quiz" });
      expect(quizBodies(calls)).toEqual([{
        document_ids: ["doc3"], count: 5, mode, topic: mode === "topic" ? "Rome" : null, depth: "mixed",
      }]);
    });

  it("shows a different, non-empty hint for each mode when it is picked", async () => {
    const { setup } = await openSetup([HISTORY], [progress("doc3", 2, 1)]);
    const hints: string[] = [];
    for (const name of MODE_NAMES) {
      await userEvent.click(radio(setup, name));
      hints.push(hintOf(setup));
    }
    hints.forEach((hint) => expect(hint.length).toBeGreaterThan(0));
    expect(new Set(hints).size).toBe(4);
  });

  it("keeps One topic disabled unless exactly one source with 2+ topics is chosen", async () => {
    const { setup } = await openSetup([NOTES, ONE_TOPIC, HISTORY, CHEM], []);
    expect(radio(setup, "One topic")).toBeDisabled();  // Biology: no topics
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Biology notes.txt" }));
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Physics.pdf" }));
    expect(radio(setup, "One topic")).toBeDisabled();  // one topic
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Physics.pdf" }));
    await userEvent.click(within(setup).getByRole("checkbox", { name: "History.pdf" }));
    expect(radio(setup, "One topic")).toBeEnabled();  // 3 topics
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Chemistry.pdf" }));
    expect(radio(setup, "One topic")).toBeDisabled();  // two sources, each with topics
  });
});

describe("23.3 Weak spots and Not done yet can be disabled", () => {
  const ALL = [HISTORY];  // 4 parts

  it("enables both when a part is not done and a part needs review", async () => {
    const { setup } = await openSetup(ALL, [progress("doc3", 2, 1)]);
    expect(radio(setup, "Weak spots")).toBeEnabled();
    expect(radio(setup, "Not done yet")).toBeEnabled();
  });

  it("disables Weak spots with nothing to review (progress row with 0, and no row)", async () => {
    const withZero = await openSetup(ALL, [progress("doc3", 2, 0)]);
    expect(radio(withZero.setup, "Weak spots")).toBeDisabled();
    expect(radio(withZero.setup, "Not done yet")).toBeEnabled();
    expect(radio(withZero.setup, "Whole source")).toBeEnabled();
    expect(radio(withZero.setup, "Whole source")).toBeChecked();
    cleanupDialog();
    const noRow = await openSetup(ALL, [progress("other", 1, 3)]);
    expect(radio(noRow.setup, "Weak spots")).toBeDisabled();
    expect(radio(noRow.setup, "Not done yet")).toBeEnabled();  // no row: nothing covered yet
  });

  it("disables Not done yet when every part is covered, but not one part short", async () => {
    const full = await openSetup(ALL, [progress("doc3", 4, 1)]);
    expect(radio(full.setup, "Not done yet")).toBeDisabled();
    expect(radio(full.setup, "Weak spots")).toBeEnabled();
    cleanupDialog();
    const almost = await openSetup(ALL, [progress("doc3", 3, 1)]);
    expect(radio(almost.setup, "Not done yet")).toBeEnabled();
    cleanupDialog();
    const over = await openSetup(ALL, [progress("doc3", 5, 1)]);  // more than all: still covered
    expect(radio(over.setup, "Not done yet")).toBeDisabled();
  });

  it("disables both when everything is covered and nothing needs review", async () => {
    const { setup } = await openSetup(ALL, [progress("doc3", 4, 0)]);
    expect(radio(setup, "Weak spots")).toBeDisabled();
    expect(radio(setup, "Not done yet")).toBeDisabled();
    expect(radio(setup, "Whole source")).toBeEnabled();
    expect(radio(setup, "One topic")).toBeEnabled();
  });

  it("looks at all chosen sources: one fit is enough", async () => {
    // Biology: all 4 parts covered, nothing to review. History: 1 of 4 covered, 2 to review.
    const rows = [progress("doc1", 4, 0), progress("doc3", 1, 2)];
    const { setup } = await openSetup([NOTES, HISTORY], rows);
    expect(radio(setup, "Weak spots")).toBeDisabled();  // Biology only (first source)
    expect(radio(setup, "Not done yet")).toBeDisabled();
    await userEvent.click(within(setup).getByRole("checkbox", { name: "History.pdf" }));
    expect(radio(setup, "Weak spots")).toBeEnabled();  // both chosen
    expect(radio(setup, "Not done yet")).toBeEnabled();
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Biology notes.txt" }));
    expect(radio(setup, "Weak spots")).toBeEnabled();  // History only
    expect(radio(setup, "Not done yet")).toBeEnabled();
  });

  it("treats a chosen source with no progress row as not done yet", async () => {
    const rows = [progress("doc1", 4, 1)];  // Biology covered, with review. History: no row.
    const { setup } = await openSetup([NOTES, HISTORY], rows);
    expect(radio(setup, "Not done yet")).toBeDisabled();  // Biology only
    await userEvent.click(within(setup).getByRole("checkbox", { name: "History.pdf" }));
    expect(radio(setup, "Not done yet")).toBeEnabled();
    expect(radio(setup, "Weak spots")).toBeEnabled();
  });

  it("does not select a disabled mode when it is clicked", async () => {
    const { setup, calls } = await openSetup(ALL, [progress("doc3", 4, 0)]);
    await userEvent.click(radio(setup, "Weak spots"));
    await userEvent.click(radio(setup, "Not done yet"));
    expect(radio(setup, "Whole source")).toBeChecked();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "spread", topic: null });
  });

  it("shows a reason in the dialog for each disabled mode", async () => {
    const base = dialogText((await openSetup(ALL, [progress("doc3", 2, 1)])).setup);
    cleanupDialog();
    const noWeak = dialogText((await openSetup(ALL, [progress("doc3", 2, 0)])).setup);
    cleanupDialog();
    const noDeep = dialogText((await openSetup(ALL, [progress("doc3", 4, 1)])).setup);
    cleanupDialog();
    const neither = dialogText((await openSetup(ALL, [progress("doc3", 4, 0)])).setup);
    expect(noWeak.length).toBeGreaterThan(base.length);
    expect(noWeak.toLowerCase()).toContain("wrong");
    expect(noDeep.length).toBeGreaterThan(base.length);
    expect(neither.length).toBeGreaterThan(noWeak.length);
    expect(neither.length).toBeGreaterThan(noDeep.length);
    expect(noDeep).not.toEqual(noWeak);  // two different reasons
  });

  it("falls back to Whole source when the picked mode becomes disabled", async () => {
    // History: 1 of 4 covered, 2 to review. Chemistry: all 4 covered, nothing to review.
    const rows = [progress("doc3", 1, 2), progress("doc2", 4, 0)];
    for (const mode of ["Weak spots", "Not done yet"]) {
      const { setup, calls } = await openSetup([HISTORY, CHEM], rows);
      await userEvent.click(radio(setup, mode));
      expect(radio(setup, mode)).toBeChecked();
      await userEvent.click(within(setup).getByRole("checkbox", { name: "Chemistry.pdf" }));
      expect(radio(setup, mode)).toBeChecked();  // History is still chosen: still allowed
      await userEvent.click(within(setup).getByRole("checkbox", { name: "History.pdf" }));  // only Chemistry
      expect(radio(setup, mode)).toBeDisabled();
      expect(radio(setup, "Whole source")).toBeChecked();
      await start(setup);
      await screen.findByRole("main", { name: "Quiz" });
      expect(quizBodies(calls)).toEqual([{ document_ids: ["doc2"], count: 5, mode: "spread", topic: null, depth: "mixed" }]);
      cleanupDialog();
    }
  });
});

describe("23.1 the topic picker", () => {
  async function openTopics() {
    const opened = await openSetup([HISTORY, CHEM], []);
    await userEvent.click(radio(opened.setup, "One topic"));
    return opened;
  }

  it("is a styled button and list, not a native select", async () => {
    const { setup } = await openTopics();
    expect(setup.querySelector("select")).toBeNull();
    expect(within(setup).queryByRole("combobox")).not.toBeInTheDocument();
    expect(pickerButton(setup, /Rome/)).toBeInTheDocument();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();  // closed at first
  });

  it("is not shown when the mode is not One topic", async () => {
    const { setup } = await openSetup([HISTORY], []);
    expect(within(setup).queryByRole("button", { name: /Rome/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("opens a listbox with one option per topic and marks the chosen one", async () => {
    const { setup } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    const list = screen.getByRole("listbox");
    expect(topicOptions()).toEqual(["Rome", "Greece", "Egypt"]);
    expect(within(list).getAllByRole("option").map((option) => option.getAttribute("aria-selected"))).toEqual(["true", "false", "false"]);
  });

  it("picks a topic by click, closes the list, and keeps the dialog open", async () => {
    const { setup, calls } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.click(screen.getByRole("option", { name: "Greece" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(pickerButton(setup, /Greece/)).toBeInTheDocument();
    expect(setup).toHaveAttribute("open");
    await userEvent.click(pickerButton(setup, /Greece/));  // open again: the new topic is marked
    expect(screen.getAllByRole("option").map((option) => option.getAttribute("aria-selected"))).toEqual(["false", "true", "false"]);
    await userEvent.click(screen.getByRole("option", { name: "Egypt" }));
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)).toEqual([{ document_ids: ["doc3"], count: 5, mode: "topic", topic: "Egypt", depth: "mixed" }]);
  });

  it("sends the first topic when none was picked", async () => {
    const { setup, calls } = await openTopics();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "topic", topic: "Rome" });
  });

  it("opens with Enter on the focused button", async () => {
    const { setup } = await openTopics();
    pickerButton(setup, /Rome/).focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("listbox")).toBeInTheDocument();
  });

  it("moves with Arrow Down and Arrow Up and picks with Enter", async () => {
    const { setup, calls } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowUp}{Enter}");  // Rome -> Greece -> Egypt -> Greece
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(pickerButton(setup, /Greece/)).toBeInTheDocument();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "topic", topic: "Greece" });
  });

  it("picks with Space", async () => {
    const { setup, calls } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.keyboard("{ArrowDown}{ArrowDown} ");  // Rome -> Greece -> Egypt
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "topic", topic: "Egypt" });
  });

  it("closes the list on Escape without closing the dialog or changing the topic", async () => {
    const { setup, calls } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.keyboard("{ArrowDown}{Escape}");  // moved to Greece, but not picked
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(setup).toHaveAttribute("open");
    expect(screen.getByRole("dialog", { name: "New practice quiz" })).toBeInTheDocument();
    expect(pickerButton(setup, /Rome/)).toBeInTheDocument();
    await start(setup);
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizBodies(calls)[0]).toMatchObject({ mode: "topic", topic: "Rome" });
  });

  it("stops the Escape key from reaching the dialog while the list is open", async () => {
    const { setup } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    // A real browser closes a modal dialog on Escape unless the key press is cancelled.
    const notCancelled = fireEvent.keyDown(document.activeElement ?? setup, { key: "Escape" });
    expect(notCancelled).toBe(false);
  });

  it("shows the topics of the newly chosen source", async () => {
    const { setup } = await openTopics();
    await userEvent.click(pickerButton(setup, /Rome/));
    await userEvent.click(screen.getByRole("option", { name: "Egypt" }));
    await userEvent.click(within(setup).getByRole("checkbox", { name: "Chemistry.pdf" }));
    await userEvent.click(within(setup).getByRole("checkbox", { name: "History.pdf" }));  // only Chemistry
    expect(radio(setup, "One topic")).toBeChecked();
    await userEvent.click(pickerButton(setup, /Acids/));
    expect(topicOptions()).toEqual(["Acids", "Bases"]);
    expect(screen.getAllByRole("option").map((option) => option.getAttribute("aria-selected"))).toEqual(["true", "false"]);
  });
});

/** Removes the drawn page, so a second page can be drawn in the same test. */
const cleanupDialog = () => cleanup();
