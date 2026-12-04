"""The resource-server token verifier: every rule, by a token that breaks it.

Every signing key is generated here with `cryptography`; no private key is
checked in. A test states the one thing a token gets wrong and asserts the
verifier returns None (or, for the accepted cases, the identity it yields).
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from jwt.algorithms import ECAlgorithm, OKPAlgorithm, RSAAlgorithm

from beacon.mcp_auth import (
    MAX_LEEWAY,
    RESERVED_KEY_ID,
    AuthConfig,
    JwtTokenVerifier,
    auth_config_from_env,
    is_loopback,
)

ISSUER = "https://auth.example"
RESOURCE = "https://beacon.example/mcp"
SCOPE = "beacon.lookup"

_OMIT = object()


# --------------------------------------------------------------------------
# Keys and tokens, generated here
# --------------------------------------------------------------------------


class Signer:
    def __init__(self, algorithm: str, kid: str, private_key: Any, jwk: dict[str, Any]) -> None:
        self.algorithm = algorithm
        self.kid = kid
        self.private_key = private_key
        self.jwk = {**jwk, "kid": kid}


def _signer(algorithm: str, kid: str) -> Signer:
    if algorithm == "RS256":
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    elif algorithm == "ES256":
        private_key = ec.generate_private_key(ec.SECP256R1())
        jwk = json.loads(ECAlgorithm.to_jwk(private_key.public_key()))
    elif algorithm == "EdDSA":
        private_key = ed25519.Ed25519PrivateKey.generate()
        jwk = json.loads(OKPAlgorithm.to_jwk(private_key.public_key()))
    else:  # pragma: no cover - test bug
        raise AssertionError(algorithm)
    return Signer(algorithm, kid, private_key, jwk)


#: Generated once for the module: three accepted algorithms and one RSA key
#: that is in no JWKS the tests write.
RSA_SIGNER = _signer("RS256", "rsa-key")
EC_SIGNER = _signer("ES256", "ec-key")
ED_SIGNER = _signer("EdDSA", "ed-key")
ABSENT_SIGNER = _signer("RS256", "rsa-key")  # same kid, a different key


def write_jwks(path, *signers: Signer, extra: list[dict[str, Any]] | None = None) -> str:
    keys = [dict(s.jwk) for s in signers] + list(extra or [])
    path.write_text(json.dumps({"keys": keys}), encoding="utf-8")
    return str(path)


def make_config(jwks_path: str, *, leeway: int = 30) -> AuthConfig:
    return AuthConfig(
        issuer=ISSUER,
        resource=RESOURCE,
        jwks_path=jwks_path,
        scope=SCOPE,
        leeway=leeway,
    )


def base_claims(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "iss": ISSUER,
        "aud": RESOURCE,
        "sub": "alice",
        "exp": int(time.time()) + 300,
        "scope": SCOPE,
    }
    for name, value in overrides.items():
        if value is _OMIT:
            payload.pop(name, None)
        else:
            payload[name] = value
    return payload


def token_for(
    signer: Signer,
    *,
    headers: dict[str, Any] | None = None,
    algorithm: str | None = None,
    signing_key: Any | None = None,
    payload: dict[str, Any] | None = None,
    **claim_overrides: Any,
) -> str:
    return jwt.encode(
        base_claims(**claim_overrides) if payload is None else payload,
        signer.private_key if signing_key is None else signing_key,
        algorithm=algorithm or signer.algorithm,
        headers={"kid": signer.kid} if headers is None else headers,
    )


def verify(config: AuthConfig, token: Any):
    return asyncio.run(JwtTokenVerifier(config).verify_token(token))


def _b64decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _hs256_token(payload: dict[str, Any], secret: bytes, kid: str) -> str:
    """An HS256 token built without PyJWT's encoder, so the PEM key is allowed."""
    import hashlib
    import hmac

    header = _b64encode(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    body = _b64encode(json.dumps(payload).encode())
    signature = _b64encode(
        hmac.new(secret, f"{header}.{body}".encode(), hashlib.sha256).digest()
    )
    return f"{header}.{body}.{signature}"


@pytest.fixture
def rsa_jwks(tmp_path):
    return write_jwks(tmp_path / "jwks.json", RSA_SIGNER)


@pytest.fixture
def rsa_config(rsa_jwks):
    return make_config(rsa_jwks)


# --------------------------------------------------------------------------
# Accepted tokens: all three algorithms, and the identity each yields
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "signer", [RSA_SIGNER, EC_SIGNER, ED_SIGNER], ids=["RS256", "ES256", "EdDSA"]
)
def test_a_valid_token_is_accepted_and_yields_its_identity(tmp_path, signer):
    config = make_config(write_jwks(tmp_path / "jwks.json", signer))
    # Built once: calling base_claims() again in an assert would read the
    # clock again, and under load the expected `exp` can move on by a second.
    claims = base_claims()
    token = token_for(signer, payload=claims)
    info = verify(config, token)
    assert info is not None
    assert info.token == token
    assert info.subject == f"{ISSUER}#alice"
    assert info.client_id == "alice"
    assert info.scopes == [SCOPE]
    assert info.resource == RESOURCE
    # The verifier's leeway is carried on the AccessToken so the SDK's own
    # expiry check (with no leeway) does not refuse what the verifier accepted.
    assert info.expires_at == claims["exp"] + config.leeway
    assert info.claims["sub"] == "alice"


def test_the_identity_can_come_from_client_id_when_sub_is_absent(rsa_config):
    token = token_for(RSA_SIGNER, sub=_OMIT, client_id="client-7")
    info = verify(rsa_config, token)
    assert info is not None
    assert info.subject == f"{ISSUER}#client-7"
    assert info.client_id == "client-7"


def test_a_sub_of_the_reserved_name_is_not_the_shared_identity(rsa_config):
    token = token_for(RSA_SIGNER, sub=RESERVED_KEY_ID)
    info = verify(rsa_config, token)
    assert info is not None
    assert info.subject == f"{ISSUER}#{RESERVED_KEY_ID}"
    assert info.subject != RESERVED_KEY_ID


def test_the_verifier_does_not_refuse_a_missing_scope(rsa_config):
    """The server's required scope is what answers 403, not the verifier."""
    info = verify(rsa_config, token_for(RSA_SIGNER, scope=_OMIT))
    assert info is not None and info.scopes == []


def test_the_jwks_is_read_once_at_construction(rsa_jwks, tmp_path):
    config = make_config(rsa_jwks)
    verifier = JwtTokenVerifier(config)
    token = token_for(RSA_SIGNER)
    from pathlib import Path

    Path(rsa_jwks).unlink()
    assert asyncio.run(verifier.verify_token(token)) is not None


# --------------------------------------------------------------------------
# Rule 1: header members that let the token choose a key
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "member,value",
    [
        ("jku", "https://attacker.example/jwks.json"),
        ("x5u", "https://attacker.example/cert.pem"),
        ("jwk", {"kty": "oct", "k": "c2VjcmV0"}),
        ("x5c", ["MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A"]),
    ],
)
def test_a_token_naming_or_carrying_a_key_is_refused(rsa_config, member, value):
    token = token_for(RSA_SIGNER, headers={"kid": RSA_SIGNER.kid, member: value})
    assert verify(rsa_config, token) is None


def test_a_token_without_a_kid_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, headers={})) is None


def test_a_token_without_an_alg_is_refused(rsa_config):
    # PyJWT always writes `alg`, so the segment is rewritten by hand. The
    # signature no longer matches, and that is fine: the header rule is the
    # one under test and it fires before the signature is checked.
    #
    # Honesty note: removing the header's `alg`
    # rule does not make this test fail, because PyJWT itself refuses a header
    # with no `alg` ("Algorithm not specified") and the next rule ("the
    # header's alg must equal the key's") also refuses `None`. With the
    # installed PyJWT the rule cannot be isolated, so this test is not counted
    # as proof of it.
    token = token_for(RSA_SIGNER)
    header_b64, payload_b64, signature_b64 = token.split(".")
    header = json.loads(_b64decode(header_b64))
    del header["alg"]
    stripped_header = base64.urlsafe_b64encode(
        json.dumps(header, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    assert verify(rsa_config, f"{stripped_header}.{payload_b64}.{signature_b64}") is None


# --------------------------------------------------------------------------
# Rules 2-3: key by kid, and the algorithm from the key
# --------------------------------------------------------------------------


def test_an_unknown_kid_is_refused(rsa_config):
    token = token_for(RSA_SIGNER, headers={"kid": "not-in-the-jwks"})
    assert verify(rsa_config, token) is None


def test_a_token_signed_by_a_key_not_in_the_jwks_is_refused(rsa_config):
    token = token_for(ABSENT_SIGNER, headers={"kid": RSA_SIGNER.kid})
    assert verify(rsa_config, token) is None


def test_alg_none_is_refused(rsa_config):
    token = jwt.encode(base_claims(), None, algorithm="none",
                       headers={"kid": RSA_SIGNER.kid})
    assert verify(rsa_config, token) is None


def test_an_hs256_token_whose_secret_is_the_rsa_public_key_is_refused(rsa_config):
    public_pem = RSA_SIGNER.private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    # Signed by hand: PyJWT's encoder refuses a PEM key as an HMAC secret, but
    # an attacker is not obliged to use PyJWT. This is the token that forges a
    # signature for anyone holding the (public) JWKS.
    token = _hs256_token(base_claims(), public_pem, RSA_SIGNER.kid)
    assert verify(rsa_config, token) is None


def test_a_header_alg_that_differs_from_the_keys_alg_is_refused(rsa_config):
    # Signed validly with RS384 by the key the JWKS holds; only the algorithm
    # the key is allowed to verify with differs.
    token = token_for(RSA_SIGNER, algorithm="RS384")
    assert verify(rsa_config, token) is None


def test_a_key_declaring_an_hs_alg_is_not_usable(tmp_path):
    """An RSA key whose JWKS `alg` says HS256 cannot verify a token at all."""
    key = {**RSA_SIGNER.jwk, "alg": "HS256"}
    path = tmp_path / "jwks.json"
    path.write_text(json.dumps({"keys": [key]}), encoding="utf-8")
    with pytest.raises(ValueError):
        JwtTokenVerifier(make_config(str(path)))


def test_a_duplicated_kid_is_ambiguous_and_refused(tmp_path):
    other = _signer("RS256", RSA_SIGNER.kid)
    path = write_jwks(tmp_path / "jwks.json", RSA_SIGNER, other)
    # The first key's token is refused too: the kid names two keys.
    assert verify(make_config(path), token_for(RSA_SIGNER)) is None


def test_the_key_type_decides_the_algorithm_when_the_key_declares_none(tmp_path):
    """An RSA key with no `alg` is RS256; a token claiming HS256 is refused."""
    path = write_jwks(tmp_path / "jwks.json", RSA_SIGNER)
    config = make_config(path)
    accepted = jwt.encode(base_claims(), RSA_SIGNER.private_key, algorithm="RS256",
                          headers={"kid": RSA_SIGNER.kid})
    assert verify(config, accepted) is not None
    # The same key also verifies an RS256 token whose header says HS256 only
    # if the token could nominate the algorithm — it cannot: the key type
    # decided RS256. Signed by hand because PyJWT refuses a PEM as an HMAC
    # secret, as an attacker would not.
    public_pem = RSA_SIGNER.private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    forged = _hs256_token(base_claims(), public_pem, RSA_SIGNER.kid)
    assert verify(config, forged) is None


def _curve_signer(kind: str, name: str) -> tuple[str, Signer]:
    """A key type/curve outside the allowed set, with the algorithm that would
    verify it if the key type alone decided."""
    if kind == "EC":
        curve = ec.SECP384R1() if name == "P-384" else ec.SECP521R1()
        private_key = ec.generate_private_key(curve)
        algorithm = "ES384" if name == "P-384" else "ES512"
        jwk = json.loads(ECAlgorithm.to_jwk(private_key.public_key()))
    elif kind == "OKP":
        from cryptography.hazmat.primitives.asymmetric import ed448

        private_key = ed448.Ed448PrivateKey.generate()
        algorithm = "EdDSA"
        jwk = json.loads(OKPAlgorithm.to_jwk(private_key.public_key()))
    else:  # pragma: no cover - test bug
        raise AssertionError(kind)
    return algorithm, Signer(algorithm, f"{kind}-{name}", private_key, jwk)


@pytest.mark.parametrize(
    "kind,name", [("EC", "P-384"), ("EC", "P-521"), ("OKP", "Ed448")]
)
def test_a_key_on_another_curve_gets_no_algorithm(tmp_path, kind, name):
    """Without an `alg`, a type and curve outside the allowed set yields no
    algorithm: the key is not usable at all."""
    algorithm, signer = _curve_signer(kind, name)
    # The key alone: no usable key, so construction is a configuration error.
    # If the curve rule were removed and the key type alone decided, this
    # would construct a verifier and the token below could be accepted.
    only = tmp_path / f"only-{name}.json"
    only.write_text(json.dumps({"keys": [signer.jwk]}), encoding="utf-8")
    with pytest.raises(ValueError, match="no usable key"):
        JwtTokenVerifier(make_config(str(only)))
    # Alongside a usable key, a token signed by the other-curve key is refused
    # (its kid names no usable key). Sign with the algorithm that key's type
    # and curve require, so the refusal is about the key never being loaded.
    path = write_jwks(tmp_path / f"jwks-{name}.json", RSA_SIGNER, signer)
    token = jwt.encode(
        base_claims(), signer.private_key, algorithm=algorithm,
        headers={"kid": signer.kid},
    )
    assert verify(make_config(path), token) is None


# --------------------------------------------------------------------------
# Rule 5: time
# --------------------------------------------------------------------------


def test_a_missing_exp_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, exp=_OMIT)) is None


def test_an_exp_inside_the_leeway_is_accepted(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, exp=int(time.time()) - 25)) is not None


def test_an_exp_outside_the_leeway_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, exp=int(time.time()) - 35)) is None


def test_a_leeway_of_zero_admits_no_expired_token(tmp_path):
    config = make_config(write_jwks(tmp_path / "jwks.json", RSA_SIGNER), leeway=0)
    assert verify(config, token_for(RSA_SIGNER, exp=int(time.time()) - 5)) is None


def test_a_token_not_yet_valid_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, nbf=int(time.time()) + 120)) is None


def test_an_nbf_inside_the_leeway_is_accepted(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, nbf=int(time.time()) - 5)) is not None


def test_a_non_numeric_exp_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, exp="tomorrow")) is None


# --------------------------------------------------------------------------
# Rules 6-7: issuer and audience, by exact string
# --------------------------------------------------------------------------


def test_a_token_without_an_issuer_is_refused(rsa_config):
    """`iss` is required: a token that names no issuer verifies against none."""
    assert verify(rsa_config, token_for(RSA_SIGNER, iss=_OMIT)) is None


def test_a_token_without_an_audience_is_refused(rsa_config):
    """`aud` is required: a token for no resource is not for this one."""
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=_OMIT)) is None


def test_a_wrong_issuer_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, iss="https://other.example")) is None


def test_a_wrong_audience_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, aud="https://other.example/mcp")) is None


def test_an_audience_list_containing_the_resource_is_accepted(rsa_config):
    token = token_for(RSA_SIGNER, aud=["https://other.example/mcp", RESOURCE])
    assert verify(rsa_config, token) is not None


def test_an_audience_list_without_the_resource_is_refused(rsa_config):
    token = token_for(RSA_SIGNER, aud=["https://other.example/mcp", "https://x.example"])
    assert verify(rsa_config, token) is None


def test_a_trailing_slash_audience_is_not_equal(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=RESOURCE + "/")) is None


def test_a_prefix_audience_is_not_equal(rsa_config):
    token = token_for(RSA_SIGNER, aud=RESOURCE.rsplit("/", 1)[0])
    assert verify(rsa_config, token) is None


def test_an_audience_with_one_more_character_is_not_equal(rsa_config):
    audience = RESOURCE + "x"
    assert audience != RESOURCE
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=audience)) is None
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=RESOURCE)) is not None


def test_an_audience_with_a_suffix_path_is_not_equal(rsa_config):
    audience = RESOURCE + "/tools"
    assert audience != RESOURCE
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=audience)) is None
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=RESOURCE)) is not None


def test_an_upper_case_path_audience_is_not_equal(rsa_config):
    audience = RESOURCE.replace("/mcp", "/MCP")
    assert audience != RESOURCE
    assert audience.casefold() == RESOURCE.casefold()
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=audience)) is None
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=RESOURCE)) is not None


def test_an_upper_case_host_audience_is_not_equal(rsa_config):
    audience = RESOURCE.replace("beacon.example", "BEACON.EXAMPLE")
    assert audience != RESOURCE
    assert audience.casefold() == RESOURCE.casefold()
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=audience)) is None
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=RESOURCE)) is not None


def test_a_wholly_upper_case_audience_is_not_equal(rsa_config):
    audience = RESOURCE.upper()
    assert audience != RESOURCE
    assert audience.casefold() == RESOURCE.casefold()
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=audience)) is None
    assert verify(rsa_config, token_for(RSA_SIGNER, aud=RESOURCE)) is not None


# --------------------------------------------------------------------------
# Rule 8: identity
# --------------------------------------------------------------------------


def test_a_token_with_no_subject_and_no_client_id_is_refused(rsa_config):
    token = token_for(RSA_SIGNER, sub=_OMIT)
    assert verify(rsa_config, token) is None


def test_an_empty_subject_is_refused(rsa_config):
    assert verify(rsa_config, token_for(RSA_SIGNER, sub="")) is None


def test_a_whitespace_only_subject_counts_as_non_empty(rsa_config):
    info = verify(rsa_config, token_for(RSA_SIGNER, sub=" "))
    assert info is not None and info.subject == f"{ISSUER}# "


# --------------------------------------------------------------------------
# Never raises
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "token",
    ["", "not-a-jwt", "a.b.c", "a.b", "....", None, 12345],
    ids=["empty", "garbage", "a.b.c", "two-parts", "dots", "none", "int"],
)
def test_verify_token_never_raises_and_refuses(rsa_config, token):
    assert verify(rsa_config, token) is None


# --------------------------------------------------------------------------
# The JWKS file
# --------------------------------------------------------------------------


def test_a_missing_jwks_file_is_a_configuration_error(tmp_path):
    with pytest.raises(ValueError, match="cannot read"):
        JwtTokenVerifier(make_config(str(tmp_path / "absent.json")))


def test_a_jwks_that_is_not_json_is_a_configuration_error(tmp_path):
    path = tmp_path / "jwks.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not JSON"):
        JwtTokenVerifier(make_config(str(path)))


def test_a_jwks_that_is_not_utf8_is_a_configuration_error(tmp_path):
    path = tmp_path / "jwks.json"
    path.write_bytes(b"\xff\xfe{}")
    with pytest.raises(ValueError, match="cannot read"):
        JwtTokenVerifier(make_config(str(path)))


def test_a_jwks_with_no_usable_key_is_a_configuration_error(tmp_path):
    path = tmp_path / "jwks.json"
    path.write_text(json.dumps({"keys": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="no usable key"):
        JwtTokenVerifier(make_config(str(path)))


def test_a_key_without_a_kid_is_skipped(tmp_path):
    key = {k: v for k, v in RSA_SIGNER.jwk.items() if k != "kid"}
    path = tmp_path / "jwks.json"
    path.write_text(json.dumps({"keys": [key]}), encoding="utf-8")
    with pytest.raises(ValueError, match="no usable key"):
        JwtTokenVerifier(make_config(str(path)))


def test_a_key_without_a_kid_does_not_hide_a_usable_one(tmp_path):
    bare = {k: v for k, v in RSA_SIGNER.jwk.items() if k != "kid"}
    path = write_jwks(tmp_path / "jwks.json", RSA_SIGNER, extra=[bare])
    assert verify(make_config(path), token_for(RSA_SIGNER)) is not None


def test_a_jwks_without_a_keys_list_is_a_configuration_error(tmp_path):
    path = tmp_path / "jwks.json"
    path.write_text(json.dumps({"unexpected": True}), encoding="utf-8")
    with pytest.raises(ValueError, match="no usable key"):
        JwtTokenVerifier(make_config(str(path)))


# --------------------------------------------------------------------------
# AuthConfig
# --------------------------------------------------------------------------


def _valid_config_kwargs() -> dict[str, Any]:
    return {
        "issuer": ISSUER,
        "resource": RESOURCE,
        "jwks_path": "/tmp/jwks.json",
        "scope": SCOPE,
    }


@pytest.mark.parametrize("field", ["issuer", "resource", "jwks_path", "scope"])
def test_auth_config_refuses_an_empty_string(field):
    kwargs = _valid_config_kwargs()
    kwargs[field] = ""
    with pytest.raises(ValueError, match=field):
        AuthConfig(**kwargs)


@pytest.mark.parametrize("leeway", [0, 30, MAX_LEEWAY])
def test_auth_config_accepts_a_leeway_in_range(leeway):
    assert AuthConfig(**_valid_config_kwargs(), leeway=leeway).leeway == leeway


@pytest.mark.parametrize("leeway", [-1, MAX_LEEWAY + 1, 1.5, "30", True, None])
def test_auth_config_refuses_a_bad_leeway(leeway):
    with pytest.raises(ValueError, match="leeway"):
        AuthConfig(**_valid_config_kwargs(), leeway=leeway)


def test_a_bare_origin_issuer_is_accepted_and_its_token_verifies(tmp_path):
    """A real issuer is written without the slash the metadata adds."""
    issuer = "https://accounts.google.com"
    kwargs = _valid_config_kwargs()
    kwargs["issuer"] = issuer
    kwargs["jwks_path"] = write_jwks(tmp_path / "jwks.json", RSA_SIGNER)
    config = AuthConfig(**kwargs)
    info = verify(config, token_for(RSA_SIGNER, iss=issuer))
    assert info is not None
    assert info.subject == f"{issuer}#alice"


def test_a_mixed_case_issuer_is_refused():
    """Normalisation would lower-case it, and `iss` is compared raw."""
    kwargs = _valid_config_kwargs()
    kwargs["issuer"] = "https://Auth.Example"
    with pytest.raises(ValueError, match="issuer"):
        AuthConfig(**kwargs)


def test_a_bare_origin_resource_is_refused():
    """The metadata would publish `.../`, which `aud` can never equal."""
    kwargs = _valid_config_kwargs()
    kwargs["resource"] = "http://127.0.0.1:8000"
    with pytest.raises(ValueError, match="resource"):
        AuthConfig(**kwargs)


def test_a_resource_with_a_default_port_is_refused():
    """The metadata would drop :443, and `aud` is compared raw."""
    kwargs = _valid_config_kwargs()
    kwargs["resource"] = "https://beacon.example:443/mcp"
    with pytest.raises(ValueError, match="resource"):
        AuthConfig(**kwargs)


# --------------------------------------------------------------------------
# auth_config_from_env
# --------------------------------------------------------------------------


_ENV = {
    "BEACON_AUTH_ISSUER": ISSUER,
    "BEACON_AUTH_RESOURCE": RESOURCE,
    "BEACON_AUTH_JWKS": "/tmp/jwks.json",
    "BEACON_AUTH_SCOPE": SCOPE,
}


def test_no_env_is_no_auth():
    assert auth_config_from_env({}) is None
    assert auth_config_from_env({"UNRELATED": "x"}) is None


def test_a_full_env_makes_a_config():
    config = auth_config_from_env(dict(_ENV))
    assert config is not None
    assert (config.issuer, config.resource, config.jwks_path, config.scope) == (
        ISSUER, RESOURCE, "/tmp/jwks.json", SCOPE,
    )
    assert config.leeway == 30


def test_the_leeway_env_is_read():
    config = auth_config_from_env({**_ENV, "BEACON_AUTH_LEEWAY": "0"})
    assert config is not None and config.leeway == 0


@pytest.mark.parametrize("missing", sorted(_ENV))
def test_each_missing_required_variable_is_an_error_naming_it(missing):
    env = {k: v for k, v in _ENV.items() if k != missing}
    with pytest.raises(ValueError, match=missing):
        auth_config_from_env(env)


def test_only_the_leeway_set_is_an_error():
    with pytest.raises(ValueError, match="BEACON_AUTH_ISSUER"):
        auth_config_from_env({"BEACON_AUTH_LEEWAY": "10"})


@pytest.mark.parametrize("value", ["thirty", "3.5", "", "-1", str(MAX_LEEWAY + 1)])
def test_a_bad_leeway_env_is_an_error(value):
    with pytest.raises(ValueError, match="BEACON_AUTH_LEEWAY"):
        auth_config_from_env({**_ENV, "BEACON_AUTH_LEEWAY": value})


def test_an_empty_required_value_is_an_error():
    with pytest.raises(ValueError, match="BEACON_AUTH_SCOPE"):
        auth_config_from_env({**_ENV, "BEACON_AUTH_SCOPE": ""})


# --------------------------------------------------------------------------
# is_loopback
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "127.5.6.7", "localhost", "::1", "[::1]"]
)
def test_loopback_hosts_are_loopback(host):
    assert is_loopback(host) is True


@pytest.mark.parametrize(
    "host", ["0.0.0.0", "::", "", "example.com", "127.0.0.1.example.com", "[::]", "localhost."]
)
def test_everything_else_is_not_loopback(host):
    assert is_loopback(host) is False
