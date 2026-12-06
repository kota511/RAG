import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";

// 24.40 a request that cannot reach the server, or gets no answer in 120 seconds, shows a plain message.

const NO_SERVER = "Could not reach the server. Check your connection and try again.";
const TOO_SLOW = "The server took too long. Try again.";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

/** A fetch that never answers on its own, and fails like a browser fetch when it is aborted. */
function hangingFetch() {
  vi.stubGlobal("fetch", vi.fn((_url: string, options: RequestInit = {}) => new Promise((_resolve, reject) => {
    options.signal?.addEventListener("abort", () => reject(new DOMException("The operation was aborted.", "AbortError")));
  })));
}

/** Starts a request and records how it ended, without ever leaving a rejection unhandled. */
function track(promise: Promise<unknown>) {
  const outcome: { done: boolean; message?: string; value?: unknown } = { done: false };
  promise.then((value) => { outcome.done = true; outcome.value = value; },
    (error: Error) => { outcome.done = true; outcome.message = error.message; });
  return outcome;
}

describe("24.40 the server cannot be reached", () => {
  it.each([
    ["TypeError: Failed to fetch", new TypeError("Failed to fetch")],
    ["Firefox network error", new TypeError("NetworkError when attempting to fetch resource.")],
    ["Safari load failed", new TypeError("Load failed")],
  ])("shows the connection message for %s", async (_name, failure) => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw failure; }));
    await expect(api("GET", "/documents")).rejects.toThrow(NO_SERVER);
  });

  it("shows it for a POST with a body, and for an upload", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(api("POST", "/quiz", { count: 5 })).rejects.toThrow(NO_SERVER);
    await expect(api("POST", "/documents", new FormData())).rejects.toThrow(NO_SERVER);
  });

  it("does not say the server took too long when it was never reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(api("GET", "/x")).rejects.not.toThrow(TOO_SLOW);
  });
});

describe("24.40 a request with no answer stops after 120 seconds", () => {
  it("is still waiting at 119 seconds and stops at 120 with the slow message", async () => {
    hangingFetch();
    const outcome = track(api("GET", "/documents"));
    await vi.advanceTimersByTimeAsync(119_000);
    expect(outcome.done).toBe(false);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(outcome.done).toBe(true);
    expect(outcome.message).toBe(TOO_SLOW);
  });

  it("applies to a POST with a body as well", async () => {
    hangingFetch();
    const outcome = track(api("POST", "/quiz", { count: 5 }));
    await vi.advanceTimersByTimeAsync(120_000);
    expect(outcome.message).toBe(TOO_SLOW);
  });

  it("counts from the start of each request, not from the first one", async () => {
    hangingFetch();
    const first = track(api("GET", "/a"));
    await vi.advanceTimersByTimeAsync(100_000);
    const second = track(api("GET", "/b"));
    await vi.advanceTimersByTimeAsync(20_000);
    expect(first.message).toBe(TOO_SLOW);
    expect(second.done).toBe(false);
    await vi.advanceTimersByTimeAsync(100_000);
    expect(second.message).toBe(TOO_SLOW);
  });

  it("leaves a slow but answered request alone, and sets no late error", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => {
      setTimeout(() => resolve(new Response(JSON.stringify({ ok: 1 }), { status: 200 })), 100_000);
    })));
    const outcome = track(api("GET", "/slow"));
    await vi.advanceTimersByTimeAsync(100_000);
    expect(outcome.value).toEqual({ ok: 1 });
    await vi.advanceTimersByTimeAsync(60_000);
    expect(outcome.message).toBeUndefined();
    expect(outcome.value).toEqual({ ok: 1 });
  });
});

describe("24.40 other errors keep their messages (must not change)", () => {
  it("shows the server's detail for an error answer", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Quiz not found" }), { status: 404 })));
    await expect(api("GET", "/quiz/x")).rejects.toThrow("Quiz not found");
  });

  it("shows the status when the error answer has no detail", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("oops", { status: 502 })));
    await expect(api("GET", "/x")).rejects.toThrow("Request failed (status 502)");
  });
});

describe("24.57 the answer body does not end", () => {
  /** An answer whose body never ends: json() fails like a browser's when the request is aborted. */
  function endlessBody(status = 200) {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit = {}) => ({
      status, ok: status < 400,
      json: () => new Promise((_resolve, reject) => {
        options.signal?.addEventListener("abort", () => reject(new DOMException("The operation was aborted.", "AbortError")));
      }),
    })));
  }

  it.each([["GET", undefined], ["POST", { count: 5 }]] as const)(
    "a %s rejects with the slow message at 120 seconds, not an empty result", async (method, body) => {
      endlessBody();
      const outcome = track(api(method, "/documents", body));
      await vi.advanceTimersByTimeAsync(119_000);
      expect(outcome.done).toBe(false);
      await vi.advanceTimersByTimeAsync(1_000);
      expect(outcome.done).toBe(true);
      expect(outcome.message).toBe(TOO_SLOW);
      expect(outcome.value).toBeUndefined();
    });

  it("an error status with an endless body also gives the slow message", async () => {
    endlessBody(500);
    const outcome = track(api("GET", "/x"));
    await vi.advanceTimersByTimeAsync(120_000);
    expect(outcome.message).toBe(TOO_SLOW);
  });

  it("a body that ends in time is read as before (guard)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ok: 1 }), { status: 200 })));
    await expect(api("GET", "/x")).resolves.toEqual({ ok: 1 });
  });
});
