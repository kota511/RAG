export const TOO_LARGE = "File is too large (max 10 MB)";
const NO_SERVER = "Could not reach the server. Check your connection and try again.";
const TOO_SLOW = "The server took too long. Try again.";
const TIMEOUT_MS = 120_000;

// App.tsx sets this, so any request that finds the session gone shows the sign-in screen
// (signed out elsewhere, session expired, or account deleted).
let onSignedOut = () => {};
export function whenSignedOut(handler: () => void) {
  onSignedOut = handler;
}

/** Calls the FastAPI server. Throws an Error whose message is ready to show to the user (`status` is set only for an error status from the server, not for 401 or 413). */
export async function api<T = unknown>(method: string, path: string, body?: unknown): Promise<T> {
  const options: RequestInit = { method };
  if (body instanceof FormData) {
    options.body = body;
  } else if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, TIMEOUT_MS);
  try {
    let response: Response;
    try {
      response = await fetch(path, { ...options, signal: controller.signal });
    } catch {
      throw new Error(timedOut ? TOO_SLOW : NO_SERVER);
    }
    if (response.status === 401) {
      onSignedOut();
      throw new Error("Sign in to continue");
    }
    if (response.status === 204) return null as T;
    const data = await response.json().catch(() => null);
    if (timedOut) throw new Error(TOO_SLOW);  // the timer aborted while the body was read
    if (response.status === 413) {
      // The app's 413 has a JSON detail (for example "Page is too large"); the proxy's has none.
      throw new Error(typeof data?.detail === "string" ? data.detail : TOO_LARGE);
    }
    if (!response.ok) {
      const detail = data?.detail;
      throw Object.assign(new Error(
        Array.isArray(detail)
          ? detail.map((item: { msg: string }) => item.msg).join("; ")
          : detail || `Request failed (status ${response.status})`,
      ), { status: response.status });
    }
    return data as T;
  } finally {
    clearTimeout(timer);
  }
}
