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

"""Optional login of the testsuit app with an OpenID Connect provider (Keycloak, or any OIDC one), and the app roles
(README, "Login and app roles").

Off by default: without an ``[auth]`` section in testsuit.toml, nobody logs in and everything is open, as before.
With one, every request needs a user, checked on the server (testsuit.auth.guard), and the user's OIDC roles give
one app role, the highest one they match::

    [auth]
    issuer = "https://sso.example.org/realms/LAB"        # <issuer>/.well-known/openid-configuration
    client_id = "testsuit"
    client_secret_file = "/run/secrets/testsuit-oidc"   # or client_secret = "env:VAR"
    [auth.roles]
    guest = ["lab-viewer"]
    editor = ["lab-editor"]
    admin = ["lab-admin"]

- guest: sees everything, plots data and runs criteria checks, gets no data file and changes nothing;
- editor: edits the workspaces, generates and posts datapacks, extracts, downloads data and reports, puts
  components on hold or in maintenance;
- admin: adds and removes workspaces, edits the lab, restarts tsqd, stops testsuit.

The testsuit server logs users in itself (testsuit.auth.login: Authorization Code flow with PKCE, the tokens kept on
the server, an HttpOnly cookie in the browser), and passes the user's access token on to tsqd, which checks it
again on its own (testsuit.auth.oidc: the provider's signature keys, no call to the provider per request).
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

# the app roles, lowest first; a role has every right of the roles before it
ROLES = ("guest", "editor", "admin")


def rank(role: str | None) -> int:
    """0 for no role, then 1 (guest), 2 (editor), 3 (admin)."""
    return ROLES.index(role) + 1 if role in ROLES else 0


class RoleMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    guest: list[str] = Field(default_factory=list)
    editor: list[str] = Field(default_factory=list)
    admin: list[str] = Field(default_factory=list)


class AuthSettings(BaseModel):
    """The [auth] section of testsuit.toml."""
    model_config = ConfigDict(extra="forbid")
    issuer: str
    client_id: str
    client_secret: str | None = None            # a literal, env:VAR or file:path (prefer client_secret_file)
    client_secret_file: str | None = None
    audience: str | None = None                 # what the access tokens' aud must hold (default: client_id)
    ca_file: str | None = None                  # the CA of the provider, when not a public one (TLS always checked)
    roles_claims: list[str] | None = None       # where the OIDC roles are (default: client roles, then realm roles)
    scopes: list[str] = Field(default_factory=lambda: ["openid", "profile", "email"])
    session_idle: str = "8h"                    # a session unused this long is dropped
    roles: RoleMapping = Field(default_factory=RoleMapping)

    @field_validator("issuer")
    @classmethod
    def _issuer(cls, v):
        if not v.startswith(("https://", "http://")):
            raise ValueError("auth.issuer: expected an http(s) URL, such as https://sso.example.org/realms/LAB")
        return v.rstrip("/")

    @property
    def expected_audience(self) -> str:
        return self.audience or self.client_id

    @property
    def claims(self) -> list[str]:
        return self.roles_claims or [f"resource_access.{self.client_id}.roles", "realm_access.roles"]

    def idle_seconds(self) -> float:
        from testsuit.sequencer.util import parse_duration
        return parse_duration(self.session_idle) or 8 * 3600.0


def claim_values(claims: dict, path: str) -> list[str]:
    """The strings at a dotted path of the claims (resource_access.<client>.roles: the client id may hold dots)."""
    node: Any = claims
    if path.startswith("resource_access.") and path.endswith(".roles"):
        node = ((claims.get("resource_access") or {}).get(path[len("resource_access."):-len(".roles")]) or {}).get("roles")
    else:
        for part in path.split("."):
            node = node.get(part) if isinstance(node, dict) else None
    if isinstance(node, str):
        return [node]
    return [str(v) for v in node] if isinstance(node, list) else []


@dataclass
class User:
    """Who makes a request: the user of an OIDC token, and the app role their OIDC roles give."""
    username: str
    name: str
    oidc_roles: list[str]
    role: str | None                            # guest, editor, admin; None: none of the mapped roles
    matched: list[str] = field(default_factory=list)   # the OIDC roles that gave the app role
    service: bool = False                       # a service account (client credentials: a script, CI)

    def can(self, role: str) -> bool:
        return rank(self.role) >= rank(role)

    def has_any(self, roles: list[str]) -> bool:
        return bool(set(roles) & set(self.oidc_roles))

    def public(self) -> dict:
        return {"username": self.username, "name": self.name, "role": self.role, "oidc_roles": self.oidc_roles,
                "matched": self.matched, "service": self.service}


def user_of(claims: dict, settings: AuthSettings) -> User:
    """The user of verified token claims, their OIDC roles mapped to the highest app role they match."""
    roles: list[str] = []
    for path in settings.claims:
        roles += [r for r in claim_values(claims, path) if r not in roles]
    role, matched = None, []
    for candidate in ROLES:
        hits = [r for r in getattr(settings.roles, candidate) if r in roles]
        if hits:
            role, matched = candidate, hits
    username = str(claims.get("preferred_username") or claims.get("email") or claims.get("sub") or "")
    service = username.startswith("service-account-") or bool(claims.get("clientId") or claims.get("client_id")) \
        and not claims.get("email")
    return User(username=username, name=str(claims.get("name") or username), oidc_roles=roles, role=role,
                matched=matched, service=bool(service))


# the user of the request being served (None: login is off, or a call made by testsuit itself)
_current: contextvars.ContextVar[User | None] = contextvars.ContextVar("testsuit_user", default=None)


def current_user() -> User | None:
    return _current.get()


def set_current_user(user: User | None) -> contextvars.Token:
    return _current.set(user)


def load_settings(path=None) -> AuthSettings | None:
    """The [auth] of testsuit.toml (--config, $TESTSUIT_CONFIG, ./testsuit.toml, the user's), for a process without
    the AppConfig at hand, such as tsqd. None: login is off."""
    from testsuit.app.config import load_config
    return load_config(path).auth
