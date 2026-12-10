import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProfileSheet } from "./components/ProfileSheet";

// 27.11 to 27.13: the "Review schedule" section of the profile sheet.
// The fake server speaks the shape of 27.7 and 27.8.

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
type Settings = { pace: string; partly_days: number; first_days: number; second_days: number; start_ease: number; max_days: number };
const DEFAULTS: Settings = { pace: "normal", partly_days: 1, first_days: 3, second_days: 7, start_ease: 2.5, max_days: 180 };
const LIMITS = {
  partly_days: [1, 7], first_days: [1, 30], second_days: [1, 60], start_ease: [1.3, 3.0], max_days: [30, 365],
  pace: ["more", "normal", "less"],
};
const CUSTOM: Settings = { pace: "less", partly_days: 2, first_days: 4, second_days: 9, start_ease: 2.3, max_days: 120 };

type PutReply = { status: number; body: unknown };

/** A fake server. GET and PUT /review-settings keep the settings; each PUT body is recorded. */
function fakeServer(saved: Settings, putReply?: PutReply) {
  let current = { ...saved };
  const puts: any[] = [];
  const calls: string[] = [];
  const reply = () => ({ settings: current, defaults: DEFAULTS, limits: LIMITS });
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const method = options.method ?? "GET";
    calls.push(`${method} ${path}`);
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    if (method === "GET" && path === "/account/mcp-clients") return json([]);
    if (method === "GET" && path === "/review-settings") return json(reply());
    if (method === "PUT" && path === "/review-settings") {
      puts.push(JSON.parse(String(options.body)));
      if (putReply) return json(putReply.body, putReply.status);
      current = puts.at(-1);
      return json(reply());
    }
    return json({ detail: "Not found" }, 404);
  }));
  return { puts, calls };
}

function openSheet() {
  render(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
}
const radio = (name: string) => screen.findByRole("radio", { name });
const input = (name: string) => screen.getByRole("spinbutton", { name });
async function openAdvanced() {
  await userEvent.click(await screen.findByText("Advanced"));
}
/** The smallest block around `node` whose text matches `pattern`. */
function blockWith(node: HTMLElement, pattern: RegExp): HTMLElement {
  let block: HTMLElement | null = node;
  while (block && !pattern.test(block.textContent ?? "")) block = block.parentElement;
  if (!block) throw new Error(`No block around the element has text matching ${pattern}`);
  return block;
}
/** The text of the "How reviews are planned" block. */
async function planned() {
  const title = await screen.findByText("How reviews are planned");
  return blockWith(title, /half the days left/i).textContent ?? "";
}

afterEach(() => vi.unstubAllGlobals());

describe("27.11 the pace choice", () => {
  it("has a Review schedule section with three radio buttons", async () => {
    fakeServer(DEFAULTS);
    openSheet();
    expect(await screen.findByRole("heading", { name: "Review schedule" })).toBeInTheDocument();
    expect(await radio("More often")).toBeInTheDocument();
    expect(await radio("Normal")).toBeInTheDocument();
    expect(await radio("Less often")).toBeInTheDocument();
  });

  it("loads GET /review-settings when the sheet opens, once", async () => {
    const server = fakeServer(DEFAULTS);
    const { rerender } = render(<ProfileSheet account={ACCOUNT} open={false} onClose={() => {}} />);
    expect(server.calls).not.toContain("GET /review-settings");
    rerender(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
    await radio("Normal");
    expect(server.calls.filter((call) => call === "GET /review-settings")).toHaveLength(1);
  });

  it.each([
    ["less", "Less often"],
    ["more", "More often"],
    ["normal", "Normal"],
  ])("checks only the saved pace (%s)", async (pace, label) => {
    fakeServer({ ...DEFAULTS, pace });
    openSheet();
    await waitFor(async () => expect(await radio(label)).toBeChecked());
    for (const other of ["More often", "Normal", "Less often"].filter((name) => name !== label)) {
      expect(screen.getByRole("radio", { name: other })).not.toBeChecked();
    }
  });

  it.each([
    ["Less often", "less"],
    ["More often", "more"],
  ])("clicking %s sends one PUT with all six fields and only the pace changed", async (label, pace) => {
    const server = fakeServer({ ...CUSTOM, pace: pace === "less" ? "more" : "less" });
    openSheet();
    await userEvent.click(await radio(label));

    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0]).toEqual({ ...CUSTOM, pace });
    expect(screen.getByRole("radio", { name: label })).toBeChecked();
  });

  it("sends nothing until the user changes something", async () => {
    const server = fakeServer(CUSTOM);
    openSheet();
    await radio("Less often");
    expect(server.puts).toHaveLength(0);
  });
});

describe("27.12 How reviews are planned", () => {
  it("shows the user's own numbers when they differ from the defaults", async () => {
    fakeServer(CUSTOM);
    openSheet();
    await waitFor(async () => expect(await planned()).toMatch(/\b9 days\b/));
    const text = await planned();
    expect(text).toMatch(/\b2 days\b/);
    expect(text).toMatch(/\b4 days\b/);
    expect(text).toMatch(/\b9 days\b/);
    expect(text).toContain("2.3");
    expect(text).toMatch(/\b120 days\b/);
    expect(text).not.toContain("180");
    expect(text).not.toContain("2.5");
  });

  it("shows the default numbers when the user has not changed them", async () => {
    fakeServer(DEFAULTS);
    openSheet();
    await waitFor(async () => expect(await planned()).toContain("2.5"));
    const text = await planned();
    expect(text).toMatch(/\b1 day\b(?!s)/);
    expect(text).toMatch(/\b3 days\b/);
    expect(text).toMatch(/\b7 days\b/);
    expect(text).toMatch(/\b180 days\b/);
    expect(text).not.toContain("2.3");
  });

  it("lists the same-day rule and the deadline rule, and says how the pace changes the numbers", async () => {
    fakeServer(DEFAULTS);
    openSheet();
    await waitFor(async () => expect(await planned()).toContain("2.5"));
    const text = await planned();
    expect(text).toMatch(/wrong/i);
    expect(text).toMatch(/same day/i);
    expect(text).toMatch(/half the days left/i);
    expect(text).toMatch(/[x×]\s?0\.7/);
    expect(text).toMatch(/[x×]\s?1\.4/);
  });

  it("updates the numbers after the user saves new ones", async () => {
    fakeServer(DEFAULTS);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Longest gap (days)")).toHaveValue(180));
    await userEvent.clear(input("Longest gap (days)"));
    await userEvent.type(input("Longest gap (days)"), "90");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(async () => expect(await planned()).toMatch(/\b90 days\b/));
    expect(await planned()).not.toContain("180");
  });
});

describe("27.13 the Advanced part", () => {
  it("is closed at first", async () => {
    fakeServer(DEFAULTS);
    openSheet();
    const summary = await screen.findByText("Advanced");
    const details = summary.closest("details")!;
    expect(details).not.toBeNull();
    expect(details.open).toBe(false);
    await userEvent.click(summary);
    expect(details.open).toBe(true);
  });

  it("has a number input for each of the five numbers, filled with the user's values", async () => {
    fakeServer(CUSTOM);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(2));
    expect(input("First correct (days)")).toHaveValue(4);
    expect(input("Second correct (days)")).toHaveValue(9);
    expect(input("Starting ease")).toHaveValue(2.3);
    expect(input("Longest gap (days)")).toHaveValue(120);
  });

  it("sets min and max on each input from the limits", async () => {
    fakeServer(CUSTOM);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveAttribute("min"));
    const expected: [string, number, number][] = [
      ["Partly right (days)", 1, 7],
      ["First correct (days)", 1, 30],
      ["Second correct (days)", 1, 60],
      ["Starting ease", 1.3, 3],
      ["Longest gap (days)", 30, 365],
    ];
    for (const [name, min, max] of expected) {
      expect(Number(input(name).getAttribute("min"))).toBe(min);
      expect(Number(input(name).getAttribute("max"))).toBe(max);
    }
  });

  it("shows the default next to each input, even when the user's value differs", async () => {
    fakeServer(CUSTOM);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(2));
    const defaults: [string, string][] = [
      ["Partly right (days)", "1"],
      ["First correct (days)", "3"],
      ["Second correct (days)", "7"],
      ["Starting ease", "2.5"],
      ["Longest gap (days)", "180"],
    ];
    for (const [name, value] of defaults) {
      const row = blockWith(input(name), new RegExp(`(^|[^\\d.])${value.replace(".", "\\.")}([^\\d]|$)`));
      expect(within(row).getAllByRole("spinbutton")).toHaveLength(1);
    }
  });

  it("Save sends all six fields, the typed numbers as numbers and the saved pace", async () => {
    const server = fakeServer({ ...DEFAULTS, pace: "more" });
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(1));
    for (const [name, text] of [
      ["Partly right (days)", "2"], ["First correct (days)", "5"], ["Second correct (days)", "12"],
      ["Starting ease", "2.1"], ["Longest gap (days)", "100"],
    ]) {
      await userEvent.clear(input(name));
      await userEvent.type(input(name), text);
    }
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0]).toEqual({ pace: "more", partly_days: 2, first_days: 5, second_days: 12, start_ease: 2.1, max_days: 100 });
    expect(typeof server.puts[0].partly_days).toBe("number");
    expect(typeof server.puts[0].start_ease).toBe("number");
  });

  it("Save with other numbers sends those numbers", async () => {
    const server = fakeServer(CUSTOM);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(2));
    await userEvent.clear(input("Starting ease"));
    await userEvent.type(input("Starting ease"), "1.8");
    await userEvent.clear(input("Second correct (days)"));
    await userEvent.type(input("Second correct (days)"), "15");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0]).toEqual({ ...CUSTOM, start_ease: 1.8, second_days: 15 });
  });

  it.each([["less"], ["more"]])("Reset to defaults sends the defaults (all six fields) from pace %s", async (pace) => {
    const server = fakeServer({ ...CUSTOM, pace });
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(2));
    await userEvent.click(screen.getByRole("button", { name: "Reset to defaults" }));

    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0]).toEqual(DEFAULTS);
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(1));
    expect(input("Longest gap (days)")).toHaveValue(180);
    expect(screen.getByRole("radio", { name: "Normal" })).toBeChecked();
  });

  it("a 422 with a text message shows it and keeps what the user typed", async () => {
    const server = fakeServer(DEFAULTS, { status: 422, body: { detail: "Longest gap must not be less than second correct" } });
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(1));
    await userEvent.clear(input("Longest gap (days)"));
    await userEvent.type(input("Longest gap (days)"), "40");
    await userEvent.clear(input("Second correct (days)"));
    await userEvent.type(input("Second correct (days)"), "55");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Longest gap must not be less than second correct")).toBeInTheDocument();
    expect(server.puts).toHaveLength(1);
    expect(input("Longest gap (days)")).toHaveValue(40);
    expect(input("Second correct (days)")).toHaveValue(55);
    expect(input("Partly right (days)")).toHaveValue(1);
  });

  it("a 422 in the list form joins the messages and keeps what the user typed", async () => {
    fakeServer(CUSTOM, { status: 422, body: { detail: [{ msg: "Input should be at most 7" }, { msg: "Input should be at least 1" }] } });
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(2));
    await userEvent.clear(input("Partly right (days)"));
    await userEvent.type(input("Partly right (days)"), "9");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Input should be at most 7; Input should be at least 1")).toBeInTheDocument();
    expect(input("Partly right (days)")).toHaveValue(9);
    expect(input("First correct (days)")).toHaveValue(4);
  });

  it("a server error on Save shows its message too", async () => {
    fakeServer(DEFAULTS, { status: 500, body: { detail: "Could not save right now" } });
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(1));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Could not save right now")).toBeInTheDocument();
  });
});
