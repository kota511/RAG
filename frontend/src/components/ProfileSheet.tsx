import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Account, McpClient, ReviewSettings, ReviewSettingsReply } from "../types";
import { ConfirmDialog } from "./ConfirmDialog";
import { ChevronRightIcon, CloseIcon, LogOutIcon } from "./Icons";
import { Avatar } from "./TopBar";

const PACES = [["more", "More often"], ["normal", "Normal"], ["less", "Less often"]] as const;
const NUMBERS = [
  ["partly_days", "Partly right (days)"], ["first_days", "First correct (days)"], ["second_days", "Second correct (days)"],
  ["start_ease", "Starting ease"], ["max_days", "Longest gap (days)"],
] as const;
const days = (count: number) => `${count} day${count === 1 ? "" : "s"}`;

/** The "Review schedule" section: a pace choice (saved at once), the planned rules, and the numbers. */
function ReviewSchedule({ open }: { open: boolean }) {
  const [data, setData] = useState<ReviewSettingsReply | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const show = (reply: ReviewSettingsReply) => {
    setData(reply);
    setTyped(Object.fromEntries(NUMBERS.map(([key]) => [key, String(reply.settings[key])])));
  };
  useEffect(() => {
    if (!open) return;
    setError("");
    api<ReviewSettingsReply>("GET", "/review-settings").then(show).catch((failure: Error) => setError(failure.message));
  }, [open]);

  async function save(settings: ReviewSettings, keepTyped = false) {
    setError("");
    try {
      const reply = await api<ReviewSettingsReply>("PUT", "/review-settings", settings);
      if (keepTyped) setData(reply);
      else show(reply);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }

  if (!data) return error ? <p className="text-sm text-wrong">Could not load the review schedule: {error}</p> : null;
  const { settings, defaults, limits } = data;
  return (
    <>
      <h3 className="caps pt-2">Review schedule</h3>
      <div role="radiogroup" aria-label="Review pace" className="flex flex-wrap gap-4 text-sm text-slate-200">
        {PACES.map(([value, label]) => (
          <label key={value} className="flex items-center gap-2">
            <input type="radio" name="review-pace" checked={settings.pace === value} onChange={() => save({ ...settings, pace: value }, true)} />
            {label}
          </label>
        ))}
      </div>
      <div className="text-sm text-slate-300">
        <p className="font-semibold text-slate-200">How reviews are planned</p>
        <ul className="mt-1 list-disc space-y-1 pl-5">
          <li>Wrong: the same day.</li>
          <li>Partly right: {days(settings.partly_days)}.</li>
          <li>First correct: {days(settings.first_days)}.</li>
          <li>Second correct: {days(settings.second_days)}.</li>
          <li>After that: the last gap times the ease (starts at {settings.start_ease}).</li>
          <li>Never more than {days(settings.max_days)}.</li>
          <li>With a module deadline: at most half the days left.</li>
        </ul>
        <p className="mt-1 text-xs text-slate-400">More often: gaps x0.7. Less often: gaps x1.4.</p>
      </div>
      <details>
        <summary className="cursor-pointer text-sm font-semibold text-slate-200">Advanced</summary>
        <div className="mt-3 space-y-3">
          {NUMBERS.map(([key, label]) => (
            <div key={key} className="flex items-center justify-between gap-3 text-sm text-slate-300">
              <label className="flex items-center gap-2">
                {label}
                <input type="number" className="field w-24" min={limits[key][0]} max={limits[key][1]} step={key === "start_ease" ? 0.1 : 1}
                  value={typed[key]} onChange={(event) => setTyped({ ...typed, [key]: event.target.value })} />
              </label>
              <span className="text-xs text-slate-400">Default {defaults[key]}</span>
            </div>
          ))}
          <div className="flex gap-2">
            <button type="button" className="btn-secondary" onClick={() => save({ ...settings, ...Object.fromEntries(NUMBERS.map(([key]) => [key, Number(typed[key])])) })}>Save</button>
            <button type="button" className="btn-secondary" onClick={() => save(defaults)}>Reset to defaults</button>
          </div>
        </div>
      </details>
      {error && <p className="text-sm text-wrong">{error}</p>}
    </>
  );
}

function Meter({ label, used, limit, color }: { label: string; used: number; limit: number; color: string }) {
  return (
    <div>
      <div className="flex justify-between text-sm">
        <span className="text-slate-300">{label}</span>
        <strong className="font-bold text-white">{used} <span className="font-medium text-slate-400">of {limit}</span></strong>
      </div>
      <div className="mt-2 h-2 overflow-hidden rounded-full bg-ink-700" aria-hidden="true">
        <div className={`h-full rounded-full ${used >= limit ? "bg-wrong" : color}`} style={{ width: `${Math.min(100, (100 * used) / limit)}%` }} />
      </div>
    </div>
  );
}

/** The profile sheet. It opens as a modal <dialog>, so focus stays inside and Escape closes it. */
export function ProfileSheet({ account, open, onClose }: { account: Account; open: boolean; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open && dialog.current?.open) dialog.current.close();
  }, [open]);

  const [clients, setClients] = useState<McpClient[] | null>(null);
  const [appsError, setAppsError] = useState("");
  const [disconnecting, setDisconnecting] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    setAppsError("");
    api<McpClient[]>("GET", "/account/mcp-clients").then(setClients).catch((error: Error) => setAppsError(error.message));
  }, [open]);

  async function disconnect(clientId: string) {
    setAppsError("");
    setDisconnecting(clientId);
    try {
      await api("DELETE", `/account/mcp-clients/${clientId}`);
      setClients((list) => list && list.filter((client) => client.client_id !== clientId));
    } catch (error) {
      setAppsError((error as Error).message);
    }
    setDisconnecting(null);
  }

  const since = new Date(account.member_since).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });

  async function signOut() {
    await api("POST", "/auth/logout").catch(() => null);
    location.href = "/";
  }

  // The delete-account dialog: it opens empty, and its button works only once the account email is typed.
  const [deleting, setDeleting] = useState<{ typed: string; busy: boolean; error: string } | null>(null);
  const emailTyped = deleting?.typed.trim().toLowerCase() === account.email.toLowerCase();
  async function deleteAccount() {
    setDeleting((now) => now && { ...now, busy: true, error: "" });
    try {
      await api("DELETE", "/account");
      location.href = "/";
    } catch (error) {
      setDeleting((now) => now && { ...now, busy: false, error: `Could not delete the account: ${(error as Error).message}` });
    }
  }

  const link = "flex items-center justify-between rounded-lg px-3 py-2.5 text-slate-200 hover:bg-ink-700";
  return (
    // A click on the dimmed backdrop lands on the dialog itself and closes it.
    <dialog ref={dialog} className="sheet" aria-labelledby="profile-name" onClose={onClose}
      onClick={(event) => event.target === dialog.current && onClose()}>
      <div className="flex h-full flex-col">
        <div className="flex justify-end p-4">
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close profile"><CloseIcon size={18} /></button>
        </div>
        <div className="border-b border-ink-700 px-7 pb-6">
          <Avatar account={account} className="h-16 w-16 border-accent-500/40 font-display text-xl shadow-glow" />
          <h2 id="profile-name" className="mt-4 font-display text-2xl font-bold text-white">{account.name || account.email.split("@")[0]}</h2>
          <p className="text-sm text-slate-300">{account.email}</p>
          <p className="mt-1 text-xs text-slate-400">Member since {since}</p>
        </div>
        <div className="flex-1 space-y-5 overflow-y-auto px-7 py-6">
          <h3 className="caps">Today</h3>
          <Meter label="AI requests" used={account.ai_requests_today} limit={account.daily_ai_limit} color="bg-accent-500" />
          <Meter label="Sources in your library" used={account.sources} limit={account.max_sources} color="bg-slate-300" />
          <p className="text-xs text-slate-400">The AI request count starts again at midnight UTC.</p>
          <h3 className="caps pt-2">Connected apps</h3>
          {appsError && <p className="text-sm text-wrong">{appsError}</p>}
          {clients?.length === 0 && (
            <div className="text-sm text-slate-300">
              <p>No apps connected</p>
              <p className="mt-1 text-xs text-slate-400">To add one, use this address as a custom connector:</p>
              <code className="mt-1 block break-all text-xs text-slate-200">{`${location.origin}/mcp`}</code>
            </div>
          )}
          {clients && clients.length > 0 && (
            <ul className="space-y-2 text-sm">
              {clients.map((client) => {
                const name = client.client_name || "An app with no name";
                return (
                  <li key={client.client_id} className="flex items-center justify-between gap-3">
                    <div className="min-w-0 wrap-anywhere">
                      <span className="text-slate-200">{name}</span>
                      <span className="block text-xs text-slate-400">Connected {new Date(client.connected_at).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}</span>
                    </div>
                    <button type="button" className="shrink-0 text-sm font-semibold text-wrong hover:underline disabled:opacity-50" aria-label={`Disconnect ${name}`}
                      disabled={disconnecting === client.client_id} onClick={() => disconnect(client.client_id)}>Disconnect</button>
                  </li>
                );
              })}
            </ul>
          )}
          <ReviewSchedule open={open} />
          <h3 className="caps pt-2">Your data</h3>
          <nav className="space-y-1 text-sm" aria-label="Your data">
            <a className={link} href="/privacy" target="_blank" rel="noopener">Privacy policy <ChevronRightIcon className="text-slate-400" /></a>
            <a className={link} href="/terms" target="_blank" rel="noopener">Terms of use <ChevronRightIcon className="text-slate-400" /></a>
          </nav>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-ink-700 px-7 py-5">
          <button type="button" className="btn-secondary text-white" onClick={signOut}><LogOutIcon size={14} /> Sign out</button>
          <button type="button" className="text-sm font-semibold text-wrong hover:underline" onClick={() => setDeleting({ typed: "", busy: false, error: "" })}>Delete account and all data</button>
        </div>
      </div>
      {deleting && (
        <ConfirmDialog title="Delete account" action="Delete account" disabled={!emailTyped || deleting.busy}
          onConfirm={deleteAccount} onCancel={() => setDeleting(null)}>
          <p>All your sources, files, quiz answers and chat are deleted. This cannot be undone.</p>
          <p>You can make a new account with this Google account 30 days after the deletion.</p>
          <label className="block space-y-2">
            <span className="block font-semibold text-slate-200">Type your email to confirm</span>
            <input type="text" className="field" placeholder={account.email} autoComplete="off" spellCheck={false} value={deleting.typed}
              onChange={(event) => setDeleting({ ...deleting, typed: event.target.value })} />
          </label>
          {deleting.error && <p className="text-wrong" role="alert">{deleting.error}</p>}
        </ConfirmDialog>
      )}
    </dialog>
  );
}
