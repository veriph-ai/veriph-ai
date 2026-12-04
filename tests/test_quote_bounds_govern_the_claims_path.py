"""The quote-length bounds must govern the path the CHECKER reads, not only the wrapper.

`quote_integrity` checks `claim.quoted_texts or claim.bound_quotes`, both produced by
`extract_claims`, which calls `quoted_spans` directly. `extract_quotations` applies
`MIN_QUOTE_CHARS`/`MAX_QUOTE_CHARS` and is called nowhere in `src/`. Until this test,
`extract_claims` carried its own literal `20 <= len(...) <= 600`, so the ruled floor
(25 until c4f4b94) never reached the checker, and a further move with its pin updated
passes the whole suite while the claims path stays at 20.

Stated RELATIVE to the constants, so it holds at any value and fails on a re-split.
"""
import pytest

from beacon.extract import extract_claims
from beacon.textutil import MAX_QUOTE_CHARS, MIN_QUOTE_CHARS


def _body(n: int) -> str:
    s = ("word " * n)[:n].rstrip()
    return s + "x" * (n - len(s))


def _in_sentence(n: int) -> str:      # reaches extract.py's in-sentence path -> quoted_texts
    return (f'In Smith v. Jones, 123 F.3d 456, 460 (9th Cir. 2000), the court held '
            f'that "{_body(n)}" and so reversed.')


def _next_sentence(n: int) -> str:    # reaches the forward-binding path -> bound_quotes
    return (f'The rule is settled. Smith v. Jones, 123 F.3d 456, 460 (9th Cir. 2000). '
            f'The court explained that "{_body(n)}" in that case.')


def _kept(text: str, field: str, n: int) -> bool:
    return any(len(q) == n for c in extract_claims(text) for q in (getattr(c, field) or []))


PATHS = [(_in_sentence, "quoted_texts"), (_next_sentence, "bound_quotes")]


@pytest.mark.parametrize(("build", "field"), PATHS, ids=["in_sentence", "next_sentence"])
def test_the_claims_path_honours_the_shared_bounds(build, field) -> None:
    assert _kept(build(MIN_QUOTE_CHARS), field, MIN_QUOTE_CHARS), "the floor itself must be admitted"
    assert not _kept(build(MIN_QUOTE_CHARS - 1), field, MIN_QUOTE_CHARS - 1), (
        "a quotation one character under MIN_QUOTE_CHARS reached the checker's input")
    assert _kept(build(MAX_QUOTE_CHARS), field, MAX_QUOTE_CHARS), "the ceiling itself must be admitted"
    assert not _kept(build(MAX_QUOTE_CHARS + 1), field, MAX_QUOTE_CHARS + 1), (
        "a quotation one character over MAX_QUOTE_CHARS reached the checker's input")
