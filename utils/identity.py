"""A stand-in for your app's login, used in Module 5 (synthetic people only).

In a real app, people sign in through your identity provider (Okta, Microsoft Entra ID, ...)
and your backend verifies the token it gets back. You already have this; the workshop
doesn't ask you to build it. `login()` simulates that whole step so the notebook can
focus on what happens next: passing the user's identity on to Tool Gateway.

`DemoIdP` issues and verifies OIDC-style ID tokens (HS256, standard library only).
In production you'd verify your IdP's RS256 tokens against its JWKS instead (for example
`PyJWT` + `PyJWKClient`); nothing downstream changes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass

ISSUER = "https://idp.acme.example"
AUDIENCE = "acme-agent-desk"
PROVIDER = "acme-idp"

DIRECTORY = {
    "avery.tier1": {"name": "Avery (Support tier 1)", "groups": ["staff", "support-tier1"]},
    "blake.tier2": {"name": "Blake (Support tier 2)", "groups": ["staff", "support-tier2"]},
    "devon.contractor": {"name": "Devon (Contractor)", "groups": ["contractor"]},
    "emery.finance": {"name": "Emery (Finance)", "groups": ["staff", "finance"]},
}
ROLE_ORDER = ["support-tier2", "support-tier1", "finance", "contractor"]


class InvalidToken(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class DemoIdP:
    def __init__(self, issuer: str = ISSUER, audience: str = AUDIENCE):
        self.issuer, self.audience = issuer, audience
        self._key = secrets.token_bytes(32)

    def issue(self, username: str, ttl_seconds: int = 900) -> str:
        now = int(time.time())
        claims = {"iss": self.issuer, "aud": self.audience,
                  "sub": f"00u{hashlib.md5(username.encode()).hexdigest()[:12]}",
                  "preferred_username": username, "groups": DIRECTORY[username]["groups"],
                  "iat": now, "exp": now + ttl_seconds}
        header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = _b64(hmac.new(self._key, f"{header}.{body}".encode(), hashlib.sha256).digest())
        return f"{header}.{body}.{sig}"

    def verify(self, token: str) -> dict:
        try:
            header, body, sig = token.split(".")
        except ValueError:
            raise InvalidToken("malformed token")
        expected = _b64(hmac.new(self._key, f"{header}.{body}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise InvalidToken("bad signature")
        claims = json.loads(_unb64(body))
        if claims.get("iss") != self.issuer:
            raise InvalidToken("wrong issuer")
        if claims.get("aud") != self.audience:
            raise InvalidToken("wrong audience")
        if claims.get("exp", 0) < time.time():
            raise InvalidToken("expired")
        return claims


@dataclass(frozen=True)
class User:
    """What the backend keeps about a signed-in user: no name or email, only what authorization needs."""
    username: str
    user_id: str
    groups: tuple[str, ...]
    role: str

    @property
    def gateway_identity(self) -> str:
        """The value the backend sends to Tool Gateway in `X-LangSmith-Identity`."""
        return f"{PROVIDER}:{self.user_id}"


_IDP = DemoIdP()


def login(username: str) -> User:
    """Simulate your app's sign-in: the IdP issues a token and the backend verifies it.

    The backend then keeps a pseudonymous user id (a hash of the IdP's subject), the
    user's groups, and one primary role. The username is kept only so the notebook can
    print readable labels.
    """
    claims = _IDP.verify(_IDP.issue(username))
    groups = tuple(claims.get("groups", []))
    role = next((g for g in ROLE_ORDER if g in groups), "none")
    user_id = "u_" + hashlib.sha256(f"{claims['iss']}|{claims['sub']}".encode()).hexdigest()[:12]
    return User(username=username, user_id=user_id, groups=groups, role=role)
