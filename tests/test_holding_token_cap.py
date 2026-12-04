"""The holding check asks the reasoning tier for up to 4,096 output tokens, not the 1,024 default.

The 4,096 cap is the shipped reasoning-tier setting. At 1,024, 53 of 752 claude-opus-4-8 holding replies
stopped at the cap with no verdict; re-called at 4,096, 53 of 53 ended
end_turn. The cap is a ceiling: it costs only the tokens used.
"""

from __future__ import annotations

import asyncio

from test_nameless_identity_ambiguous import CITATION, LONG, Authority, Claim, _ctx, _dated

from beacon.checks.holding import HoldingMisrepresentationCheck
from beacon.verifier.base import Adjudication


class _Recording:
    def __init__(self, cls) -> None:
        self.identity = cls.identity
        self.kwargs: list[dict] = []

    def assert_independent(self) -> None:
        return None

    async def adjudicate(self, **kw):
        self.kwargs.append(kw)
        return Adjudication(answer="SUPPORTED", reasoning="test reasoning")


def _run():
    from test_nameless_identity_ambiguous import _Verifier

    r = _dated(False)
    r.name_confirmed = True
    r.full_text = LONG
    r.opinion_type = "010combined"
    v = _Recording(_Verifier)
    claim = Claim(claim_id="c1", text="The court held X.", cited_authorities=[Authority(citation=CITATION)])
    asyncio.run(HoldingMisrepresentationCheck()._adjudicate(claim, claim.cited_authorities[0], r, _ctx(r, v)))
    return v


def test_the_holding_check_asks_for_4096_output_tokens():
    v = _run()
    assert len(v.kwargs) == 1, "precondition: the check must reach the verifier"
    assert v.kwargs[0].get("max_tokens") == 4096


def test_the_cap_is_a_class_setting_not_a_literal_at_the_call():
    assert HoldingMisrepresentationCheck.max_tokens == 4096
