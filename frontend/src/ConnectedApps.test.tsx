import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProfileSheet } from "./components/ProfileSheet";

const ACCOUNT = {
  email: "sam@example.com", name: "Sam Student", picture: null, member_since: "2026-12-01T10:00:00+00:00",
  ai_requests_today: 4, daily_ai_limit: 150, sources: 1, max_sources: 25,
};
const CLIENTS = [
  { client_id: "client-a", client_name: "Claude", connected_at: "2025-03-14T12:00:00+00:00" },
  { client_id: "client-b", client_name: null, connected_at: "2026-11-20T12:00:00+00:00" },
];

type Reply = { status?: number; body?: unknown };

/** A fake server: each "METHOD /path" answers with a fixed reply; the calls are recorded. */
function fakeServer(routes: Record<string, Reply>) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit = {}) => {
    const route = `${options.method ?? "GET"} ${path}`;
    calls.push(route);
    const reply = routes[route] ?? { status: 404, body: { detail: "Not found" } };
    return new Response(reply.status === 204 ? null : JSON.stringify(reply.body ?? null), { status: reply.status ?? 200 });
  }));
  return calls;
}

function openSheet() {
  render(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
}

afterEach(() => vi.unstubAllGlobals());

describe("Connected apps in the profile sheet", () => {
  it("lists each app with its name and connect date, oldest first", async () => {
    fakeServer({ "GET /account/mcp-clients": { body: CLIENTS } });
    openSheet();

    expect(await screen.findByRole("heading", { name: "Connected apps" })).toBeInTheDocument();
    const claude = await screen.findByText("Claude");
    const unnamed = screen.getByText("An app with no name");
    expect(claude.compareDocumentPosition(unnamed) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(claude.closest("li")).toHaveTextContent("2025");
    expect(unnamed.closest("li")).toHaveTextContent("2026");
    expect(screen.getByRole("button", { name: "Disconnect Claude" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect An app with no name" })).toBeInTheDocument();
    expect(screen.queryByText("No apps connected")).not.toBeInTheDocument();
  });

  it("disconnects one app with DELETE and removes only its row", async () => {
    const calls = fakeServer({
      "GET /account/mcp-clients": { body: CLIENTS },
      "DELETE /account/mcp-clients/client-a": { status: 204 },
    });
    openSheet();
    await userEvent.click(await screen.findByRole("button", { name: "Disconnect Claude" }));

    await waitFor(() => expect(screen.queryByText("Claude")).not.toBeInTheDocument());
    expect(calls).toContain("DELETE /account/mcp-clients/client-a");
    expect(calls).not.toContain("DELETE /account/mcp-clients/client-b");
    expect(screen.getByText("An app with no name")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Disconnect Claude" })).not.toBeInTheDocument();
  });

  it("disconnects the unnamed app by its own id", async () => {
    const calls = fakeServer({
      "GET /account/mcp-clients": { body: CLIENTS },
      "DELETE /account/mcp-clients/client-b": { status: 204 },
    });
    openSheet();
    await userEvent.click(await screen.findByRole("button", { name: "Disconnect An app with no name" }));

    await waitFor(() => expect(screen.queryByText("An app with no name")).not.toBeInTheDocument());
    expect(calls).toContain("DELETE /account/mcp-clients/client-b");
    expect(screen.getByText("Claude")).toBeInTheDocument();
  });

  it("with no apps says so and shows the MCP address to add as a connector", async () => {
    fakeServer({ "GET /account/mcp-clients": { body: [] } });
    openSheet();

    expect(await screen.findByText("No apps connected")).toBeInTheDocument();
    expect(screen.getByText(`${location.origin}/mcp`)).toBeInTheDocument();
  });

  it("does not show the MCP address while apps are connected", async () => {
    fakeServer({ "GET /account/mcp-clients": { body: CLIENTS } });
    openSheet();
    await screen.findByText("Claude");
    expect(screen.queryByText(`${location.origin}/mcp`)).not.toBeInTheDocument();
  });

  it("shows the error message when the list cannot be loaded", async () => {
    fakeServer({ "GET /account/mcp-clients": { status: 500, body: { detail: "The app list is down" } } });
    openSheet();
    expect(await screen.findByText("The app list is down")).toBeInTheDocument();
  });

  it("shows the error message and keeps the row when a disconnect fails", async () => {
    fakeServer({
      "GET /account/mcp-clients": { body: CLIENTS },
      "DELETE /account/mcp-clients/client-a": { status: 500, body: { detail: "Could not disconnect right now" } },
    });
    openSheet();
    await userEvent.click(await screen.findByRole("button", { name: "Disconnect Claude" }));

    expect(await screen.findByText("Could not disconnect right now")).toBeInTheDocument();
    expect(screen.getByText("Claude")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect Claude" })).toBeInTheDocument();
  });

  it("loads the list only when the sheet is opened", async () => {
    const calls = fakeServer({ "GET /account/mcp-clients": { body: CLIENTS } });
    const { rerender } = render(<ProfileSheet account={ACCOUNT} open={false} onClose={() => {}} />);
    expect(calls).not.toContain("GET /account/mcp-clients");
    rerender(<ProfileSheet account={ACCOUNT} open={true} onClose={() => {}} />);
    expect(await screen.findByText("Claude")).toBeInTheDocument();
    expect(calls.filter((call) => call === "GET /account/mcp-clients")).toHaveLength(1);
  });
});
