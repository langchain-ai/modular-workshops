"""A stand-in corporate identity provider for Module 5 (synthetic people only).

`DemoIdP` issues and verifies OIDC-style ID tokens (HS256, standard library only):
signature, issuer, audience, and expiry are all checked. In production, verify your
IdP's RS256 tokens against its JWKS instead (for example `PyJWT` + `PyJWKClient`);
nothing downstream changes.

`session_identity()` reduces verified claims to what authorization needs: a hashed,
pseudonymous user id, the groups, and a primary role. No name or email travels into
agent state, traces, or Tool Gateway headers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

ISSUER = "https://idp.acme.example"
AUDIENCE = "acme-agent-desk"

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

    def issue(self, username: str, ttl_seconds: int = 900, **overrides) -> str:
        now = int(time.time())
        claims = {"iss": self.issuer, "aud": self.audience, "sub": f"00u{hashlib.md5(username.encode()).hexdigest()[:12]}",
                  "preferred_username": username, "groups": DIRECTORY[username]["groups"],
                  "iat": now, "exp": now + ttl_seconds, **overrides}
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


def forge_token(token: str, **changes) -> str:
    """Edit a token's claims without re-signing it (what an attacker can do)."""
    header, body, sig = token.split(".")
    claims = {**json.loads(_unb64(body)), **changes}
    return f"{header}.{_b64(json.dumps(claims).encode())}.{sig}"


def session_identity(claims: dict) -> dict:
    """Pseudonymous identity for authorization: hashed id, groups, primary role. No PII."""
    groups = list(claims.get("groups", []))
    role = next((g for g in ROLE_ORDER if g in groups), "none")
    user_id = "u_" + hashlib.sha256(f"{claims['iss']}|{claims['sub']}".encode()).hexdigest()[:12]
    return {"user_id": user_id, "groups": groups, "role": role}
