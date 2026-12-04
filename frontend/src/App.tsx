import { useCallback, useEffect, useMemo, useState } from "react";
import { api, whenSignedOut } from "./api";
import { ChatPanel } from "./components/ChatPanel";
import { ChartIcon, ChatIcon, FileTextIcon, RetryIcon } from "./components/Icons";
import { PdfViewer } from "./components/PdfViewer";
import { ProfileSheet } from "./components/ProfileSheet";
import { ProgressView } from "./components/ProgressView";
import { QuizSetup, QuizView, type Quiz } from "./components/Quiz";
import { ReviewView } from "./components/ReviewView";
import { SignIn } from "./components/SignIn";
import { SourcesPanel } from "./components/SourcesPanel";
import { TopBar, type View } from "./components/TopBar";
import { forgetChunks, LibraryContext, type Library, type PdfTarget } from "./library";
import type { Account, DocumentSummary, DueResponse, ProgressItem } from "./types";

// Phones show one view at a time; "sources" is the source list on its own.
const PHONE_TABS: { id: View | "sources"; label: string; Icon: typeof ChatIcon }[] = [
  { id: "sources", label: "Sources", Icon: FileTextIcon },
  { id: "workspace", label: "Workspace", Icon: ChatIcon },
  { id: "review", label: "Review", Icon: RetryIcon },
  { id: "progress", label: "Progress", Icon: ChartIcon },
];

export function App() {
  // undefined: still checking the session; null: signed out.
  const [account, setAccount] = useState<Account | null | undefined>(undefined);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [progress, setProgress] = useState<ProgressItem[]>([]);
  const [dueCount, setDueCount] = useState<number | null>(null);
  const [documentsError, setDocumentsError] = useState("");
  const [profileOpen, setProfileOpen] = useState(false);
  const [pdf, setPdf] = useState<PdfTarget | null>(null);
  const [view, setView] = useState<View | "sources">("workspace");
  const [quizSetupOpen, setQuizSetupOpen] = useState(false);
  const [quiz, setQuiz] = useState<Quiz | null>(null);

  const loadAccount = useCallback(() => api<Account>("GET", "/account").then(setAccount), []);
  const loadProgress = useCallback(async () => {
    api<DueResponse>("GET", "/due?limit=1").then((due) => setDueCount(due.due_count), () => null);
    setProgress(await api<ProgressItem[]>("GET", "/progress"));
  }, []);
  const reload = useCallback(async () => {
    // Progress, the due count and usage only decorate the page: if one fails, the rest still shows.
    loadProgress().catch(() => null);
    loadAccount().catch(() => null);
    try {
      const documents = await api<DocumentSummary[]>("GET", "/documents");
      setDocuments(documents);
      setDocumentsError("");
      return documents;
    } catch (error) {
      setDocumentsError((error as Error).message);
    }
  }, [loadAccount, loadProgress]);

  useEffect(() => {
    forgetChunks();
    whenSignedOut(() => setAccount(null));
    loadAccount()
      .then(() => {
        if (location.search) history.replaceState(null, "", "/");  // drop ?signin=failed
        return reload();
      })
      .catch(() => null);  // 401: whenSignedOut already showed the sign-in screen
  }, [loadAccount, reload]);

  const library = useMemo<Library>(
    () => ({ documents, progress, dueCount, reload, loadProgress, openPdf: setPdf }),
    [documents, progress, dueCount, reload, loadProgress],
  );

  if (account === undefined) return <div className="h-full bg-ink-950" />;
  if (account === null) return <SignIn failed={new URLSearchParams(location.search).get("signin") === "failed"} />;

  const workspace = view === "workspace" || view === "sources";  // desktop shows the sources beside the workspace
  return (
    <LibraryContext.Provider value={library}>
      <div className="flex h-full flex-col overflow-hidden">
        <TopBar account={account} view={workspace ? "workspace" : view} onView={setView}
          onProfile={() => { setProfileOpen(true); loadAccount().catch(() => null); }} />
        {documentsError && <p className="border-b border-wrong/30 bg-wrong/10 px-6 py-2 text-sm text-wrong" role="alert">{documentsError}</p>}
        <div className="relative flex min-h-0 flex-1">
          {/* The source list first, so saved citations can show their file names. */}
          <SourcesPanel phoneOpen={view === "sources"} onQuiz={() => setQuizSetupOpen(true)} />
          {/* The chat and a running quiz stay mounted, so switching views loses neither. */}
          <main className={`min-w-0 flex-1 flex-col bg-ink-900 ${view === "workspace" ? "flex" : view === "sources" ? "hidden lg:flex" : "hidden"}`}
            aria-label={quiz ? "Quiz" : "Chat"}>
            <ChatPanel hidden={quiz !== null} />
            {quiz && <QuizView key={quiz.id} quiz={quiz} onEnd={() => setQuiz(null)} onNew={() => setQuizSetupOpen(true)} />}
          </main>
          {view === "review" && <ReviewView />}
          {view === "progress" && <ProgressView />}
        </div>
        <nav className="flex flex-none border-t border-ink-700 bg-ink-900 lg:hidden" aria-label="Views">
          {PHONE_TABS.map(({ id, label, Icon }) => (
            <button key={id} type="button" aria-current={view === id ? "page" : undefined} onClick={() => setView(id)}
              className={`flex min-h-14 flex-1 flex-col items-center justify-center gap-1 text-[11px] font-semibold ${view === id ? "text-accent-400" : "text-slate-400"}`}>
              <Icon size={20} />
              {label}
            </button>
          ))}
        </nav>
      </div>
      <QuizSetup open={quizSetupOpen} onClose={() => setQuizSetupOpen(false)}
        onStart={(started) => { setQuiz(started); setQuizSetupOpen(false); setView("workspace"); }} />
      <ProfileSheet account={account} open={profileOpen} onClose={() => setProfileOpen(false)} />
      {pdf && <PdfViewer target={pdf} onClose={() => setPdf(null)} />}
    </LibraryContext.Provider>
  );
}
