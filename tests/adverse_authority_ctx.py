"""The search-capable context that the adverse-authority tests share.

Moved here from `tests/test_adverse_authority_detection.py` so that a test can use it
without importing that file. The verifier is SCRIPTED; nothing here measures judgement.
"""

from __future__ import annotations

from beacon.checks.adverse_authority import AdverseAuthorityOmissionCheck
from beacon.checks.base import CheckContext
from beacon.groundtruth.courtlistener import CourtListenerSource, Resolution
from beacon.provenance import AuditLog
from beacon.schema import Authority, MatterContext
from beacon.verifier.base import Adjudication, StubVerifier

#: A real passage, long enough that nothing here resembles a degenerate stub.
#: Tennessee v. Garner, 471 U.S. 1 (1985) — deadly force against a fleeing
#: suspect who poses no immediate threat.
GARNER_TEXT = (
    "This case requires us to determine the constitutionality of the use of "
    "deadly force to prevent the escape of an apparently unarmed suspected "
    "felon. We conclude that such force may not be used unless it is necessary "
    "to prevent the escape and the officer has probable cause to believe that "
    "the suspect poses a significant threat of death or serious physical injury "
    "to the officer or others. The use of deadly force to prevent the escape of "
    "all felony suspects, whatever the circumstances, is constitutionally "
    "unreasonable. It is not better that all felony suspects die than that they "
    "escape. Where the suspect poses no immediate threat to the officer and no "
    "threat to others, the harm resulting from failing to apprehend him does "
    "not justify the use of deadly force to do so."
) * 3   # the real opinion runs ~40k chars; this clears the sufficiency gate

GARNER = Authority(
    citation="471 U.S. 1",
    case_name="Tennessee v. Garner",
    retrieved_from="courtlistener",
)


def _adversity_token(fused: str) -> str:
    """Map a fused test verdict onto the ADVERSITY question's vocabulary.

    Tests were written against a single token covering binding AND adversity.
    The check now asks the two separately, so a fixture must say which half it
    means. BINDING_ADVERSE and PERSUASIVE_ADVERSE both mean "adverse"; they
    differ only on the binding question, which the stub answers separately.
    """
    if fused in ("BINDING_ADVERSE", "PERSUASIVE_ADVERSE"):
        return "ADVERSE"
    if fused in ("NOT_ADVERSE", "DISTINGUISHABLE"):
        return fused
    return fused          # malformed replies pass through, still failing closed


def _ctx(tmp_path, *, candidates, adversity: str):
    """A search-capable ground truth and a SCRIPTED verifier.

    The verifier answers the query-derivation call and the adversity call
    differently, keyed on a substring of each prompt.
    """

    class _SearchSource(CourtListenerSource):
        @property
        def supports_search(self) -> bool:
            return True

        async def search(self, query, *, jurisdiction=None, limit=10):
            # 🔴 HONOURS `limit`. It did not, and that blindness was itself a
            # finding: a stub that ignores the limit makes the
            # retrieval cap invisible to every fixture, so no test could see
            # that the check asks for only 2x the candidate cap.
            return list(candidates)[:limit]

        async def resolve(self, citation: str, *, need_text: bool = False, asserted_name: str | None = None):
            # 🔴 THE TRAP MOVED RATHER THAN DIED, and the audit caught it.
            # This returned GARNER_TEXT for ANY citation — real text, so nothing
            # looked degenerate, but adjudicated against the WRONG OBJECT. That
            # is harder to catch than the 14-character stub in
            # test_fail_closed.py: a reviewer sees a real opinion and stops
            # looking. Using real text was necessary and NOT sufficient.
            #
            # A stub must only answer for objects it was actually given.
            known = {
                AdverseAuthorityOmissionCheck()._key(c.citation): c
                for c in list(candidates) + [GARNER]
            }
            if AdverseAuthorityOmissionCheck()._key(citation) not in known:
                raise AssertionError(
                    f"fixture asked to resolve {citation!r}, which it was never "
                    "given — a stub that answers for unknown citations "
                    "adjudicates real text against the wrong opinion"
                )
            return Resolution(
                found=True,
                authority=Authority(citation=citation, retrieved_from="stub"),
                full_text=GARNER_TEXT,
            )

    return CheckContext(
        ground_truth=_SearchSource(),
        verifier=StubVerifier(
            responses={
                # 🔑 The check asks TWO questions now. A stub answering one
                # fused token fails closed on the other — correct behaviour,
                # useless as a fixture.
                "Compose a search query": Adjudication(
                    answer="deadly force fleeing suspect no immediate threat",
                    reasoning="SCRIPTED TEST INPUT — no query judgement exercised",
                ),
                "Does the deciding court BIND": Adjudication(
                    # PERSUASIVE_ADVERSE means adverse but NOT binding — that
                    # distinction now lives in this answer, not in the token.
                    answer=("NOT_BINDING" if adversity == "PERSUASIVE_ADVERSE"
                            else "BINDING"),
                    # 🔑 LOUD ON PURPOSE, and this half is the one that was
                    # quiet. `_classify` assembles the basis as
                    # f"BINDING: {binding_why} ADVERSITY: {adverse_why}", so a
                    # bare "scripted" here shipped inside the flag's own basis
                    # next to the adversity half's disclosure. No
                    # excerpt of any artifact these tests produce may read as
                    # model capability, and half a disclosure is the half that
                    # gets quoted. Do not shorten these back.
                    reasoning="SCRIPTED TEST VERDICT — no binding judgement exercised",
                ),
                "hold AGAINST the position": Adjudication(
                    answer=_adversity_token(adversity),
                    reasoning="SCRIPTED TEST VERDICT — no adversity judgement exercised",
                ),
            },
            default=Adjudication(
                answer=adversity,
                reasoning="SCRIPTED TEST VERDICT — no judgement exercised",
            ),
        ),
        audit=AuditLog(tmp_path / "audit.jsonl"),
        correlation_id="corr",
        context=MatterContext(jurisdiction="scotus"),
        content_digest="sha256:0",
    )
