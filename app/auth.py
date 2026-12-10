"""Sign in with Google (OpenID Connect). The session cookie holds only the user ID."""
import os

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from app import learning

oauth = OAuth()
oauth.register(
    name="google",
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_id=os.getenv("GOOGLE_CLIENT_ID"),
    client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),
    client_kwargs={"scope": "openid email profile"},
)

router = APIRouter()


def session_user_id(request: Request) -> str | None:
    """The signed-in user's ID, or None. A deleted account's cookie no longer works."""
    user_id = request.session.get("user_id")
    if user_id and learning.get_user(request.app.state.db_path, user_id):
        return user_id
    return None


@router.get("/auth/login", include_in_schema=False)
async def login(request: Request):
    return await oauth.google.authorize_redirect(request, request.url_for("auth_callback"))


@router.get("/auth/callback", include_in_schema=False)
async def auth_callback(request: Request) -> RedirectResponse:
    # A consent page (MCP sign-in, SPEC 26.10) that sent the user here; only that address is kept.
    # Removed first, so a failed or cancelled sign-in does not keep it (SPEC 26.33).
    after = request.session.pop("after_sign_in", "")
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError:
        return RedirectResponse("/?signin=failed", status_code=303)
    info = token.get("userinfo") or {}
    if not info.get("sub") or not info.get("email") or not info.get("email_verified"):
        return RedirectResponse("/?signin=failed", status_code=303)
    user_id = learning.get_or_create_user(
        request.app.state.db_path, info["sub"], info["email"], info.get("name"),
        info.get("picture"),
    )
    request.session.clear()  # a new session on every sign-in
    request.session["user_id"] = user_id
    return RedirectResponse(after if after.startswith("/oauth/consent?") else "/", status_code=303)


@router.post("/auth/logout", status_code=204)
def logout(request: Request) -> Response:
    request.session.clear()
    return Response(status_code=204)
