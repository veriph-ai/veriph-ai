"""`_verify` refuses a token whose `exp` or `nbf` is not a finite number.

A NaN or an infinity passes `isinstance(value, (int, float))`; `_is_number`
is what refuses it. Each test here calls `JwtTokenVerifier(config)._verify`
DIRECTLY instead of `verify_token`: `verify_token` turns every exception into
`None`, so a crash inside `_verify` would look exactly like a refusal. Called
directly, a raise fails the test.

The tokens are minted with `tests/test_mcp_auth.py`'s helpers. PyJWT's encoder
writes NaN and infinity as `NaN`/`Infinity` (Python's `json` allows them) and
its decoder reads them back as floats, so the encoder does not refuse a
non-finite number here and no payload bytes are signed by hand.

Each of the four tests fails when the `_is_number` guards are replaced by
`isinstance`. A NaN or an infinite `exp` then reaches `int(exp)` at the end of
`_verify`, which raises `ValueError` or `OverflowError` rather than returning
None. A NaN or an infinite `nbf` with a valid `exp` passes every check and
returns an `AccessToken`, so `is None` fails. The finite control at the bottom
shows the same direct call returns a token when both claims are finite, so the
four tests are not passing merely because `_verify` returns None for
everything.
"""

from __future__ import annotations

import time

from beacon.mcp_auth import JwtTokenVerifier
from test_mcp_auth import RSA_SIGNER, make_config, token_for, write_jwks


def _config(tmp_path):
    return make_config(write_jwks(tmp_path / "jwks.json", RSA_SIGNER))


def _verify(config, token):
    """Call `_verify` directly: a raise here is a test failure, not a refusal."""
    return JwtTokenVerifier(config)._verify(token)


def test_a_nan_exp_is_refused(tmp_path):
    assert _verify(_config(tmp_path), token_for(RSA_SIGNER, exp=float("nan"))) is None


def test_a_positive_infinity_exp_is_refused(tmp_path):
    assert _verify(_config(tmp_path), token_for(RSA_SIGNER, exp=float("inf"))) is None


def test_a_nan_nbf_is_refused_with_a_valid_exp(tmp_path):
    assert _verify(_config(tmp_path), token_for(RSA_SIGNER, nbf=float("nan"))) is None


def test_a_negative_infinity_nbf_is_refused_with_a_valid_exp(tmp_path):
    assert _verify(_config(tmp_path), token_for(RSA_SIGNER, nbf=float("-inf"))) is None


def test_a_finite_exp_and_nbf_verifies(tmp_path):
    """CONTROL: the same direct call returns a token when both claims are finite.

    Without this, the four refusals above could pass because `_verify` returns
    None for every token, which is what a broken call path would look like.
    """
    now = int(time.time())
    token = token_for(RSA_SIGNER, exp=now + 300, nbf=now - 10)
    verified = _verify(_config(tmp_path), token)
    assert verified is not None
    assert verified.token == token
