import { useState } from "react";
import type { Account } from "../types";
import { BookIcon, MoonIcon, SunIcon } from "./Icons";

export function Avatar({ account, className }: { account: Account; className?: string }) {
  const [broken, setBroken] = useState(false);
  const initial = (account.name || account.email).trim().charAt(0).toUpperCase();
  const picture = account.picture?.startsWith("https://") && !broken ? account.picture : null;
  return (
    <span className={className}>
      {picture ? (
        // no-referrer: Google refuses some picture requests that carry a referrer.
        <img src={picture} alt="" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
      ) : (
        initial
      )}
    </span>
  );
}

function toggleTheme() {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
}

export function TopBar({ account, onProfile }: { account: Account | null; onProfile: () => void }) {
  return (
    <header className="topbar">
      <span className="logo" aria-hidden="true"><BookIcon size={16} /></span>
      <span className="brand">Study assistant</span>
      <span className="brand-note">Answers come only from your sources</span>
      <div className="account">
        <button className="icon-button theme-button" type="button" onClick={toggleTheme}
          aria-label="Switch light or dark theme" title="Light or dark">
          <span className="moon"><MoonIcon /></span>
          <span className="sun"><SunIcon /></span>
        </button>
        {account && (
          <button id="account-button" className="account-button" type="button" onClick={onProfile}
            aria-haspopup="dialog" aria-label="Your profile" title={account.email}>
            <Avatar account={account} />
          </button>
        )}
      </div>
    </header>
  );
}
