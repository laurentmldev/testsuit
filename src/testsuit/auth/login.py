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

"""The login of the testsuit server (the "backend for frontend" of OAuth for browser-based apps): the server logs
the user in with the OIDC provider and keeps the tokens; the browser only holds an HttpOnly session cookie.

- ``/app/auth/login``: to the provider (Authorization Code flow, PKCE S256, state and nonce);
- ``/app/auth/callback``: the code exchanged for the tokens (with the client secret), the ID token checked, the
  session opened (cookie ``testsuit_session``: HttpOnly, SameSite=Lax, Secure over https);
- every request: the session's access token, refreshed when it is about to expire, passed on to tsqd;
- ``/app/auth/logout``: the session dropped, the refresh token revoked, the provider's logout page.

A request with a session cookie that changes something (POST, PUT, PATCH, DELETE) must carry ``X-Testsuit: 1``
(the UI sets it on every call): another site cannot set it, so it cannot use the cookie (CSRF). Scripts send a
bearer token instead (a service account of the provider, ``Authorization: Bearer``), checked like tsqd checks it.
Sessions live in memory: restarting testsuit logs everybody out, and no token is ever written to disk.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

from fastapi import Request

from testsuit.auth import AuthSettings, User, user_of
from testsuit.auth.guard import AuthRefused
from testsuit.auth.oidc import Provider, ProviderError, TokenError, unverified_exp

log = logging.getLogger("testsuit.auth")

COOKIE = "testsuit_session"
LOGIN_COOKIE = "testsuit_login"
CSRF_HEADER = "x-testsuit"
REFRESH_MARGIN = 30.0
LOGIN_WAIT = 600.0                  # a login started and not finished within 10 minutes is forgotten
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Session:
    id: str
    user: User
    access_token: str
    refresh_token: str | None
    id_token: str | None
    access_exp: float
    last_seen: float = field(default_factory=time.time)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)


@dataclass
class PendingLogin:
    state: str
    nonce: str
    verifier: str
    challenge: str
    next: str
    at: float = field(default_factory=time.time)


class Sessions:
    """The sessions of the logged-in users, and the logins under way, in memory."""

    def __init__(self, settings: AuthSettings, provider: Provider) -> None:
        self.settings, self.provider = settings, provider
        self._sessions: dict[str, Session] = {}
        self._pending: dict[str, PendingLogin] = {}
        self._lock = threading.Lock()

    # ── logins ───────────────────────────────────────────────────────

    def start(self, next_url: str) -> PendingLogin:
        from testsuit.auth.oidc import pkce_pair
        verifier, challenge = pkce_pair()
        pending = PendingLogin(secrets.token_urlsafe(24), secrets.token_urlsafe(24), verifier, challenge, next_url)
        now = time.time()
        with self._lock:
            self._pending = {k: p for k, p in self._pending.items() if now - p.at < LOGIN_WAIT}
            self._pending[pending.state] = pending
        return pending

    def finish(self, state: str, code: str, redirect_uri: str) -> tuple[Session, str]:
        """(the session opened, the page to go back to) of the provider's answer; TokenError when it is not valid."""
        with self._lock:
            pending = self._pending.pop(state, None)
        if pending is None or time.time() - pending.at > LOGIN_WAIT:
            raise TokenError("this login is unknown or too old: log in again")
        tokens = self.provider.exchange(code, redirect_uri, pending.verifier)
        if tokens.get("id_token"):
            self.provider.verify(tokens["id_token"], audience=self.settings.client_id, nonce=pending.nonce)
        session = self._open(tokens)
        return session, pending.next

    def _user(self, access_token: str) -> User:
        return user_of(self.provider.verify(access_token), self.settings)

    def _open(self, tokens: dict) -> Session:
        access = tokens.get("access_token")
        if not access:
            raise TokenError("the provider gave no access token")
        user = self._user(access)
        session = Session(secrets.token_urlsafe(32), user, access, tokens.get("refresh_token"), tokens.get("id_token"),
                          unverified_exp(access))
        with self._lock:
            self._sessions[session.id] = session
        log.info(f"login: {user.username} ({user.role or 'no app role'}; OIDC roles {', '.join(user.oidc_roles) or 'none'})")
        return session

    # ── sessions ─────────────────────────────────────────────────────

    def get(self, sid: str | None) -> Session | None:
        if not sid:
            return None
        now = time.time()
        with self._lock:
            session = self._sessions.get(sid)
            if session and now - session.last_seen > self.settings.idle_seconds():
                self._sessions.pop(sid, None)
                return None
            if session:
                session.last_seen = now
            return session

    def drop(self, sid: str | None) -> Session | None:
        with self._lock:
            return self._sessions.pop(sid or "", None)

    async def fresh(self, session: Session) -> Session | None:
        """The session with an access token valid for a while more (refreshed if needed); None: it ended."""
        if session.access_exp - time.time() > REFRESH_MARGIN:
            return session
        async with session.lock:
            if session.access_exp - time.time() > REFRESH_MARGIN:
                return session
            if not session.refresh_token:
                self.drop(session.id)
                return None
            try:
                tokens = await asyncio.to_thread(self.provider.refresh, session.refresh_token)
                user = await asyncio.to_thread(self._user, tokens["access_token"])
            except (TokenError, ProviderError, KeyError) as e:
                log.info(f"session of {session.user.username} ended: {e}")
                self.drop(session.id)
                return None
            session.access_token, session.access_exp = tokens["access_token"], unverified_exp(tokens["access_token"])
            session.refresh_token = tokens.get("refresh_token") or session.refresh_token
            session.id_token = tokens.get("id_token") or session.id_token
            session.user = user
            return session


def cookie_of(scope, name: str) -> str | None:
    from http.cookies import SimpleCookie
    for key, value in scope.get("headers", []):
        if key == b"cookie":
            jar = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
            except Exception:
                continue
            if name in jar:
                return jar[name].value
    return None


def header_of(scope, name: str) -> str | None:
    key = name.lower().encode()
    for k, v in scope.get("headers", []):
        if k == key:
            return v.decode("latin-1")
    return None


def bearer_of(scope) -> str | None:
    auth = header_of(scope, "authorization") or ""
    kind, _, token = auth.partition(" ")
    return token.strip() if kind.lower() == "bearer" and token.strip() else None


def bearer_authenticator(settings: AuthSettings, provider: Provider):
    """authenticate() of tsqd (and of scripts calling testsuit): the bearer token, checked; no token: None (401
    for a route that needs a user); a token that is not valid: refused (401)."""
    async def authenticate(scope) -> User | None:
        token = bearer_of(scope)
        if token is None:
            return None
        try:
            claims = await asyncio.to_thread(provider.verify, token)
        except TokenError as e:
            raise AuthRefused(401, f"token refused: {e}") from e
        return user_of(claims, settings)
    return authenticate


class Login:
    """The login of the testsuit server: its sessions, its routes, and authenticate() for its Guard."""

    def __init__(self, settings: AuthSettings, provider: Provider, public_url: str) -> None:
        self.settings, self.provider = settings, provider
        self.sessions = Sessions(settings, provider)
        self.public_url = public_url.rstrip("/")
        self.bearer = bearer_authenticator(settings, provider)

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url}/app/auth/callback"

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def cookie_path(self) -> str:
        return urlsplit(self.public_url).path or "/"

    def session_of(self, scope) -> Session | None:
        return self.sessions.get(cookie_of(scope, COOKIE))

    async def authenticate(self, scope) -> User | None:
        """The user of a request: its bearer token (scripts), else its session (the browser); the access token to
        pass on to tsqd in scope["state"]["access_token"]."""
        if bearer_of(scope):
            user = await self.bearer(scope)
            scope.setdefault("state", {})["access_token"] = bearer_of(scope)
            return user
        session = self.session_of(scope)
        if session is None:
            return None
        session = await self.sessions.fresh(session)
        if session is None:
            return None
        if scope.get("method") in UNSAFE and header_of(scope, CSRF_HEADER) != "1":
            raise AuthRefused(403, "a change made with the session cookie needs the X-Testsuit: 1 header (CSRF)")
        scope.setdefault("state", {})["access_token"] = session.access_token
        return session.user

    def add_routes(self, app) -> None:
        from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

        def safe_next(value: str | None) -> str:
            # only a page of this app (no open redirect): a relative path, or a URL under public_url
            value = value or ""
            if value.startswith(self.public_url + "/") or (value.startswith("/") and not value.startswith("//")):
                return value
            return f"{self.public_url}/ui/"

        def set_cookie(response, name: str, value: str, max_age: int | None = None) -> None:
            response.set_cookie(name, value, max_age=max_age, path=self.cookie_path, httponly=True,
                                secure=self.secure, samesite="lax")

        @app.get("/app/auth/login", include_in_schema=False)
        async def login(next: str | None = None):  # noqa: A002
            pending = self.sessions.start(safe_next(next))
            try:
                target = await asyncio.to_thread(self.provider.authorize_url, self.redirect_uri, pending.state,
                                                 pending.nonce, pending.challenge)
            except ProviderError as e:
                return HTMLResponse(page("The login provider does not answer", str(e)), status_code=503)
            response = RedirectResponse(target, status_code=302)
            set_cookie(response, LOGIN_COOKIE, pending.state, max_age=int(LOGIN_WAIT))
            return response

        @app.get("/app/auth/callback", include_in_schema=False)
        async def callback(request: Request, state: str = "", code: str = "", error: str = "",
                           error_description: str = ""):
            if error:
                return HTMLResponse(page("Login refused", error_description or error, retry=True), status_code=403)
            if not state or request.cookies.get(LOGIN_COOKIE) != state:
                return HTMLResponse(page("Login not recognised", "this login was not started from this browser: "
                                         "log in again", retry=True), status_code=400)
            try:
                session, next_url = await asyncio.to_thread(self.sessions.finish, state, code, self.redirect_uri)
            except (TokenError, ProviderError) as e:
                return HTMLResponse(page("Login failed", str(e), retry=True), status_code=401)
            response = RedirectResponse(next_url, status_code=302)
            set_cookie(response, COOKIE, session.id)
            response.delete_cookie(LOGIN_COOKIE, path=self.cookie_path)
            return response

        @app.api_route("/app/auth/logout", methods=["GET", "POST"], include_in_schema=False)
        async def logout(request: Request):
            session = self.sessions.drop(request.cookies.get(COOKIE))
            back = f"{self.public_url}/ui/"
            target = back
            if session is not None:
                log.info(f"logout: {session.user.username}")
                if session.refresh_token:
                    await asyncio.to_thread(self.provider.revoke, session.refresh_token)
                try:
                    target = await asyncio.to_thread(self.provider.logout_url, session.id_token, back) or back
                except ProviderError:
                    pass
            response = RedirectResponse(target, status_code=302) if request.method == "GET" else JSONResponse({"logout": target})
            response.delete_cookie(COOKIE, path=self.cookie_path)
            return response

    def login_redirect(self, path_qs: str):
        from fastapi.responses import RedirectResponse
        return RedirectResponse(f"{self.public_url}/app/auth/login?next={quote(self.public_url + path_qs, safe='')}",
                                status_code=302)


def page(title: str, detail: str, retry: bool = False) -> str:
    import html
    again = '<p><a href="login">Log in again</a></p>' if retry else ""
    return (f"<!doctype html><meta charset='utf-8'><title>testsuit: {html.escape(title)}</title>"
            f"<body style='font-family:system-ui;margin:3em'><h2>{html.escape(title)}</h2>"
            f"<p>{html.escape(detail)}</p>{again}</body>")
