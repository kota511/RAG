import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

// 24.37 Previous and Skip; 24.38 Ctrl+Enter sends; 24.41 search box in the topic list.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const doc = (id: string, filename: string, topics: string[]) => ({
  document_id: id, filename, content_type: "text/plain", size_bytes: 10, character_count: 10, chunk_count: 4, topics, has_file: false,
});
const NOTES = doc("doc1", "Biology notes.txt", []);
const CHUNK = { document_id: "doc1", chunk_id: "doc1:0", chunk_index: 0, text: "Some passage text.", page: null, topic: null };
const QUESTIONS = ["Q one?", "Q two?", "Q three?"].map((text) => ({
  question: text, chunk_id: "doc1:0", document_id: "doc1", quote: null, key_points: ["a point"], page: null, topic: null,
}));
const reviewItem = {
  question: "Why does salt dissolve?", chunk_id: "doc1:0", document_id: "doc1", score: 0, answer: "OLD", feedback: "",
  missing_points: [], attempted_at: "2026-11-28T14:45:00Z", attempt_count: 1, quote: null, key_points: [],
};

type Call = { route: string; body: any };
type Reply = { status?: number; body?: unknown };

/** A fake server. Routes match on method and path only. */
function fakeServer(documents: unknown[] = [NOTES], routes: Record<string, Reply> = {}) {
  const calls: Call[] = [];
  const all: Record<string, Reply> = {
    "GET /account": { body: ACCOUNT }, "GET /documents": { body: documents }, "GET /chat": { body: [] },
    "GET /progress": { body: [] }, "GET /chunks/doc1:0": { body: CHUNK },
    "GET /due": { body: { items: [reviewItem], due_count: 1, next_due_at: null } },
    "POST /quiz": { body: { quiz_id: "qz1", questions: QUESTIONS } },
    "POST /quiz/grade": { body: { score: 2, feedback: "GRADE-FEEDBACK", missing_points: [] } },
    ...routes,
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const [path] = url.split("?");
    const route = `${options.method ?? "GET"} ${decodeURIComponent(path)}`;
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ route, body });
    const reply = all[route] ?? { status: 404, body: { detail: "Not found" } };
    return new Response(JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

beforeEach(() => window.history.replaceState(null, "", "/"));
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 40)); });
const grades = (calls: Call[]) => calls.filter((call) => call.route === "POST /quiz/grade");
const quizPosts = (calls: Call[]) => calls.filter((call) => call.route === "POST /quiz");
const answerBox = () => screen.getByRole("textbox", { name: /Your answer/ });
const heading = (name: string) => screen.findByRole("heading", { name });
const noHeading = (name: string) => expect(screen.queryByRole("heading", { name })).not.toBeInTheDocument();

async function openSetup() {
  await userEvent.click(await screen.findByRole("button", { name: "Practice quiz" }));
  await settle();
  return screen.getByRole("dialog", { name: "New practice quiz" });
}
async function startQuiz() {
  const setup = await openSetup();
  await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
  await screen.findByRole("main", { name: "Quiz" });
  await heading("Q one?");
}
/** Types an answer and checks it. */
async function answer(text: string) {
  await userEvent.type(answerBox(), text);
  await userEvent.click(screen.getByRole("button", { name: "Check answer" }));
  await screen.findByRole("region", { name: "Grade" });
}
/** After a grade the page puts the focus on its "go on" button: click that one. */
async function goOn() {
  await waitFor(() => expect(document.activeElement).toBeInstanceOf(HTMLButtonElement));
  await userEvent.click(document.activeElement as HTMLElement);
}
const skip = () => userEvent.click(screen.getByRole("button", { name: "Skip" }));

describe("24.37 Previous", () => {
  it("shows the question before, with its answer and grade, and it cannot be changed", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await answer("ONE-ANSWER");
    await goOn();
    await heading("Q two?");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Q one?");
    noHeading("Q two?");
    expect(answerBox()).toHaveValue("ONE-ANSWER");
    expect(answerBox()).toHaveAttribute("readonly");
    expect(within(screen.getByRole("region", { name: "Grade" })).getByText("Correct")).toBeInTheDocument();
    expect(screen.getByText("GRADE-FEEDBACK")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check answer" })).not.toBeInTheDocument();
    await userEvent.type(answerBox(), "CHANGED");
    expect(answerBox()).toHaveValue("ONE-ANSWER");
    expect(grades(calls)).toHaveLength(1);
  });

  it("goes one question back each time it is used", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await answer("A-ONE");
    await goOn();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Q three?");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Q two?");
    expect(answerBox()).toHaveValue("A-TWO");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Q one?");
    expect(answerBox()).toHaveValue("A-ONE");
  });
});

describe("24.37 Skip", () => {
  it("goes on to the next question with no grade", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await skip();
    await heading("Q two?");
    noHeading("Q one?");
    expect(grades(calls)).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Grade" })).not.toBeInTheDocument();
    expect(answerBox()).toHaveValue("");
  });

  it("asks a skipped first question again after the last one, before the summary", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await skip();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Q three?");
    await answer("A-THREE");
    await goOn();
    await heading("Q one?");  // back to the skipped one, not the summary
    noHeading("Quiz finished");
    expect(answerBox()).toHaveValue("");
    await answer("A-ONE");
    await goOn();
    await heading("Quiz finished");
    expect(grades(calls).map((call) => call.body.question)).toEqual(["Q two?", "Q three?", "Q one?"]);
    expect(screen.getByText("Your answer: A-ONE")).toBeInTheDocument();
    expect(screen.getByText("Your answer: A-TWO")).toBeInTheDocument();
  });

  it("asks a skipped middle question again, and only that one", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await answer("A-ONE");
    await goOn();
    await heading("Q two?");
    await skip();
    await heading("Q three?");
    await answer("A-THREE");
    await goOn();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Quiz finished");
    expect(grades(calls).map((call) => call.body.question)).toEqual(["Q one?", "Q three?", "Q two?"]);
  });

  it("asks the skipped questions again in turn when every question was skipped", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await skip();
    await heading("Q two?");
    await skip();
    await heading("Q three?");
    await skip();
    await heading("Q one?");
    noHeading("Quiz finished");
    expect(grades(calls)).toHaveLength(0);
    await answer("A-ONE");
    await goOn();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Q three?");
    await answer("A-THREE");
    await goOn();
    await heading("Quiz finished");
    expect(screen.getByText("Quiz finished: 3 correct, 0 partly right, 0 wrong.")).toBeInTheDocument();
  });

  it("does not skip a question that was answered (no extra round)", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    for (const [i, text] of ["A1", "A2", "A3"].entries()) {
      await heading(QUESTIONS[i].question);
      await answer(text);
      await goOn();
    }
    await heading("Quiz finished");
  });
});

describe("24.38 Ctrl+Enter sends the answer", () => {
  it.each([["Ctrl", "{Control>}{Enter}{/Control}"], ["Cmd", "{Meta>}{Enter}{/Meta}"]])(
    "%s+Enter sends the typed answer", async (_name, keys) => {
      const calls = fakeServer();
      render(<App />);
      await startQuiz();
      await userEvent.type(answerBox(), "typed answer");
      await userEvent.keyboard(keys);
      await screen.findByRole("region", { name: "Grade" });
      expect(grades(calls)).toHaveLength(1);
      expect(grades(calls)[0].body).toMatchObject({ answer: "typed answer", question: "Q one?", quiz_id: "qz1" });
      expect(answerBox()).toHaveValue("typed answer");  // no stray new line
    });

  it("Enter alone makes a new line and sends nothing", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "line one{Enter}line two");
    await settle();
    expect(answerBox()).toHaveValue("line one\nline two");
    expect(grades(calls)).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Grade" })).not.toBeInTheDocument();
  });

  it("Shift+Enter alone does not send", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "text");
    await userEvent.keyboard("{Shift>}{Enter}{/Shift}");
    await settle();
    expect(grades(calls)).toHaveLength(0);
  });

  it("sends nothing for an empty answer", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    answerBox().focus();
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await settle();
    expect(grades(calls)).toHaveLength(0);
  });

  it("does not send a second time once the answer is graded", async () => {
    const calls = fakeServer();
    render(<App />);
    await startQuiz();
    await userEvent.type(answerBox(), "once");
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await screen.findByRole("region", { name: "Grade" });
    answerBox().focus();
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await settle();
    expect(grades(calls)).toHaveLength(1);
  });

  it("works in a Review answer box too", async () => {
    const calls = fakeServer();
    render(<App />);
    await userEvent.click(within(await screen.findByRole("navigation", { name: "Main" })).getByRole("button", { name: /^Review/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Answer again" }));
    await userEvent.type(answerBox(), "review answer");
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    await screen.findByRole("region", { name: "Grade" });
    expect(grades(calls)).toHaveLength(1);
    expect(grades(calls)[0].body.answer).toBe("review answer");
  });
});

describe("24.41 the topic list has a search box when a source has more than 8 topics", () => {
  const TOPICS = ["Roman Republic", "Roman Empire", "Greek Myths", "Egyptian Gods", "Byzantine Trade",
    "Viking Raids", "Ottoman Rise", "Chinese Dynasties", "Aztec Farming"];
  const NINE = doc("doc9", "World history.pdf", TOPICS);
  const EIGHT = doc("doc8", "Short history.pdf", TOPICS.slice(0, 8));

  async function openPicker(documents: unknown[], firstTopic = TOPICS[0]) {
    const calls = fakeServer(documents);
    render(<App />);
    const setup = await openSetup();
    await userEvent.click(within(setup).getByRole("radio", { name: "One topic" }));
    await userEvent.click(within(setup).getByRole("button", { name: firstTopic }));
    return { setup, calls };
  }
  const searchBox = (setup: HTMLElement) =>
    within(setup).queryByRole("searchbox") ?? within(setup).queryByRole("textbox");
  const options = () => screen.queryAllByRole("option").map((option) => option.textContent);
  const search = async (setup: HTMLElement, text: string) => {
    const box = searchBox(setup);
    if (!box) throw new Error("The topic list has no search box");
    await userEvent.type(box, text);
  };

  it("shows no search box at 8 topics (all 8 listed)", async () => {
    const { setup } = await openPicker([EIGHT]);
    expect(options()).toHaveLength(8);
    expect(searchBox(setup)).toBeNull();
  });

  it("shows a search box at 9 topics (all 9 listed)", async () => {
    const { setup } = await openPicker([NINE]);
    expect(options()).toHaveLength(9);
    expect(searchBox(setup)).not.toBeNull();
  });

  it("has a search box for a source with many more topics", async () => {
    const many = doc("docm", "Big book.pdf", Array.from({ length: 30 }, (_, i) => `Chapter ${i + 1}`));
    const { setup } = await openPicker([many], "Chapter 1");
    expect(searchBox(setup)).not.toBeNull();
    expect(options()).toHaveLength(30);
  });

  it.each([
    ["ing", ["Viking Raids", "Aztec Farming"]],
    ["ROMAN", ["Roman Republic", "Roman Empire"]],
    ["ptian", ["Egyptian Gods"]],
  ])("typing %j filters the options (any case, any part of the title)", async (text, expected) => {
    const { setup } = await openPicker([NINE]);
    await search(setup, text);
    expect(options()).toEqual(expected);
  });

  it("shows all topics again when the search is cleared", async () => {
    const { setup } = await openPicker([NINE]);
    await search(setup, "viking");
    expect(options()).toEqual(["Viking Raids"]);
    await userEvent.clear(searchBox(setup)!);
    expect(options()).toEqual(TOPICS);
  });

  it.each(["zzz", "romanx"])("shows 'No topic matches.' and no option for %s", async (text) => {
    const { setup } = await openPicker([NINE]);
    await search(setup, text);
    expect(screen.getByText("No topic matches.")).toBeInTheDocument();
    expect(options()).toEqual([]);
  });

  it("does not show 'No topic matches.' while something matches", async () => {
    const { setup } = await openPicker([NINE]);
    expect(screen.queryByText("No topic matches.")).not.toBeInTheDocument();
    await search(setup, "viking");
    expect(screen.queryByText("No topic matches.")).not.toBeInTheDocument();
  });

  it("a click on a filtered option picks it and the quiz asks for that topic", async () => {
    const { setup, calls } = await openPicker([NINE]);
    await search(setup, "ing");
    await userEvent.click(screen.getByRole("option", { name: "Aztec Farming" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(within(setup).getByRole("button", { name: "Aztec Farming" })).toBeInTheDocument();
    await userEvent.click(within(setup).getByRole("button", { name: "Start quiz" }));
    await screen.findByRole("main", { name: "Quiz" });
    expect(quizPosts(calls)[0].body).toMatchObject({ mode: "topic", topic: "Aztec Farming" });
  });

  it("the keys still work on the filtered list: ArrowDown then Enter picks the second match", async () => {
    const { setup, calls } = await openPicker([NINE]);
    await search(setup, "ing");
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(within(setup).getByRole("button", { name: "Aztec Farming" })).toBeInTheDocument();
    expect(quizPosts(calls)).toHaveLength(0);  // Enter in the search box does not start the quiz
    expect(setup).toHaveAttribute("open");
  });

  it("ArrowDown then ArrowUp then Enter picks the first match", async () => {
    const { setup } = await openPicker([NINE]);
    await search(setup, "ing");
    await userEvent.keyboard("{ArrowDown}{ArrowUp}{Enter}");
    expect(within(setup).getByRole("button", { name: "Viking Raids" })).toBeInTheDocument();
  });

  it("Enter alone picks the first match of the filtered list", async () => {
    const { setup, calls } = await openPicker([NINE]);
    await search(setup, "aztec");
    await userEvent.keyboard("{Enter}");
    expect(within(setup).getByRole("button", { name: "Aztec Farming" })).toBeInTheDocument();
    expect(quizPosts(calls)).toHaveLength(0);
  });

  it("Enter with no match picks nothing and does not start the quiz", async () => {
    const { setup, calls } = await openPicker([NINE]);
    await search(setup, "zzz");
    await userEvent.keyboard("{Enter}");
    await settle();
    expect(quizPosts(calls)).toHaveLength(0);
    expect(within(setup).getByRole("button", { name: "Roman Republic" })).toBeInTheDocument();
    expect(setup).toHaveAttribute("open");
  });

  it("Escape in the search box closes the list and keeps the dialog open", async () => {
    const { setup } = await openPicker([NINE]);
    await search(setup, "ing");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(setup).toHaveAttribute("open");
    expect(within(setup).getByRole("button", { name: "Roman Republic" })).toBeInTheDocument();
  });
});

describe("24.55 Previous shows no Try again; Skip needs another open question", () => {
  const tryAgain = () => screen.queryByRole("button", { name: "Try again" });
  const skipButton = () => screen.queryByRole("button", { name: "Skip" });
  /** "No usable Skip": the button is absent or disabled. */
  const skipUsable = () => { const button = skipButton(); return !!button && !(button as HTMLButtonElement).disabled; };

  it("a question that was just graded keeps its Try again button (guard)", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await answer("ONE-ANSWER");
    expect(tryAgain()).not.toBeNull();
  });

  it("a graded question shown again with Previous has its answer and grade and no Try again", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await answer("ONE-ANSWER");
    await goOn();
    await heading("Q two?");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Q one?");
    expect(answerBox()).toHaveValue("ONE-ANSWER");
    expect(within(screen.getByRole("region", { name: "Grade" })).getByText("Correct")).toBeInTheDocument();
    expect(tryAgain()).toBeNull();
  });

  it("also two steps back with Previous: neither question has Try again", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await answer("A-ONE");
    await goOn();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Q three?");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Q two?");
    expect(tryAgain()).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    await heading("Q one?");
    expect(tryAgain()).toBeNull();
  });

  it("on the last open question there is no usable Skip, and the typed text stays", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await answer("A-ONE");
    await goOn();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Q three?");
    await userEvent.type(answerBox(), "TYPED-TEXT");
    expect(skipUsable()).toBe(false);
    if (skipButton()) await userEvent.click(skipButton()!);
    await heading("Q three?");
    expect(answerBox()).toHaveValue("TYPED-TEXT");
  });

  it("a skipped question that comes back as the last open one has no usable Skip either", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await skip();
    await heading("Q two?");
    await answer("A-TWO");
    await goOn();
    await heading("Q three?");
    await answer("A-THREE");
    await goOn();
    await heading("Q one?");
    await userEvent.type(answerBox(), "TYPED-TEXT");
    expect(skipUsable()).toBe(false);
    expect(answerBox()).toHaveValue("TYPED-TEXT");
  });

  it("Skip works while another question is still open (guard)", async () => {
    fakeServer();
    render(<App />);
    await startQuiz();
    await answer("A-ONE");
    await goOn();
    await heading("Q two?");
    expect(skipUsable()).toBe(true);
    await skip();
    await heading("Q three?");
    expect(skipUsable()).toBe(true);
  });
});

