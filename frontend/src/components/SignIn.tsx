import { GoogleIcon, LogoTile } from "./Icons";
import { ScoreBadge } from "./GradingCard";
import { Brand } from "./TopBar";

export function SignIn({ failed, wait }: { failed: boolean; wait: boolean }) {
  return (
    <div className="flex min-h-full flex-col">
      <header className="flex h-16 flex-none items-center justify-between gap-4 border-b border-ink-700 px-6 sm:px-8">
        <Brand />
        <span className="hidden text-xs font-medium text-slate-400 sm:block">Answers come only from your sources</span>
      </header>
      <main className="mx-auto grid w-full max-w-6xl flex-1 items-center gap-16 px-6 py-16 sm:px-8 lg:grid-cols-2" aria-labelledby="signin-title">
        <div>
          <p className="font-display text-sm font-bold tracking-[0.2em] text-accent-400">習 · SHŪ · TO LEARN BY PRACTICE</p>
          <h1 id="signin-title" className="mt-5 font-display text-5xl leading-[1.02] font-extrabold tracking-tight text-white sm:text-6xl">
            Learn from your own material.
          </h1>
          <p className="mt-6 max-w-md text-lg leading-relaxed text-slate-300">
            Add your PDFs, notes, web pages and videos. Shu answers only from them and shows the exact passage. Then it quizzes
            you until it sticks.
          </p>
          {failed && (
            <p className="mt-6 max-w-md rounded-lg border border-wrong/30 bg-wrong/10 px-4 py-3 text-sm text-wrong" role="alert">
              Sign-in did not work. Use a Google account with a verified email address, then try again.
            </p>
          )}
          {wait && (
            <p className="mt-6 max-w-md rounded-lg border border-wrong/30 bg-wrong/10 px-4 py-3 text-sm text-wrong" role="alert">
              This Google account was deleted recently. You can make a new account 30 days after the deletion.
            </p>
          )}
          {/* A full page load, not fetch: the server redirects to Google. */}
          <a href="/auth/login" className="mt-10 inline-flex h-12 items-center gap-3 rounded-xl bg-white px-5 text-[15px] font-bold text-ink-900 hover:bg-slate-100">
            <GoogleIcon /> Sign in with Google
          </a>
          <p className="mt-4 text-xs text-slate-400">
            By signing in you agree to the <a href="/terms" className="underline hover:text-white">Terms of use</a> and the{" "}
            <a href="/privacy" className="underline hover:text-white">Privacy policy</a>.
          </p>
        </div>
        <div className="relative" aria-label="Example of an answer and a graded quiz question">
          <div className="absolute -inset-6 rounded-3xl bg-accent-500/5 blur-2xl" aria-hidden="true" />
          <div className="relative space-y-4 rounded-2xl border border-ink-600 bg-ink-900 p-6 shadow-2xl">
            <p className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-tr-sm border border-ink-600 bg-ink-700 px-4 py-2.5 text-sm text-slate-100">
              What does ATP synthase do?
            </p>
            <div className="flex gap-3">
              <LogoTile small />
              <div className="text-sm leading-relaxed text-slate-200">
                <p>It lets protons flow back into the matrix and uses that flow to join ADP and phosphate into <strong className="text-white">ATP</strong>.</p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <span className="inline-flex items-center rounded-md border border-accent-500/40 bg-accent-500/10 px-2.5 py-1 text-xs font-semibold text-accent-400">1 · Ch4.pdf, page 14</span>
                  <span className="inline-flex items-center rounded-md border border-ink-600 bg-ink-800 px-2.5 py-1 text-xs font-semibold text-slate-300">2 · Crash course video</span>
                </div>
              </div>
            </div>
            <div className="panel-card p-4">
              <div className="flex items-center justify-between gap-3">
                <span className="text-xs font-semibold text-slate-400">Quiz · question 2 of 5</span>
                <ScoreBadge score={2} />
              </div>
              <p className="mt-2 text-sm font-semibold text-white">Which molecule is the final electron acceptor?</p>
              <p className="mt-1 text-sm text-slate-300">Oxygen, which becomes water.</p>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
