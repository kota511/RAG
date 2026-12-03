import { useCallback, useEffect, useMemo, useState } from "react";
import { api, whenSignedOut } from "./api";
import { ChatPanel } from "./components/ChatPanel";
import { ChatIcon, CheckIcon, FileIcon } from "./components/Icons";
import { PdfViewer } from "./components/PdfViewer";
import { ProfileSheet } from "./components/ProfileSheet";
import { SignIn } from "./components/SignIn";
import { SourcesPanel } from "./components/SourcesPanel";
import { StudyPanel } from "./components/StudyPanel";
import { TopBar } from "./components/TopBar";
import { LibraryContext, type Library, type PdfTarget } from "./library";
import type { Account, DocumentSummary } from "./types";

type Panel = "sources" | "chat" | "study";

const PANELS: { id: Panel; label: string; Icon: () => React.ReactNode }[] = [
  { id: "sources", label: "Sources", Icon: () => <FileIcon size={20} /> },
  { id: "chat", label: "Chat", Icon: () => <ChatIcon size={20} /> },
  { id: "study", label: "Study", Icon: () => <CheckIcon size={20} /> },
];

export function App() {
  // undefined: still checking the session; null: signed out.
  const [account, setAccount] = useState<Account | null | undefined>(undefined);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [documentsError, setDocumentsError] = useState("");
  const [profileOpen, setProfileOpen] = useState(false);
  const [pdf, setPdf] = useState<PdfTarget | null>(null);
  const [panel, setPanel] = useState<Panel>("chat");  // phones show one panel at a time

  const loadAccount = useCallback(() => api<Account>("GET", "/account").then(setAccount), []);
  const reload = useCallback(async () => {
    try {
      setDocuments(await api<DocumentSummary[]>("GET", "/documents"));
      setDocumentsError("");
    } catch (error) {
      setDocumentsError((error as Error).message);
    }
  }, []);

  useEffect(() => {
    whenSignedOut(() => setAccount(null));
    loadAccount()
      .then(() => {
        if (location.search) history.replaceState(null, "", "/");  // drop ?signin=failed
        return reload();
      })
      .catch(() => null);  // 401: whenSignedOut already showed the sign-in screen
  }, [loadAccount, reload]);

  const library = useMemo<Library>(() => ({ documents, reload, openPdf: setPdf }), [documents, reload]);

  if (account === undefined) return <TopBar account={null} onProfile={() => {}} />;
  if (account === null) {
    return (
      <>
        <TopBar account={null} onProfile={() => {}} />
        <SignIn failed={new URLSearchParams(location.search).get("signin") === "failed"} />
      </>
    );
  }

  return (
    <LibraryContext.Provider value={library}>
      {/* The profile reloads when it opens, so today's usage is current. */}
      <TopBar account={account} onProfile={() => { setProfileOpen(true); loadAccount().catch(() => null); }} />
      <ProfileSheet account={account} open={profileOpen} onClose={() => setProfileOpen(false)} />
      {documentsError && <p className="status error app-error" role="alert">{documentsError}</p>}
      <div className="app">
        <SourcesPanel active={panel === "sources"} />
        {/* The source list first, so saved citations can show their file names. */}
        <ChatPanel active={panel === "chat"} />
        <StudyPanel active={panel === "study"} />
      </div>
      {pdf && <PdfViewer target={pdf} onClose={() => setPdf(null)} />}
      <nav className="mobile-tabs" aria-label="Panels">
        {PANELS.map(({ id, label, Icon }) => (
          <button key={id} type="button" aria-current={panel === id ? "page" : undefined} onClick={() => setPanel(id)}>
            <Icon />
            <span>{label}</span>
          </button>
        ))}
      </nav>
    </LibraryContext.Provider>
  );
}
