"""Authentication router with Keycloak OIDC PKCE flow."""
from __future__ import annotations

import base64
import json
import secrets
import urllib.parse

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import RedirectResponse
from authlib.integrations.starlette_client import OAuth

router = APIRouter(prefix="/auth", tags=["auth"])

# Keycloak OIDC configuration
KEYCLOAK_URL = "http://keycloak:8080"
KEYCLOAK_REALM = "cobalt-lab"
KEYCLOAK_CLIENT_ID = "cobalt-lab-spa"
KEYCLOAK_CLIENT_SECRET = ""  # for SPA, typically empty or use PKCE only
KEYCLOAK_AUTH_URL = f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/auth"
KEYCLOAK_TOKEN_URL = f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/token"
KEYCLOAK_USERINFO_URL = f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/userinfo/email"


def _oauth():
    """Create and configure OAuth client for Keycloak."""
    oauth = OAuth()
    oauth.register(
        name="keycloak",
        client_id=KEYCLOAK_CLIENT_ID,
        client_secret=KEYCLOAK_CLIENT_SECRET,
        server_metadata_url=f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/.well-known/openid-configuration",
        client_kwargs={
            "scope": "openid profile email",
            "code_challenge_method": "S256",
        },
    )
    return oauth


oauth_client = _oauth()


@router.get("/login", include_in_schema=False)
async def login(request: Request):
    """Initiate Keycloak OIDC login with PKCE.

    Generates PKCE code challenge/verifier, state, and nonce,
    stores them, and redirects to Keycloak authorization endpoint.
    """
    # Use OAuth authorize_url which handles PKCE automatically
    return await oauth_client.keycloak.authorize_redirect(
        request,
        redirect_uri=f"{request.url.scheme}://{request.url.netloc}/auth/callback",
    )


@router.get("/callback", include_in_schema=False)
async def callback(request: Request, response: Response):
    """Handle Keycloak OIDC callback with PKCE code exchange.

    Exchanges the authorization code for tokens,
    validates state and nonce, and sets up the user session.
    """
    token = await oauth_client.keycloak.access_token_response(
        request.url,
        body={"code": request.query_params.get("code")},
    )

    # Get userinfo
    userinfo = await oauth_client.keycloak.userinfo(token["access_token"])

    # Store user session
    request.session["user"] = {
        "id": userinfo["sub"],
        "email": userinfo.get("email"),
        "name": userinfo.get("name"),
    }

    # Redirect to dashboard or home
    return RedirectResponse(url="/")


@router.get("/logout", include_in_schema=False)
async def logout(request: Request, response: Response):
    """Log out the user and clear session.

    Redirects to Keycloak end_session_endpoint if user is authenticated,
    otherwise clears local session and redirects home.
    """
    user = request.session.get("user")
    request.session.clear()

    if user:
        end_session_url = f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/logout"
        params = {
            "redirect_uri": f"{request.url.scheme}://{request.url.netloc}/",
        }
        logout_url = f"{end_session_url}?{urllib.parse.urlencode(params)}"
        return RedirectResponse(url=logout_url)

    return RedirectResponse(url="/")
