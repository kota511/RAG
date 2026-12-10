import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProfileSheet } from "./components/ProfileSheet";

// Fix round 1 for 27.20 to 27.22. The fake server is the one in ReviewSettings.test.tsx.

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

const input = (name: string) => screen.getByRole("spinbutton", { name });
const radio = (name: string) => screen.findByRole("radio", { name });
async function openAdvanced() {
  await userEvent.click(await screen.findByText("Advanced"));
}
function openSheet() {
  render(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
}

afterEach(() => vi.unstubAllGlobals());

describe("27.20 a pace click keeps unsaved numbers", () => {
  it("keeps a typed, unsaved number and still sends the saved numbers with the new pace", async () => {
    const server = fakeServer(DEFAULTS);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("First correct (days)")).toHaveValue(3));
    await userEvent.clear(input("First correct (days)"));
    await userEvent.type(input("First correct (days)"), "5");

    await userEvent.click(await radio("Less often"));

    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0]).toEqual({ ...DEFAULTS, pace: "less" });
    expect(screen.getByRole("radio", { name: "Less often" })).toBeChecked();
    expect(input("First correct (days)")).toHaveValue(5);
  });

  it("keeps several typed numbers, and the other inputs keep their saved values", async () => {
    const server = fakeServer(DEFAULTS);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Starting ease")).toHaveValue(2.5));
    await userEvent.clear(input("Starting ease"));
    await userEvent.type(input("Starting ease"), "1.8");
    await userEvent.clear(input("Longest gap (days)"));
    await userEvent.type(input("Longest gap (days)"), "90");

    await userEvent.click(await radio("More often"));

    await waitFor(() => expect(server.puts).toHaveLength(1));
    expect(server.puts[0]).toEqual({ ...DEFAULTS, pace: "more" });
    await waitFor(() => expect(screen.getByRole("radio", { name: "More often" })).toBeChecked());
    expect(input("Starting ease")).toHaveValue(1.8);
    expect(input("Longest gap (days)")).toHaveValue(90);
    expect(input("Partly right (days)")).toHaveValue(1);
    expect(input("Second correct (days)")).toHaveValue(7);
  });
});

describe("27.21 opening the sheet clears an earlier error", () => {
  it("does not show a save error again after the sheet is closed and opened", async () => {
    const server = fakeServer(DEFAULTS, { status: 422, body: { detail: "Longest gap must not be less than second correct" } });
    const { rerender } = render(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
    await openAdvanced();
    await waitFor(() => expect(input("Partly right (days)")).toHaveValue(1));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Longest gap must not be less than second correct")).toBeInTheDocument();

    rerender(<ProfileSheet account={ACCOUNT} open={false} onClose={() => {}} />);
    rerender(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);

    await waitFor(() => expect(server.calls.filter((call) => call === "GET /review-settings")).toHaveLength(2));
    await waitFor(() => expect(screen.queryByText("Longest gap must not be less than second correct")).not.toBeInTheDocument());
  });
});

describe("27.22 the step of each number input", () => {
  it("is 0.1 for Starting ease and 1 for the four day inputs", async () => {
    fakeServer(DEFAULTS);
    openSheet();
    await openAdvanced();
    await waitFor(() => expect(input("Starting ease")).toHaveAttribute("step"));
    expect(Number(input("Starting ease").getAttribute("step"))).toBe(0.1);
    for (const name of ["Partly right (days)", "First correct (days)", "Second correct (days)", "Longest gap (days)"]) {
      expect(Number(input(name).getAttribute("step")), name).toBe(1);
    }
  });
});
