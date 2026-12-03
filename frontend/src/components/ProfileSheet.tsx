import { useEffect, useRef } from "react";
import { api } from "../api";
import type { Account } from "../types";
import { CloseIcon } from "./Icons";
import { Avatar } from "./TopBar";

function Meter({ label, used, limit }: { label: string; used: number; limit: number }) {
  return (
    <div className="meter">
      <div className="meter-row">
        <span>{label}</span>
        <strong>{used} <span>of {limit}</span></strong>
      </div>
      <div className={used >= limit ? "bar full" : "bar"}>
        <span style={{ width: `${Math.min(100, (100 * used) / limit)}%` }} />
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

  const since = new Date(account.member_since).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });

  async function signOut() {
    await api("POST", "/auth/logout").catch(() => null);
    location.href = "/";
  }

  async function deleteAccount() {
    if (!confirm("Delete your account? All your sources, files, quiz answers and chat are deleted. This cannot be undone.")) return;
    try {
      await api("DELETE", "/account");
      location.href = "/";
    } catch (error) {
      alert(`Could not delete the account: ${(error as Error).message}`);
    }
  }

  return (
    // A click on the dimmed backdrop lands on the dialog itself and closes it.
    <dialog ref={dialog} className="profile" aria-labelledby="profile-name" onClose={onClose}
      onClick={(event) => event.target === dialog.current && onClose()}>
      <div className="profile-head">
        <button className="icon-button" type="button" onClick={onClose} aria-label="Close profile"><CloseIcon /></button>
        <Avatar account={account} className="avatar" />
        <h2 id="profile-name" className="profile-name">{account.name || account.email.split("@")[0]}</h2>
        <p className="profile-email">{account.email}</p>
        <p className="profile-since">Member since {since}</p>
      </div>
      <div className="profile-body">
        <h3>Today</h3>
        <Meter label="AI requests" used={account.ai_requests_today} limit={account.daily_ai_limit} />
        <Meter label="Sources in your library" used={account.sources} limit={account.max_sources} />
        <p className="meta" style={{ marginTop: 12 }}>The AI request count starts again at midnight UTC.</p>
        <h3>Your data</h3>
        <div className="profile-links">
          <a href="/privacy" target="_blank" rel="noopener">Privacy policy</a>
          <a href="/terms" target="_blank" rel="noopener">Terms of use</a>
        </div>
      </div>
      <div className="profile-foot">
        <button className="secondary" type="button" onClick={signOut}>Sign out</button>
        <button className="danger-button" type="button" onClick={deleteAccount}>Delete account and all data</button>
      </div>
    </dialog>
  );
}
