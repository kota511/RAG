import { useCallback, useState } from "react";

type TaskStatus = { kind: "busy" | "error" | "info"; text: string } | null;

/**
 * Runs one user action at a time: `busy` disables its button, and the status line shows
 * a spinner while it runs, then the error message if it fails.
 */
export function useTask() {
  const [status, setStatus] = useState<TaskStatus>(null);
  const run = useCallback(async (message: string, task: () => Promise<void>) => {
    setStatus({ kind: "busy", text: message });
    try {
      await task();
      setStatus(null);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }, []);
  const show = useCallback((text: string, kind: "error" | "info" = "info") => setStatus({ kind, text }), []);
  return { status, busy: status?.kind === "busy", run, show };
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
