"""A curly quotation over 600 characters: who reads it, and who says it was not read.

Attribution reads curly quotations of up to `MAX_ATTRIBUTED_QUOTE_CHARS`
characters, so that a credit beside a long press-release quotation can anchor
to it. Quote integrity and the attachment check read up to 600 only.

Raising the shared 600 bound would be wrong. A 700-character quotation would
then pair, so quote integrity would stop reporting it as NOT checked, while
the claim extractor still drops it for length: the quotation would go
unchecked with nothing said.

Stated limit: the attachment check reads `quoted_spans`, so a quotation over
600 characters is invisible to it. It is a measured port, and this change does
not re-measure it.
"""

from __future__ import annotations

import asyncio

from beacon.attribution import MAX_ATTRIBUTED_QUOTE_CHARS, _attribution_spans
from beacon.checks.base import CheckContext
from beacon.checks.quote_integrity import QuoteIntegrityCheck
from beacon.groundtruth.courtlistener import Resolution
from beacon.schema import Authority, Claim, Determination, MatterContext
from beacon.textutil import (
    long_curly_quoted_spans,
    quoted_spans,
    unpaired_quote_marks,
)

SHORT = "the defendants could not tell which claims applied to them"
WORDS = "the panel held that notice must reach every party in time "


def _body(length: int) -> str:
    return (WORDS * (length // len(WORDS) + 1))[:length]


def _curly(length: int) -> str:
    return f"“{_body(length)}”"


# --- the bounds meet with no gap and no overlap ---------------------------------


def test_600_is_read_by_quoted_spans_only() -> None:
    text = f"The court said {_curly(600)} here."
    assert [len(inner) for _, _, inner in quoted_spans(text)] == [600]
    assert long_curly_quoted_spans(text, MAX_ATTRIBUTED_QUOTE_CHARS) == []
    assert unpaired_quote_marks(text) == 0


def test_601_is_read_by_the_long_helper_only() -> None:
    text = f"The court said {_curly(601)} here."
    assert quoted_spans(text) == []
    assert [len(i) for _, _, i in long_curly_quoted_spans(text, MAX_ATTRIBUTED_QUOTE_CHARS)] == [601]
    assert unpaired_quote_marks(text) == 2


def test_attribution_reads_every_length_once_up_to_its_cap() -> None:
    for length in (20, 599, 600, 601, 700, MAX_ATTRIBUTED_QUOTE_CHARS):
        text = f"The court said {_curly(length)} here."
        assert [len(i) for _, _, i in _attribution_spans(text)] == [length], length
    over = f"The court said {_curly(MAX_ATTRIBUTED_QUOTE_CHARS + 1)} here."
    assert _attribution_spans(over) == []


def test_a_cap_at_or_under_600_reads_nothing_long() -> None:
    text = f"The court said {_curly(700)} here."
    assert long_curly_quoted_spans(text, 600) == []


# --- the guard: quote integrity still says a 700-character quotation was not checked ---


class _Identity:
    def attest(self) -> str:
        return "none/none [test] test direct"


class _Verifier:
    identity = _Identity()

    def assert_independent(self) -> None:
        return None


class _Audit:
    def append(self, *a, **k) -> str:
        return "no-audit"


class _Nothing:
    name = "test"

    def corpus_version(self):
        return {"snapshot": "test"}

    async def resolve(self, citation, *, need_text=False, asserted_name=None):
        return Resolution(found=False, unavailable_reason="test")

    async def search(self, q, *, jurisdiction=None, limit=10):
        return []


def _findings(text: str, quoted: list[str]) -> list:
    ctx = CheckContext(
        ground_truth=_Nothing(), verifier=_Verifier(), audit=_Audit(),
        correlation_id="t", context=MatterContext(jurisdiction="ca9"), content_digest="t",
    )
    claim = Claim(claim_id="c1", text=text, quoted_texts=quoted,
                  cited_authorities=[Authority(citation="630 F.3d 952")])
    return asyncio.run(QuoteIntegrityCheck().run([claim], ctx)).findings


def test_a_700_character_quotation_beside_a_checked_one_reads_not_checked() -> None:
    # The checked short quotation must not stand for the long one.
    text = f"The court said “{SHORT},” and then {_curly(700)} Destfino, 630 F.3d 952."
    assert unpaired_quote_marks(text) == 2
    further = [f for f in _findings(text, [SHORT]) if "further quotation" in f.summary]
    assert len(further) == 1
    assert further[0].determination is Determination.UNVERIFIED
    assert "NOT checked" in further[0].basis


def test_a_lone_700_character_quotation_reads_not_extracted() -> None:
    text = f"The court said {_curly(700)} Destfino, 630 F.3d 952."
    found = [f for f in _findings(text, []) if "not extracted" in f.summary]
    assert len(found) == 1
    assert found[0].determination is Determination.UNVERIFIED


def test_the_attachment_limit_a_700_character_quotation_has_no_span_there() -> None:
    # The attachment check reads `quoted_spans`; pinned so a change is a decision.
    assert quoted_spans(f"The court said {_curly(700)} here.") == []
