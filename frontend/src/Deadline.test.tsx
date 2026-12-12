import { render, screen, waitFor, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { deadlineText } from "./format";

// 27.14 to 27.16: the module deadline, with days left, in the Modules dialog, the Review tab and the picker.
// Only the Date clock is faked, so timers and waitFor keep working.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 0, max_sources: 25,
};
type Mod = { module_id: string; name: string; exam_date: string | null };
const BIO: Mod = { module_id: "m-bio", name: "Bio303", exam_date: null };
const CHEM: Mod = { module_id: "m-chem", name: "Chem101", exam_date: "2027-01-15" };
const HIST: Mod = { module_id: "m-hist", name: "Hist202", exam_date: "2026-12-30" };
const GEO: Mod = { module_id: "m-geo", name: "Geo404", exam_date: "2027-01-05" };
const OLD: Mod = { module_id: "m-old", name: "Old001", exam_date: "2027-01-01" };
const KEY = "shu.module";

type Call = { method: string; path: string; body: any };

function fakeServer(initial: Mod[]) {
  let modules = initial.map((item) => ({ ...item }));
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit = {}) => {
    const path = decodeURIComponent(url.split("?")[0]);
    const method = options.method ?? "GET";
    const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    calls.push({ method, path, body });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    const withCount = (item: Mod) => ({ ...item, document_count: 0 });
    if (method === "GET" && path === "/account") return json(ACCOUNT);
    if (method === "GET" && path === "/documents") return json([]);
    if (method === "GET" && path === "/modules") return json([...modules].sort((a, b) => a.name.localeCompare(b.name)).map(withCount));
    if (method === "GET" && (path === "/chat" || path === "/progress" || path === "/history")) return json([]);
    if (method === "GET" && path === "/due") return json({ items: [], due_count: 0, next_due_at: null });
    if (method === "GET" && path === "/calibration") return json({ levels: [], sure_but_wrong: [] });
    if (method === "GET" && path === "/account/mcp-clients") return json([]);
    const patch = /^\/modules\/([^/]+)$/.exec(path);
    if (method === "PATCH" && patch) {
      modules = modules.map((item) => (item.module_id === patch[1] ? { ...item, ...body } : item));
      return json(withCount(modules.find((item) => item.module_id === patch[1])!));
    }
    return json({ detail: "Not found" }, 404);
  }));
  const sent = (method: string, path: string) => calls.filter((call) => call.method === method && call.path === path);
  return { calls, sent };
}

/** Today is 2026-12-30 for the page tests, at a time of day that would break a wrong day count. */
function setToday(year: number, month: number, day: number, hour = 22) {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(year, month - 1, day, hour, 15, 0));
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** The smallest block around `node` whose text matches `pattern`. */
function blockWith(node: HTMLElement, pattern: RegExp): HTMLElement {
  let block: HTMLElement | null = node;
  while (block && !pattern.test(block.textContent ?? "")) block = block.parentElement;
  if (!block) throw new Error(`No block around the element has text matching ${pattern}`);
  return block;
}
const picker = () => screen.findByRole("combobox", { name: "Active module" });
async function openModules() {
  await userEvent.click(await screen.findByRole("button", { name: "Modules" }));
  return screen.findByRole("dialog", { name: "Modules" });
}

describe("27.15 deadlineText", () => {
  const today = new Date(2026, 11, 10, 15, 30, 0);

  it("returns null when there is no deadline", () => {
    expect(deadlineText(null, today)).toBeNull();
  });

  it.each([
    ["2026-12-10", "Deadline today"],
    ["2026-12-11", "1 day left"],
    ["2026-12-12", "2 days left"],
    ["2026-12-20", "10 days left"],
    ["2027-03-10", "90 days left"],
    ["2026-12-09", "Deadline passed"],
    ["2026-11-01", "Deadline passed"],
    ["2025-12-10", "Deadline passed"],
  ])("deadline %s gives %s when today is 2026-12-10", (deadline, text) => {
    expect(deadlineText(deadline, today)).toBe(text);
  });

  it.each([
    [new Date(2026, 11, 28, 9, 0), "2027-01-03", "6 days left"],
    [new Date(2026, 11, 31, 23, 59), "2027-01-01", "1 day left"],
    [new Date(2026, 11, 31, 0, 1), "2027-01-01", "1 day left"],
    [new Date(2027, 0, 1, 12, 0), "2026-12-31", "Deadline passed"],
    [new Date(2027, 1, 27, 8, 0), "2027-03-02", "3 days left"],
    [new Date(2028, 1, 27, 8, 0), "2028-03-01", "3 days left"],
    [new Date(2026, 11, 10, 23, 59), "2026-12-10", "Deadline today"],
    [new Date(2026, 11, 10, 0, 1), "2026-12-10", "Deadline today"],
  ])("month and year boundaries and times of day: today %s, deadline %s gives %s", (now, deadline, text) => {
    expect(deadlineText(deadline, now)).toBe(text);
  });

  it("uses the current date when no date is given", () => {
    setToday(2027, 6, 14);
    expect(deadlineText("2027-06-14")).toBe("Deadline today");
    expect(deadlineText("2027-06-15")).toBe("1 day left");
    expect(deadlineText("2027-06-24")).toBe("10 days left");
    expect(deadlineText("2027-06-13")).toBe("Deadline passed");
  });
});

describe("27.14 the Modules dialog", () => {
  it("labels each date 'Deadline (exam or project)' with the accessible name 'Deadline of <module>'", async () => {
    setToday(2027, 1, 5);
    fakeServer([CHEM, BIO]);
    render(<App />);
    const dialog = await openModules();
    expect(within(dialog).getByLabelText("Deadline of Chem101")).toHaveValue("2027-01-15");
    expect(within(dialog).getByLabelText("Deadline of Bio303")).toHaveValue("");
    for (const name of ["Chem101", "Bio303"]) {
      const row = blockWith(within(dialog).getByLabelText(`Deadline of ${name}`), /Deadline \(exam or project\)/);
      expect(within(row).getAllByLabelText(/^Deadline of /)).toHaveLength(1);
    }
    expect(within(dialog).queryByLabelText(/^Exam date of /)).not.toBeInTheDocument();
  });

  it.each([
    [2027, 1, 5, "Chem101", "10 days left"],
    [2027, 1, 14, "Chem101", "1 day left"],
    [2027, 1, 15, "Chem101", "Deadline today"],
    [2027, 1, 16, "Chem101", "Deadline passed"],
  ])("with today %s-%s-%s the row of %s shows '%s' and a module without a deadline shows none", async (y, m, d, name, text) => {
    setToday(y, m, d);
    fakeServer([CHEM, BIO]);
    render(<App />);
    const dialog = await openModules();
    const chemRow = blockWith(within(dialog).getByLabelText(`Deadline of ${name}`), new RegExp(text));
    expect(within(chemRow).getAllByLabelText(/^Deadline of /)).toHaveLength(1);
    const bioRow = blockWith(within(dialog).getByLabelText("Deadline of Bio303"), /Deadline \(exam or project\)/);
    expect(within(bioRow).getAllByLabelText(/^Deadline of /)).toHaveLength(1);
    expect(bioRow.textContent).not.toMatch(/days? left|Deadline today|Deadline passed/);
  });

  it("setting a deadline sends PATCH exam_date and then shows the days left", async () => {
    setToday(2027, 1, 5);
    const server = fakeServer([BIO, CHEM]);
    render(<App />);
    const dialog = await openModules();
    await userEvent.click(within(dialog).getByLabelText("Deadline of Bio303"));  // focus the box first, as a user does: leaving it saves (28.19)
    fireEvent.change(within(dialog).getByLabelText("Deadline of Bio303"), { target: { value: "2027-03-09" } });
    await userEvent.tab();

    await waitFor(() => expect(server.sent("PATCH", "/modules/m-bio").some((call) => call.body.exam_date === "2027-03-09")).toBe(true));
    await waitFor(() => expect(blockWith(within(dialog).getByLabelText("Deadline of Bio303"), /63 days left/)).toBeTruthy());
    expect(server.sent("PATCH", "/modules/m-chem")).toHaveLength(0);
  });

  it("clearing the deadline sends exam_date null and removes the days-left text", async () => {
    setToday(2027, 1, 5);
    const server = fakeServer([BIO, CHEM]);
    render(<App />);
    const dialog = await openModules();
    expect(blockWith(within(dialog).getByLabelText("Deadline of Chem101"), /10 days left/)).toBeTruthy();
    await userEvent.click(within(dialog).getByLabelText("Deadline of Chem101"));  // focus the box first, as a user does: leaving it saves (28.19)
    fireEvent.change(within(dialog).getByLabelText("Deadline of Chem101"), { target: { value: "" } });
    await userEvent.tab();

    await waitFor(() => expect(server.sent("PATCH", "/modules/m-chem").some((call) => call.body.exam_date === null)).toBe(true));
    await waitFor(() => expect(within(dialog).queryByText(/10 days left/)).not.toBeInTheDocument());
  });
});

describe("27.16 the Review tab", () => {
  it.each([
    [2026, 12, 20, "m-chem", "Chem101", "26 days left"],
    [2027, 1, 14, "m-chem", "Chem101", "1 day left"],
    [2027, 1, 15, "m-chem", "Chem101", "Deadline today"],
    [2027, 1, 20, "m-chem", "Chem101", "Deadline passed"],
    [2026, 12, 20, "m-hist", "Hist202", "10 days left"],
  ])("with today %s-%s-%s the active module %s shows '%s'", async (y, m, d, id, name, text) => {
    setToday(y, m, d);
    localStorage.setItem(KEY, id);
    window.history.replaceState(null, "", "/#/review");
    fakeServer([BIO, CHEM, HIST]);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    await waitFor(() => expect(review.textContent).toContain(name));
    expect(review.textContent).toContain(text);
  });

  it("shows nothing about a deadline for an active module without one", async () => {
    setToday(2027, 1, 5);
    localStorage.setItem(KEY, "m-bio");
    window.history.replaceState(null, "", "/#/review");
    fakeServer([BIO, CHEM]);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    await waitFor(() => expect(review.textContent).toContain("Bio303"));
    expect(review.textContent).not.toMatch(/days? left|Deadline today|Deadline passed/);
  });

  it("shows nothing about a deadline with All modules", async () => {
    setToday(2027, 1, 5);
    window.history.replaceState(null, "", "/#/review");
    fakeServer([BIO, CHEM]);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    await picker();
    expect(review.textContent).not.toMatch(/days? left|Deadline today|Deadline passed/);
  });

  it("follows the active module when the user picks another one", async () => {
    setToday(2027, 1, 5);
    window.history.replaceState(null, "", "/#/review");
    fakeServer([BIO, CHEM]);
    render(<App />);
    const review = await screen.findByRole("region", { name: "Review" });
    const control = await picker();
    await waitFor(() => expect(within(control).getAllByRole("option")).toHaveLength(3));
    const optionOf = (name: string) => within(control).getAllByRole("option").find((option) => option.textContent?.startsWith(name))!;
    await userEvent.selectOptions(control, optionOf("Chem101"));
    await waitFor(() => expect(review.textContent).toContain("10 days left"));
    await userEvent.selectOptions(control, optionOf("Bio303"));
    await waitFor(() => expect(review.textContent).not.toMatch(/days? left/));
  });
});

describe("27.16 the active-module picker", () => {
  it("shows the days left after the name, only for modules with a deadline", async () => {
    setToday(2026, 12, 30);
    fakeServer([BIO, CHEM, HIST, GEO, OLD]);
    render(<App />);
    const control = await picker();
    await waitFor(() => expect(within(control).getAllByRole("option")).toHaveLength(6));
    const text = (name: string) => within(control).getAllByRole("option").find((option) => option.textContent?.startsWith(name))!.textContent;

    expect(text("All modules")).toBe("All modules");
    expect(text("Bio303")).toBe("Bio303");
    expect(text("Chem101")).toMatch(/^Chem101.*16 days left$/);
    expect(text("Hist202")).toMatch(/^Hist202.*Deadline today$/);
    expect(text("Geo404")).toMatch(/^Geo404.*6 days left$/);
    expect(text("Old001")).toMatch(/^Old001.*2 days left$/);
  });

  it("says Deadline passed for a module whose deadline is over", async () => {
    setToday(2027, 1, 20);
    fakeServer([BIO, CHEM, GEO]);
    render(<App />);
    const control = await picker();
    await waitFor(() => expect(within(control).getAllByRole("option")).toHaveLength(4));
    const options = within(control).getAllByRole("option").map((option) => option.textContent);
    expect(options.find((text) => text?.startsWith("Chem101"))).toMatch(/Deadline passed$/);
    expect(options.find((text) => text?.startsWith("Geo404"))).toMatch(/Deadline passed$/);
    expect(options.find((text) => text?.startsWith("Bio303"))).toBe("Bio303");
  });

  it("keeps the module ids as the option values", async () => {
    setToday(2027, 1, 5);
    fakeServer([BIO, CHEM]);
    render(<App />);
    const control = await picker();
    await waitFor(() => expect(within(control).getAllByRole("option")).toHaveLength(3));
    const byName = (name: string) => within(control).getAllByRole("option").find((option) => option.textContent?.startsWith(name)) as HTMLOptionElement;
    expect(byName("Bio303").value).toBe("m-bio");
    expect(byName("Chem101").value).toBe("m-chem");
  });

  it("still picks a module by its name", async () => {
    setToday(2027, 1, 5);
    fakeServer([BIO, CHEM]);
    render(<App />);
    const control = await picker();
    await waitFor(() => expect(within(control).getAllByRole("option")).toHaveLength(3));
    const chem = within(control).getAllByRole("option").find((option) => option.textContent?.startsWith("Chem101"))!;
    await userEvent.selectOptions(control, chem);
    await waitFor(() => expect(localStorage.getItem(KEY)).toBe("m-chem"));
  });
});
