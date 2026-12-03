import { useCallback, useRef, useState } from "react";

type TaskStatus = { kind: "busy" | "error" | "info"; text: string } | null;

/**
 * Runs one user action at a time: `busy` disables its button, and the status line shows
 * a spinner while it runs, then the error message if it fails.
 * A run that ends after a newer run or a clear leaves the status alone; show does not make it stale.
 */
export function useTask() {
  const [status, setStatus] = useState<TaskStatus>(null);
  const latest = useRef(0);  // counts status changes, so a run knows if it is still the newest
  const run = useCallback(async (message: string, task: () => Promise<void>) => {
    const mine = ++latest.current;
    setStatus({ kind: "busy", text: message });
    try {
      await task();
      if (mine === latest.current) setStatus(null);
    } catch (error) {
      if (mine === latest.current) setStatus({ kind: "error", text: (error as Error).message });
    }
  }, []);
  const show = useCallback((text: string, kind: "error" | "info" = "info") => { setStatus({ kind, text }); }, []);
  const clear = useCallback(() => { latest.current++; setStatus(null); }, []);
  return { status, busy: status?.kind === "busy", run, show, clear };
}

export function Status({ status }: { status: TaskStatus }) {
  if (!status) return null;
  return (
    <p className={`flex items-center gap-2 text-sm ${status.kind === "error" ? "text-wrong" : "text-slate-300"}`} role="status">
      {status.kind === "busy" && <span className="spinner" />}
      {status.text}
    </p>
  );
}
