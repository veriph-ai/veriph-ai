"""Resource-server authentication for Beacon's streamable-http MCP surface.

Beacon is not an authorization server. It issues no token, serves no
`/authorize` or `/token` route, and registers no client. It is the resource
server half of OAuth: an identity provider (the issuer named in
`BEACON_AUTH_ISSUER`) signs access tokens for this resource, and this module
answers one question about a bearer token — does it prove the caller is who it
says, for this resource, now? The `mcp` SDK serves the RFC 9728 protected
resource metadata and the 401/403 answers once it is handed a token verifier
and `AuthSettings`; `mcp_server.http_app` wires that. Nothing here is fetched
over the network: the signing keys come from one JWKS file on disk, read once
at construction.

The rules a token must satisfy — and the reason each exists:

1. HEADER. `alg` and `kid` must be present, and `jku`, `x5u`, `jwk` and `x5c`
   must be absent. A token never nominates the key that verifies it: a URL it
   could make us fetch, or a key it carries, is how a signature is made to
   verify against a key the resource server never chose.
2. KEY BY `kid`. The `kid` must name exactly one usable key in the local
   JWKS. A token signed by any other key is refused.
3. ALGORITHM FROM THE KEY, NEVER FROM THE TOKEN. The key's own algorithm
   (`alg` when present, otherwise derived from its type) is the only algorithm
   the signature may be checked with, and the header's `alg` must match it.
   `none` and every `HS*` algorithm are never used. Without this, an RSA
   public key — public by definition — can be passed as an HMAC secret, and
   anyone who holds the JWKS can mint a token.
4. SIGNATURE, checked with that algorithm only.
5. TIME. `exp` is required; `exp` and `nbf` are checked with at most
   `AuthConfig.leeway` seconds of grace. The returned `AccessToken.expires_at`
   is `exp` plus that leeway, rounded up to a whole second, because the SDK
   refuses an `AccessToken` whose `expires_at` is in the past with no grace of
   its own; without it the app would answer 401 for a token this verifier
   accepted.
6. ISSUER. Exact string equality with `AuthConfig.issuer`.
7. AUDIENCE. Exact string equality with `AuthConfig.resource`, as a string or
   as one element of a list. No trailing-slash, case or prefix matching: a
   token minted for another resource is not for this one.
8. IDENTITY. A non-empty `sub`, or else a non-empty `client_id`. The caller's
   key id is `<iss>#<sub>` (or `<iss>#<client_id>`), never the shared
   unauthenticated identity.

`verify_token` returns `None` for every token it does not accept and never
raises: a malformed token is refused, not an error.

No token, token fragment or `Authorization` header is logged or printed here.
"""

from __future__ import annotations

import ipaddress
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import jwt
from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm
from mcp.server.auth.provider import AccessToken, TokenVerifier
from pydantic import AnyHttpUrl, ValidationError

#: The identity every caller shares when no auth is configured. A verified
#: token can never take this value: its identity is always `<iss>#<sub>`, or
#: `<iss>#<client_id>` when the token has no `sub`.
RESERVED_KEY_ID = "loopback-unauthenticated"

#: The most clock-skew grace a configuration may ask for, in seconds. Beyond a
#: minute, an expired token keeps working for long enough to be surprising.
MAX_LEEWAY = 60

_ISSUER_ENV = "BEACON_AUTH_ISSUER"
_RESOURCE_ENV = "BEACON_AUTH_RESOURCE"
_JWKS_ENV = "BEACON_AUTH_JWKS"
_SCOPE_ENV = "BEACON_AUTH_SCOPE"
_LEEWAY_ENV = "BEACON_AUTH_LEEWAY"
_REQUIRED_ENV = (_ISSUER_ENV, _RESOURCE_ENV, _JWKS_ENV, _SCOPE_ENV)

#: The only algorithms this server will ever verify. Deliberately no `none`
#: and no `HS*`.
_ALLOWED_ALGORITHMS = frozenset({"RS256", "ES256", "EdDSA"})

#: Header members that would let the token choose or point at a key. Their
#: mere presence refuses the token, even if the JWKS also holds the `kid`.
_FORBIDDEN_HEADER_MEMBERS = ("jku", "x5u", "jwk", "x5c")

_ALGORITHM_LOADERS = {
    "RS256": RSAAlgorithm,
    "ES256": ECAlgorithm,
    "EdDSA": OKPAlgorithm,
}

#: PyJWT checks the signature and nothing else: every claim rule below is
#: enforced here, with this server's leeway, so no library default can widen
#: or narrow what Beacon accepts.
_DECODE_OPTIONS = {
    "verify_signature": True,
    "verify_exp": False,
    "verify_nbf": False,
    "verify_iat": False,
    "verify_aud": False,
    "verify_iss": False,
    "verify_sub": False,
    "verify_jti": False,
    "require": [],
}


def _normalised_url(url: str) -> str | None:
    """`url` as pydantic publishes it, or None when it is not an HTTP(S) URL.

    The metadata document the SDK serves writes the issuer and the resource as
    `AnyHttpUrl`, which normalises them (host case, default ports, a slash on a
    bare origin). The verifier compares `iss` and `aud` with the raw strings,
    so a value that normalisation would change must be refused at
    configuration time: otherwise the published metadata would name a
    different resource or issuer from the one tokens are checked against.
    """
    try:
        return str(AnyHttpUrl(url))
    except ValidationError:
        return None


@dataclass(frozen=True)
class AuthConfig:
    """Everything the resource server needs from its deployment.

    Constructing one validates it: an empty string is a configuration error,
    not an empty value, `scope` must be one scope with no whitespace,
    `leeway` must be an integer in `[0, MAX_LEEWAY]`, and
    the issuer and resource must be written so that the URL normalisation the
    SDK applies to the published metadata leaves them unchanged. A partial
    configuration must never degrade to "no auth"; this is where the first
    half of that rule lives, and `auth_config_from_env` is the second.
    """

    issuer: str
    resource: str
    jwks_path: str
    scope: str
    leeway: int = 30

    def __post_init__(self) -> None:
        for name in ("issuer", "resource", "jwks_path", "scope"):
            value = getattr(self, name)
            if not isinstance(value, str) or value == "":
                raise ValueError(f"AuthConfig.{name} must be a non-empty string")
        # A token's `scope` claim is split on whitespace, so a configured scope
        # that holds whitespace could never match one.
        if self.scope.split() != [self.scope]:
            raise ValueError(
                "AuthConfig.scope must be one scope with no whitespace"
            )
        resource_url = _normalised_url(self.resource)
        if resource_url is None:
            raise ValueError(
                f"AuthConfig.resource must be an HTTP(S) URL, not {self.resource!r}"
            )
        if resource_url != self.resource:
            raise ValueError(
                f"AuthConfig.resource must be written exactly as it is "
                f"published: {self.resource!r} normalises to "
                f"{resource_url!r} (lower-case host, no default port, a path)"
            )
        issuer_url = _normalised_url(self.issuer)
        if issuer_url is None:
            raise ValueError(
                f"AuthConfig.issuer must be an HTTP(S) URL, not {self.issuer!r}"
            )
        # A bare origin is published with a trailing slash and real issuers
        # (and the tokens they mint) are written without one, so that one
        # change is allowed. The verifier still compares `iss` with the raw
        # string: the metadata and the check must name the same issuer.
        if issuer_url not in (self.issuer, self.issuer + "/"):
            raise ValueError(
                f"AuthConfig.issuer must be written exactly as tokens carry "
                f"it: {self.issuer!r} normalises to {issuer_url!r} (only a "
                "slash added to an empty path is allowed)"
            )
        if isinstance(self.leeway, bool) or not isinstance(self.leeway, int):
            raise ValueError(
                f"AuthConfig.leeway must be an integer from 0 to {MAX_LEEWAY}"
            )
        if not 0 <= self.leeway <= MAX_LEEWAY:
            raise ValueError(
                f"AuthConfig.leeway must be an integer from 0 to {MAX_LEEWAY}, "
                f"not {self.leeway}"
            )


def auth_config_from_env(env: Mapping[str, str]) -> AuthConfig | None:
    """The auth configuration the environment names, or None when it names none.

    All four required variables must be present together. A partial set is an
    error, never "no auth": otherwise a deployment that forgot one variable
    would silently serve every caller as the shared identity.
    """
    values = {name: env.get(name) for name in _REQUIRED_ENV}
    leeway_value = env.get(_LEEWAY_ENV)
    if all(value is None for value in values.values()) and leeway_value is None:
        return None

    missing = [name for name, value in values.items() if value is None]
    if missing:
        raise ValueError(
            "authentication is partially configured; missing "
            + ", ".join(missing)
            + " (set all of "
            + ", ".join(_REQUIRED_ENV)
            + ", or none of them)"
        )

    empty = [name for name, value in values.items() if value == ""]
    if empty:
        raise ValueError(
            "authentication is configured with an empty value for "
            + ", ".join(empty)
        )

    leeway = 30
    if leeway_value is not None:
        try:
            leeway = int(leeway_value)
        except (TypeError, ValueError):
            raise ValueError(
                f"{_LEEWAY_ENV} must be an integer from 0 to {MAX_LEEWAY}, "
                f"not {leeway_value!r}"
            ) from None
        if not 0 <= leeway <= MAX_LEEWAY:
            raise ValueError(
                f"{_LEEWAY_ENV} must be an integer from 0 to {MAX_LEEWAY}, "
                f"not {leeway_value!r}"
            )

    return AuthConfig(
        issuer=values[_ISSUER_ENV],
        resource=values[_RESOURCE_ENV],
        jwks_path=values[_JWKS_ENV],
        scope=values[_SCOPE_ENV],
        leeway=leeway,
    )


def _algorithm_for_key(key: Mapping[str, Any]) -> str | None:
    """The algorithm a JWKS key is allowed to verify with, or None.

    A key's own `alg` wins when present and must be one of the three this
    server verifies. Without it, the key type decides. Anything else — an
    unknown `kty`, an `EC` key on another curve, an `HS*` `alg` — is not
    usable, so a token cannot be verified with an algorithm the key never
    declared.
    """
    algorithm = key.get("alg")
    if algorithm is not None:
        if isinstance(algorithm, str) and algorithm in _ALLOWED_ALGORITHMS:
            return algorithm
        return None
    key_type = key.get("kty")
    if key_type == "RSA":
        return "RS256"
    if key_type == "EC" and key.get("crv") == "P-256":
        return "ES256"
    if key_type == "OKP" and key.get("crv") == "Ed25519":
        return "EdDSA"
    return None


class JwtTokenVerifier(TokenVerifier):
    """Verifies signed access tokens against one local JWKS file.

    The file is read once, at construction: no request reads the disk and
    nothing is ever fetched over the network. Construction raises ValueError
    when the file cannot be read or holds no usable key.
    """

    def __init__(self, config: AuthConfig) -> None:
        self._config = config
        #: kid -> every usable key claiming it. More than one is ambiguous and
        #: refuses every token naming that kid.
        self._keys: dict[str, list[tuple[str, Any]]] = {}
        try:
            raw = Path(config.jwks_path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"cannot read the JWKS file {config.jwks_path!r}: {exc}"
            ) from exc
        try:
            document = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"the JWKS file {config.jwks_path!r} is not JSON: {exc}"
            ) from exc
        keys = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(keys, list):
            raise ValueError(
                f"the JWKS file {config.jwks_path!r} holds no usable key"
            )
        for key in keys:
            if not isinstance(key, dict):
                continue
            kid = key.get("kid")
            if not isinstance(kid, str) or kid == "":
                continue
            algorithm = _algorithm_for_key(key)
            if algorithm is None:
                continue
            try:
                public_key = _ALGORITHM_LOADERS[algorithm].from_jwk(key)
            except Exception:
                continue
            self._keys.setdefault(kid, []).append((algorithm, public_key))
        if not self._keys:
            raise ValueError(
                f"the JWKS file {config.jwks_path!r} holds no usable key"
            )

    async def verify_token(self, token: str) -> AccessToken | None:
        """The token's claims as an `AccessToken`, or None. Never raises."""
        try:
            return self._verify(token)
        except Exception:
            return None

    def _verify(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or token == "":
            return None

        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg")
        kid = header.get("kid")
        if not isinstance(algorithm, str) or not isinstance(kid, str) or kid == "":
            return None
        if any(member in header for member in _FORBIDDEN_HEADER_MEMBERS):
            return None

        candidates = self._keys.get(kid, [])
        if len(candidates) != 1:
            return None
        key_algorithm, public_key = candidates[0]
        if algorithm != key_algorithm:
            return None

        claims = jwt.decode(
            token,
            key=public_key,
            algorithms=[key_algorithm],
            options=_DECODE_OPTIONS,
        )
        if not isinstance(claims, dict):
            return None

        config = self._config
        now = time.time()

        expires_at = claims.get("exp")
        if not _is_number(expires_at):
            return None
        if now > expires_at + config.leeway:
            return None

        not_before = claims.get("nbf")
        if not_before is not None:
            if not _is_number(not_before):
                return None
            if now + config.leeway < not_before:
                return None

        if claims.get("iss") != config.issuer:
            return None

        audience = claims.get("aud")
        if isinstance(audience, str):
            if audience != config.resource:
                return None
        elif isinstance(audience, list):
            if config.resource not in audience:
                return None
        else:
            return None

        subject = claims.get("sub")
        client_claim = claims.get("client_id")
        subject = subject if isinstance(subject, str) and subject != "" else None
        client_claim = (
            client_claim
            if isinstance(client_claim, str) and client_claim != ""
            else None
        )
        if subject is None and client_claim is None:
            return None

        key_id = f"{config.issuer}#{subject if subject is not None else client_claim}"
        if key_id == RESERVED_KEY_ID:
            return None

        scope = claims.get("scope")
        scopes = scope.split() if isinstance(scope, str) else []

        # The SDK's bearer-auth middleware refuses an AccessToken whose
        # `expires_at` is in the past, with no leeway of its own. Carry the
        # verifier's leeway on the AccessToken too, so a token accepted here
        # is not refused downstream for the same clock skew.
        return AccessToken(
            token=token,
            client_id=client_claim if client_claim is not None else subject,
            scopes=scopes,
            # Rounded up, never cut: a fractional `exp` must not end the
            # token up to a second early.
            expires_at=math.ceil(expires_at + config.leeway),
            resource=config.resource,
            subject=key_id,
            claims=claims,
        )


def _is_number(value: Any) -> bool:
    """A finite real number, not a bool: `exp` and `nbf` are seconds, never flags."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def is_loopback(host: str) -> bool:
    """True only for a host that names this machine's loopback interface.

    Accepted: `localhost`, an IPv4 literal in `127.0.0.0/8`, and `::1` in any
    spelling when bare (`0::1` and `0:0:0:0:0:0:0:1` included). In brackets
    only the exact text `[::1]` is accepted: `[0::1]` and `[0:0:0:0:0:0:0:1]`
    are refused. `main` removes the brackets of an IPv6 literal before it calls
    `is_loopback`, so `main` accepts a bracketed long form as a bind host
    although `is_loopback` itself refuses it. The wildcard addresses `0.0.0.0`
    and `::` are NOT loopback: they accept traffic from anywhere, which is
    exactly what the bind rule guards against when no authentication is
    configured. Nor are the forms the
    standard library happens to accept on some versions but not others: a
    bracketed IPv4 literal (`[127.0.0.1]`), an IPv4-mapped address
    (`::ffff:127.0.0.1`) and a scoped address (`::1%lo0`) are refused on every
    Python version this code runs on.
    """
    if host == "localhost":
        return True
    if host.startswith("[") and host.endswith("]"):
        return host[1:-1] == "::1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv4Address):
        return int(address) >> 24 == 127
    # `str`, not equality: a scoped `::1%lo0` must not pass, now or on a
    # Python version that stops carrying the scope in equality.
    return str(address) == "::1"


__all__ = [
    "AuthConfig",
    "JwtTokenVerifier",
    "MAX_LEEWAY",
    "RESERVED_KEY_ID",
    "auth_config_from_env",
    "is_loopback",
]
