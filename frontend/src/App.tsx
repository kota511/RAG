import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { forgetChunks, LibraryContext, ModulesContext, moduleQuery, type Library, type PdfTarget } from "./library";
import type { Account, DocumentSummary, DueResponse, Module, ProgressItem, StoredQuiz } from "./types";

const MODULE_KEY = "shu.module";

// Phones show one view at a time; "sources" is the source list on its own.
const PHONE_TABS: { id: View | "sources"; label: string; Icon: typeof ChatIcon }[] = [
  { id: "sources", label: "Sources", Icon: FileTextIcon },
  { id: "workspace", label: "Workspace", Icon: ChatIcon },
  { id: "review", label: "Review", Icon: RetryIcon },
  { id: "progress", label: "Progress", Icon: ChartIcon },
];

/** The view and quiz that an address hash names. An unknown hash is the workspace. */
function parseHash(hash: string): { view: View | "sources"; quizId?: string } {
  const quiz = /^#\/quiz\/([^/]+)$/.exec(hash);
  if (quiz) {
    try {
      return { view: "workspace", quizId: decodeURIComponent(quiz[1]) };
    } catch {
      return { view: "workspace" };  // a link that cannot be decoded
    }
  }
  const view = /^#\/(review|progress|sources)$/.exec(hash);
  return { view: view ? (view[1] as View | "sources") : "workspace" };
}

export function App() {
  // undefined: still checking the session; null: signed out.
  const [account, setAccount] = useState<Account | null | undefined>(undefined);
  const [loadFailed, setLoadFailed] = useState(false);  // the first account request failed (not 401)
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [progress, setProgress] = useState<ProgressItem[]>([]);
  const [dueCount, setDueCount] = useState<number | null>(null);
  const [documentsError, setDocumentsError] = useState("");
  const [profileOpen, setProfileOpen] = useState(false);
  const [pdf, setPdf] = useState<PdfTarget | null>(null);
  const [hash, setHash] = useState(location.hash);
  const { view, quizId } = parseHash(hash);
  const [quizError, setQuizError] = useState("");
  const reviewOpened = useRef(false);  // Review stays mounted (hidden) after its first open, so it keeps its state
  if (view === "review") reviewOpened.current = true;
  const [quizSetupOpen, setQuizSetupOpen] = useState(false);
  const [quiz, setQuiz] = useState<Quiz | null>(null);

  const [modules, setModules] = useState<Module[]>([]);
  const [moduleId, setModuleIdState] = useState<string | null>(() => localStorage.getItem(MODULE_KEY));
  const moduleRef = useRef(moduleId);  // read by loadProgress, so a module change does not rebuild it
  moduleRef.current = moduleId;

  const loadAccount = useCallback(() => api<Account>("GET", "/account").then(setAccount), []);
  const loadProgress = useCallback(async () => {
    const scope = moduleRef.current;
    api<DueResponse>("GET", `/due?limit=1${moduleQuery(scope)}`).then((due) => { if (scope === moduleRef.current) setDueCount(due.due_count); }, () => null);
    const rows = await api<ProgressItem[]>("GET", `/progress${moduleQuery(scope, true)}`);
    if (scope === moduleRef.current) setProgress(rows);  // a reply for an earlier module choice is ignored
  }, []);
  const setModuleId = useCallback((id: string | null) => {
    if (id) localStorage.setItem(MODULE_KEY, id);
    else localStorage.removeItem(MODULE_KEY);
    moduleRef.current = id;
    setModuleIdState(id);
    loadProgress().catch(() => null);
  }, [loadProgress]);
  // A failed request keeps the old list: the modules only group the page.
  const loadModules = useCallback(async () => {
    try {
      const list = await api<Module[]>("GET", "/modules");
      if (!Array.isArray(list)) return;
      setModules(list);
      if (moduleRef.current && !list.some((item) => item.module_id === moduleRef.current)) {  // deleted or gone
        localStorage.removeItem(MODULE_KEY);
        moduleRef.current = null;
        setModuleIdState(null);
      }
    } catch { /* no modules shown */ }
  }, []);
  const reload = useCallback(async () => {
    // Progress, the due count and usage only decorate the page: if one fails, the rest still shows.
    // Progress waits for the modules, so a saved module that is gone is dropped first and progress is asked once.
    loadModules().then(loadProgress).catch(() => null);
    loadAccount().catch(() => null);
    try {
      const documents = await api<DocumentSummary[]>("GET", "/documents");
      setDocuments(documents);
      setDocumentsError("");
      return documents;
    } catch (error) {
      setDocumentsError((error as Error).message);
    }
  }, [loadAccount, loadProgress, loadModules]);

  const start = useCallback(() => {
    setLoadFailed(false);
    loadAccount()
      .then(() => {
        if (location.search) history.replaceState(null, "", "/");  // drop ?signin=failed
        return reload();
      })
      .catch(() => setLoadFailed(true));  // a 401 shows the sign-in screen instead: whenSignedOut set the account to null
  }, [loadAccount, reload]);
  useEffect(() => {
    forgetChunks();
    whenSignedOut(() => setAccount(null));
    start();
  }, [start]);

  useEffect(() => {
    const onHashChange = () => {
      setHash(location.hash);
      // Back to the workspace leaves the quiz; Forward loads it again from the server.
      const next = parseHash(location.hash);
      if (next.view === "workspace" && !next.quizId) setQuiz(null);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  // A quiz link that is not the running quiz (a reload, or a pasted link): load it from the server.
  useEffect(() => {
    if (!quizId || quiz?.quizId === quizId) {
      setQuizError("");
      return;
    }
    let stale = false;
    api<StoredQuiz>("GET", `/quiz/${encodeURIComponent(quizId)}`).then(
      (stored) => {
        if (stale) return;
        setQuizError("");
        setQuiz({ quizId: stored.quiz_id, documentIds: stored.document_ids, about: "saved quiz", questions: stored.questions });
      },
      (error: Error & { status?: number }) => {
        if (!stale) setQuizError(error.status === 404 ? "This quiz was not found." : error.message);
      },
    );
    return () => { stale = true; };
  }, [quizId, quiz?.quizId]);

  const library = useMemo<Library>(
    () => ({ documents, progress, dueCount, reload, loadProgress, openPdf: setPdf }),
    [documents, progress, dueCount, reload, loadProgress],
  );
  const moduleState = useMemo(
    () => ({ modules, moduleId, setModuleId }),
    [modules, moduleId, setModuleId],
  );

  if (account === undefined) {
    if (!loadFailed) return <div className="h-full bg-ink-950" />;
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 bg-ink-950 px-6 text-center">
        <p className="text-sm text-slate-300">Shu could not load. Check your connection.</p>
        <button type="button" className="btn-secondary" onClick={start}>Try again</button>
      </div>
    );
  }
  if (account === null) {
    const signin = new URLSearchParams(location.search).get("signin");
    return <SignIn failed={signin === "failed"} wait={signin === "wait"} />;
  }

  const workspace = view === "workspace" || view === "sources";  // desktop shows the sources beside the workspace
  // A tab click adds a history entry, so the browser Back button returns to the view before.
  const go = (target: View | "sources") => {
    location.hash = target === "workspace" ? (quiz ? `#/quiz/${quiz.quizId}` : "#/") : `#/${target}`;
  };
  return (
    <LibraryContext.Provider value={library}>
    <ModulesContext.Provider value={moduleState}>
      <div className="flex h-full flex-col overflow-hidden">
        <TopBar account={account} view={workspace ? "workspace" : view} onView={go}
          onProfile={() => { setProfileOpen(true); loadAccount().catch(() => null); }} />
        {documentsError && <p className="border-b border-wrong/30 bg-wrong/10 px-6 py-2 text-sm text-wrong" role="alert">{documentsError}</p>}
        <div className="relative flex min-h-0 flex-1">
          {/* The source list first, so saved citations can show their file names. */}
          <SourcesPanel phoneOpen={view === "sources"} onQuiz={() => setQuizSetupOpen(true)} />
          {/* The chat and a running quiz stay mounted, so switching views loses neither. */}
          <main className={`min-w-0 flex-1 flex-col bg-ink-900 ${view === "workspace" ? "flex" : view === "sources" ? "hidden lg:flex" : "hidden"}`}
            aria-label={quiz && !quizError ? "Quiz" : "Chat"}>
            <ChatPanel hidden={quiz !== null || !!quizId} />
            {quizError ? (
              <div className="m-auto max-w-sm space-y-4 px-6 text-center">
                <p className="text-sm text-slate-300">{quizError}</p>
                <button type="button" className="btn-secondary" onClick={() => { location.hash = "#/"; }}>Back to the workspace</button>
              </div>
            ) : quiz && <QuizView key={quiz.quizId} quiz={quiz} onEnd={() => { setQuiz(null); location.hash = "#/"; }} onNew={() => setQuizSetupOpen(true)} />}
          </main>
          {reviewOpened.current && <div hidden={view !== "review"} className="contents"><ReviewView active={view === "review"} /></div>}
          {view === "progress" && <ProgressView />}
        </div>
        <nav className="flex flex-none border-t border-ink-700 bg-ink-900 lg:hidden" aria-label="Views">
          {PHONE_TABS.map(({ id, label, Icon }) => (
            <button key={id} type="button" aria-current={view === id ? "page" : undefined} onClick={() => go(id)}
              className={`flex min-h-14 flex-1 flex-col items-center justify-center gap-1 text-[11px] font-semibold ${view === id ? "text-accent-400" : "text-slate-400"}`}>
              <Icon size={20} />
              <span>
                {label}
                {id === "review" && !!dueCount && (
                  <span className="ml-1 rounded-full bg-accent-500/15 px-1.5 py-0.5 text-[11px] font-semibold text-accent-400"
                    aria-label={`${dueCount} due`}>{dueCount}</span>
                )}
              </span>
            </button>
          ))}
        </nav>
      </div>
      <QuizSetup open={quizSetupOpen} onClose={() => setQuizSetupOpen(false)}
        onStart={(started) => { setQuiz(started); setQuizSetupOpen(false); location.hash = `#/quiz/${started.quizId}`; }} />
      <ProfileSheet account={account} open={profileOpen} onClose={() => setProfileOpen(false)} />
      {pdf && <PdfViewer target={pdf} onClose={() => setPdf(null)} />}
    </ModulesContext.Provider>
    </LibraryContext.Provider>
  );
}
