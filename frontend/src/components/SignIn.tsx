import { GoogleIcon } from "./Icons";

export function SignIn({ failed }: { failed: boolean }) {
  return (
    <section className="signin" aria-labelledby="signin-title">
      <div className="signin-card">
        <h1 id="signin-title">Study from your own notes.</h1>
        <p>
          Add PDFs, web pages and YouTube videos. Ask questions and get answers with page citations, then practise
          with quizzes that are graded for you and come back when it is time to review.
        </p>
        {failed && (
          <p className="status error" role="alert">
            Sign-in did not work. Use a Google account with a verified email address, then try again.
          </p>
        )}
        {/* A full page load, not fetch: the server redirects to Google. */}
        <a className="primary" href="/auth/login">
          <GoogleIcon />
          Sign in with Google
        </a>
        <p className="meta">
          By signing in, you agree to the <a href="/terms">terms of use</a> and the <a href="/privacy">privacy policy</a>.
        </p>
      </div>
      <div className="sample" aria-label="Example of an answer and a graded quiz question">
        <div className="user"><p>Why do plants need light?</p></div>
        <div className="sample-answer">
          <p>
            Light powers the first stage of photosynthesis. It <mark>splits water and makes ATP and NADPH</mark>, which
            the Calvin cycle then uses to build sugar.
          </p>
          <div className="source-chips"><span className="source-chip">Biology notes, p. 12</span></div>
        </div>
        <div className="sample-quiz">
          <span className="badge score-2">2 of 2</span>
          <span>Quiz: you named both products of the light reactions.</span>
        </div>
      </div>
    </section>
  );
}
