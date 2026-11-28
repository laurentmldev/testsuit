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

"""The OIDC provider of [auth]: its discovery document, its signature keys (JWKS), and the checks of a token.

A token is checked here, on this host: its signature against the provider's keys (fetched once, again when a token
names a key not known yet, at most once a minute), its issuer, audience and dates (60 s of leeway). No call to the
provider per request (no introspection): a disabled user keeps access until their access token expires (5 min by
default in Keycloak), and the testsuit session ends at its next refresh. TLS to the provider is always verified
(ca_file for a company CA).
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from typing import Any

import httpx
import jwt

from testsuit.auth import AuthSettings

LEEWAY = 60
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]
JWKS_MIN_INTERVAL = 60.0
DISCOVERY_TTL = 3600.0


class TokenError(Exception):
    """A token that is not valid (signature, issuer, audience, dates) or cannot be checked."""


class ProviderError(Exception):
    """The provider does not answer, or answers something else than expected."""


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge) of RFC 7636."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class Provider:
    """The OIDC provider of an [auth] section. Its HTTP calls are blocking: call them in a thread from async code."""

    def __init__(self, settings: AuthSettings, client_secret: str | None = None, ca_file: str | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self.client_secret = client_secret
        self._http = httpx.Client(verify=ca_file or True, timeout=10.0, transport=transport)
        self._lock = threading.RLock()
        self._discovery: dict | None = None
        self._discovery_at = 0.0
        self._keys: dict[str, Any] = {}
        self._keys_at = 0.0

    # ── provider documents ───────────────────────────────────────────

    def _get_json(self, url: str) -> dict:
        try:
            r = self._http.get(url)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise ProviderError(f"the OIDC provider does not answer at {url}: {e}") from e

    def discovery(self) -> dict:
        with self._lock:
            if self._discovery is None or time.monotonic() - self._discovery_at > DISCOVERY_TTL:
                doc = self._get_json(f"{self.settings.issuer}/.well-known/openid-configuration")
                if str(doc.get("issuer", "")).rstrip("/") != self.settings.issuer:
                    raise ProviderError(f"the provider says its issuer is '{doc.get('issuer')}', not "
                                        f"'{self.settings.issuer}' (auth.issuer)")
                self._discovery, self._discovery_at = doc, time.monotonic()
            return self._discovery

    def endpoint(self, name: str) -> str:
        url = self.discovery().get(name)
        if not url:
            raise ProviderError(f"the provider has no {name}")
        return url

    def _load_keys(self) -> None:
        jwks = self._get_json(self.endpoint("jwks_uri"))
        keys = {}
        for k in jwks.get("keys", []):
            if k.get("use", "sig") != "sig":
                continue
            try:
                keys[k.get("kid") or ""] = jwt.PyJWK(k)
            except jwt.PyJWTError:
                continue            # an algorithm this PyJWT does not know: not one of ours
        self._keys, self._keys_at = keys, time.monotonic()

    def key(self, kid: str | None):
        kid = kid or ""
        if kid not in self._keys:
            with self._lock:
                if kid not in self._keys and time.monotonic() - self._keys_at > JWKS_MIN_INTERVAL or not self._keys:
                    self._load_keys()
        if kid not in self._keys:
            if not kid and len(self._keys) == 1:
                return next(iter(self._keys.values()))
            raise TokenError(f"the token is signed with a key the provider does not publish ({kid or 'no kid'})")
        return self._keys[kid]

    # ── tokens ───────────────────────────────────────────────────────

    def verify(self, token: str, audience: str | None = None, nonce: str | None = None) -> dict:
        """The claims of a valid token; TokenError otherwise. audience: what its aud must hold (default: the
        expected audience of [auth]; the client id for an ID token)."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise TokenError(f"not a JWT: {e}") from e
        if header.get("alg") not in ALGORITHMS:
            raise TokenError(f"token algorithm '{header.get('alg')}' refused")
        try:
            key = self.key(header.get("kid"))
        except ProviderError as e:
            raise TokenError(str(e)) from e
        try:
            claims = jwt.decode(token, key=key, algorithms=[header["alg"]], audience=audience or self.settings.expected_audience,
                                issuer=self.settings.issuer, leeway=LEEWAY,
                                options={"require": ["exp", "iat", "iss"]})
        except jwt.PyJWTError as e:
            raise TokenError(str(e)) from e
        if nonce is not None and claims.get("nonce") != nonce:
            raise TokenError("the ID token is not the one of this login (nonce)")
        return claims

    def authorize_url(self, redirect_uri: str, state: str, nonce: str, challenge: str) -> str:
        params = {"response_type": "code", "client_id": self.settings.client_id, "redirect_uri": redirect_uri,
                  "scope": " ".join(self.settings.scopes), "state": state, "nonce": nonce,
                  "code_challenge": challenge, "code_challenge_method": "S256"}
        return str(httpx.URL(self.endpoint("authorization_endpoint"), params=params))

    def _token(self, data: dict) -> dict:
        data = {**data, "client_id": self.settings.client_id}
        auth = (self.settings.client_id, self.client_secret) if self.client_secret else None
        try:
            r = self._http.post(self.endpoint("token_endpoint"), data=data, auth=auth)
        except httpx.HTTPError as e:
            raise ProviderError(f"the OIDC provider does not answer: {e}") from e
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code != 200:
            raise TokenError(f"the provider refused: {body.get('error_description') or body.get('error') or r.status_code}")
        return body

    def exchange(self, code: str, redirect_uri: str, verifier: str) -> dict:
        """The tokens of an authorization code."""
        return self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                            "code_verifier": verifier})

    def refresh(self, refresh_token: str) -> dict:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def logout_url(self, id_token: str | None, redirect: str) -> str | None:
        end = self.discovery().get("end_session_endpoint")
        if not end:
            return None
        params = {"client_id": self.settings.client_id, "post_logout_redirect_uri": redirect}
        if id_token:
            params["id_token_hint"] = id_token
        return str(httpx.URL(end, params=params))

    def revoke(self, refresh_token: str) -> None:
        """Best effort: the refresh token revoked at the provider (logout)."""
        url = (self._discovery or {}).get("revocation_endpoint")
        if not url:
            return
        auth = (self.settings.client_id, self.client_secret) if self.client_secret else None
        try:
            self._http.post(url, data={"token": refresh_token, "token_type_hint": "refresh_token",
                                       "client_id": self.settings.client_id}, auth=auth)
        except httpx.HTTPError:
            pass


def unverified_exp(token: str) -> float:
    """The expiry time of a JWT (epoch seconds), read without checking it (a token testsuit itself received)."""
    try:
        return float(jwt.decode(token, options={"verify_signature": False}).get("exp") or 0)
    except jwt.PyJWTError:
        return 0.0


def provider_for(settings: AuthSettings, base_dir=None, transport: httpx.BaseTransport | None = None) -> Provider:
    """The Provider of an [auth] section: its client secret read (client_secret_file, or client_secret: a literal,
    env:VAR or file:path), its CA file found (relative paths: to testsuit.toml)."""
    import os
    from pathlib import Path

    from testsuit.credentials import resolve_secret
    base = Path(base_dir) if base_dir else Path.cwd()
    secret = None
    if settings.client_secret_file:
        secret = resolve_secret("file:" + settings.client_secret_file, base, "auth.client_secret_file")
    elif settings.client_secret:
        secret = resolve_secret(settings.client_secret, base, "auth.client_secret")
    ca = None
    if settings.ca_file:
        ca = Path(os.path.expanduser(settings.ca_file))
        ca = str(ca if ca.is_absolute() else (base / ca).resolve())
    return Provider(settings, secret, ca, transport)
