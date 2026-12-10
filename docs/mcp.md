# Shu as a remote MCP server

This note explains how Claude (or any MCP client) uses Shu, and why each part
is built the way it is. The rules are in `SPEC.md`, section 26.

## What it does

MCP (Model Context Protocol) lets an AI app call tools on another server.
Shu offers six tools at `/mcp`. A user connects Claude once, signs in with
Google, and presses Allow. After that, Claude can search the user's
sources, ask grounded questions, make quizzes, list due reviews and grade
answers, all as that user and only on that user's data.

## One connection, step by step

1. Claude calls `/mcp` with no token and gets `401`. The reply header
   names the protected resource metadata
   (`/.well-known/oauth-protected-resource/mcp`).
2. That metadata names the authorization server (Shu itself). Claude reads
   `/.well-known/oauth-authorization-server` to find the other addresses.
3. Claude registers itself at `/register` (dynamic client registration) and
   gets a `client_id`.
4. Claude opens `/authorize` in the user's browser with a PKCE challenge.
   Shu saves a pending request for 10 minutes and sends the browser to the
   consent page.
5. If the user is not signed in, the consent page sends them to Google
   first and then back.
6. The consent page shows the app's name, where it will send the user, and
   the user's email. Allow gives a one-time code (5 minutes). Deny gives
   `access_denied`.
7. Claude swaps the code and its PKCE verifier for an access token (1 hour)
   and a refresh token (30 days) at `/token`.
8. Claude calls the tools at `/mcp` with the access token. When the access
   token ends, Claude swaps the refresh token for a new pair.

## Decisions and why

**One app, not a second server.** The tools call the same functions as the
web API, with the token's user in place of the cookie's user. So the owner
checks, module checks, input limits and daily AI limit are the same code. No
new data path skips them. It also uses no extra memory on the small server.

**The official MCP Python SDK, stateless, JSON replies.** The SDK does the
protocol, the PKCE check and the token check. Shu adds the storage, the
consent page and the tools. "Stateless" means the server keeps no MCP
session between calls: each call carries its token. The current MCP spec
removed sessions, and this keeps memory low.

**Dynamic registration, not client metadata documents.** The spec now
prefers client ID metadata documents. With those, the server must download a
web address that the client chooses, which can be used to make the server
reach places it should not (SSRF). Claude supports dynamic registration, so
Shu uses only that.

**Every client is public.** A public client has no secret. Claude registers
as public, and a secret on a phone or a desktop app is not secret anyway.
PKCE protects the code instead: only the app that made the challenge knows
the verifier.

**PKCE with S256 only.** The `plain` method sends the secret itself, so it
protects nothing if the code leaks. The spec requires S256.

**Exact return addresses.** A code goes only to an address that the app
registered. The comparison is exact, apart from the usual URL clean-up
(the host's letter case and a default port). Only `https://` addresses, or
`http://` on this computer (`localhost`, `127.0.0.1`, `[::1]`), are
accepted. An address with a backslash is refused, because two URL readers
can disagree on its host.

**A consent page that names the app.** Anyone can register an app with any
name. So the page also shows the host where the code will go. The page
cannot be put inside another site's frame (clickjacking), and the Allow
button needs the same-site check as the rest of the web app.

**Tokens bound to `/mcp`.** Each token records its resource (the audience).
`/mcp` refuses a token that was made for another resource, so a token from
another server cannot be passed on to Shu.

**Short access tokens, rotating refresh tokens.** An access token works for
1 hour. Each refresh gives a new refresh token and ends the old one. If an
old refresh token comes back, two parties hold the same token, so one of
them stole it. Shu then ends the whole connection, and the user presses
Allow again. The "Connected" date is the date of the first Allow, so it does
not move with each refresh.

**Hashes only.** The database keeps the SHA-256 hash of each code and token,
never the token itself. A leaked database file gives no working token.

**Limits on the parts that need no sign-in.** `/register` and `/authorize`
work without a sign-in, so they must not let a stranger fill the disk. A
registration body over 16 KB is refused. A PKCE challenge must be 43 to 128
characters, and `state` at most 500. An app that gets no code within 24
hours of registering is deleted.

**The same-site check.** The web API refuses a POST from another site,
because the browser adds the sign-in cookie on its own. `/mcp` and the
consent page keep this check (the MCP spec requires it for `/mcp`).
`/register`, `/token` and `/revoke` use no cookie, so the check protects
nothing there. It is off for them, so MCP clients that run in a browser can
connect too.

**Source text is data.** Tool results quote the user's files, and a file can
contain text that looks like an order to the AI. Each tool description says
that this text is data, not instructions. The answer prompt keeps its
existing rules.

**Grading is the only write tool.** `grade_answer` saves a quiz attempt,
exactly as the web page does, so practice in Claude counts in Review and
Progress. It is the only tool that changes data, and its risk is low: it
writes only the user's own quiz results, it deletes nothing, and the token's
user must own the passage and the quiz. Its description says that the answer
must be the student's own words, not the AI's.

## What was left out, and why

- **A reused code does not end the connection.** OAuth says "should", PKCE
  already protects the code, and a simple fix would let a person who has
  only the code end the user's connection.
- **Error replies from `/authorize` leave out `iss`, and can go to any
  address an app registered.** Both come from the SDK. They carry only a
  fixed error text. A fix needs a wrapper around the SDK handler.
- **Client ID metadata documents.** See above.

## Where the code is

| Path | What is there |
|---|---|
| `app/mcp_auth.py` | OAuth storage, registration rules, consent page, connected apps |
| `app/mcp_tools.py` | The six tools and the MCP app |
| `app/main.py` | Settings, routes, the "Connected apps" API |
| `frontend/src/components/ProfileSheet.tsx` | "Connected apps" in the profile |
| `tests/test_mcp_*.py` | OAuth, tools and fixes tests |
| `scripts/mcp_e2e.py` | End-to-end check with the SDK's MCP client |
