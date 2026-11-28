# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

"""A fake OIDC provider, for the tests of testsuit.auth and to try the login without a Keycloak: discovery, JWKS,
an authorization page with one button per test user, the token endpoint (authorization code with PKCE, refresh),
end session and revocation.

In the tests: ``FakeIssuer().transport()`` is an httpx transport answering as the provider. To try it in a browser::

    python tests/fake_oidc.py 8655        # then in testsuit.toml: [auth] issuer = "http://127.0.0.1:8655"

Never for production: anybody can log in as anybody.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from fastapi import Request
from cryptography.hazmat.primitives.asymmetric import rsa

USERS = {
    "gina": {"name": "Gina Guest", "roles": ["lab-viewer", "zoneL-data"]},
    "eddy": {"name": "Eddy Editor", "roles": ["lab-editor", "zoneL-data", "offline_access"]},
    "ada": {"name": "Ada Admin", "roles": ["lab-admin", "lab-editor"]},
    "nora": {"name": "Nora Nobody", "roles": ["other-app"]},
}
CLIENT_ID = "testsuit"
CLIENT_SECRET = "s3cret"


class FakeIssuer:
    def __init__(self, issuer: str = "https://sso.test/realms/lab", lifetime: int = 300) -> None:
        self.issuer = issuer
        self.lifetime = lifetime
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "k1"
        self.codes: dict[str, dict] = {}
        self.refresh_tokens: dict[str, str] = {}
        self.revoked: set[str] = set()
        self.calls: list[str] = []

    # ── tokens ───────────────────────────────────────────────────────

    def jwks(self) -> dict:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}]}

    def sign(self, claims: dict, key=None, kid: str | None = None) -> str:
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": kid or self.kid})

    def access_token(self, username: str, audience: str = CLIENT_ID, lifetime: int | None = None, **extra) -> str:
        now = int(time.time())
        user = USERS.get(username, {"name": username, "roles": []})
        claims = {"iss": self.issuer, "sub": f"id-{username}", "aud": [audience, "account"], "azp": CLIENT_ID,
                  "iat": now, "exp": now + (self.lifetime if lifetime is None else lifetime), "typ": "Bearer",
                  "preferred_username": username, "name": user["name"], "email": f"{username}@lab.test",
                  "realm_access": {"roles": ["offline_access"]},
                  "resource_access": {CLIENT_ID: {"roles": user["roles"]}}, **extra}
        return self.sign(claims)

    def id_token(self, username: str, nonce: str | None) -> str:
        now = int(time.time())
        return self.sign({"iss": self.issuer, "sub": f"id-{username}", "aud": CLIENT_ID, "iat": now,
                          "exp": now + self.lifetime, "nonce": nonce, "preferred_username": username})

    def tokens(self, username: str, nonce: str | None = None) -> dict:
        refresh = secrets.token_urlsafe(16)
        self.refresh_tokens[refresh] = username
        return {"access_token": self.access_token(username), "refresh_token": refresh, "token_type": "Bearer",
                "expires_in": self.lifetime, "id_token": self.id_token(username, nonce)}

    def issue_code(self, username: str, params: dict) -> str:
        code = secrets.token_urlsafe(16)
        self.codes[code] = {"user": username, **params}
        return code

    # ── the endpoints ────────────────────────────────────────────────

    def discovery(self) -> dict:
        i = self.issuer
        return {"issuer": i, "authorization_endpoint": f"{i}/protocol/openid-connect/auth",
                "token_endpoint": f"{i}/protocol/openid-connect/token", "jwks_uri": f"{i}/protocol/openid-connect/certs",
                "end_session_endpoint": f"{i}/protocol/openid-connect/logout",
                "revocation_endpoint": f"{i}/protocol/openid-connect/revoke",
                "code_challenge_methods_supported": ["S256"]}

    def token_endpoint(self, form: dict, basic: tuple[str, str] | None) -> tuple[int, dict]:
        if basic != (CLIENT_ID, CLIENT_SECRET):
            return 401, {"error": "unauthorized_client"}
        if form.get("grant_type") == "authorization_code":
            entry = self.codes.pop(form.get("code", ""), None)
            if entry is None or entry.get("redirect_uri") != form.get("redirect_uri"):
                return 400, {"error": "invalid_grant", "error_description": "Code not valid"}
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()
                                                 ).rstrip(b"=").decode()
            if challenge != entry.get("code_challenge"):
                return 400, {"error": "invalid_grant", "error_description": "PKCE verification failed"}
            return 200, self.tokens(entry["user"], entry.get("nonce"))
        if form.get("grant_type") == "refresh_token":
            token = form.get("refresh_token", "")
            username = self.refresh_tokens.pop(token, None)
            if username is None or token in self.revoked:
                return 400, {"error": "invalid_grant", "error_description": "Session not active"}
            return 200, self.tokens(username)
        return 400, {"error": "unsupported_grant_type"}

    def handle(self, request: httpx.Request) -> httpx.Response:
        """An httpx MockTransport handler: the provider's back channel (what testsuit calls)."""
        path = request.url.path
        self.calls.append(path)
        base = urlsplit(self.issuer).path
        if path == f"{base}/.well-known/openid-configuration":
            return httpx.Response(200, json=self.discovery())
        if path.endswith("/certs"):
            return httpx.Response(200, json=self.jwks())
        if path.endswith("/token") or path.endswith("/revoke"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            basic = None
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("basic "):
                user, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
                basic = (user, pw)
            if path.endswith("/revoke"):
                self.revoked.add(form.get("token", ""))
                return httpx.Response(200)
            status, body = self.token_endpoint(form, basic)
            return httpx.Response(status, json=body)
        return httpx.Response(404, json={"error": "not found"})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


def serve(port: int) -> None:  # pragma: no cover - a tool to try the login by hand
    """The fake provider on http://127.0.0.1:<port>, its authorization page offering the test users."""
    import html

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, RedirectResponse, Response

    fake = FakeIssuer(f"http://127.0.0.1:{port}")
    app = FastAPI()

    @app.get("/protocol/openid-connect/auth")
    async def authorize(request: Request, user: str | None = None):
        params = dict(request.query_params)
        if user:
            params.pop("user")
            code = fake.issue_code(user, params)
            return RedirectResponse(f"{params['redirect_uri']}?{urlencode({'code': code, 'state': params['state']})}")
        buttons = "".join(f"<p><a href='?{html.escape(urlencode({**params, 'user': u}))}'>Log in as {html.escape(d['name'])}"
                          f"</a> <small>({', '.join(d['roles'])})</small></p>" for u, d in USERS.items())
        return HTMLResponse(f"<!doctype html><body style='font-family:system-ui;margin:3em'><h2>Fake OIDC provider</h2>{buttons}")

    @app.get("/protocol/openid-connect/logout")
    async def logout(post_logout_redirect_uri: str = "/"):
        return RedirectResponse(post_logout_redirect_uri)

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def back_channel(path: str, request: Request):
        r = fake.handle(httpx.Request(request.method, str(request.url), headers=request.headers.raw,
                                      content=await request.body()))
        return Response(r.content, status_code=r.status_code, media_type="application/json")

    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":  # pragma: no cover
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8655)
