"""The cloak: private particulars leave as substitutes, public case names leave intact.

Offline. Every promise in beacon.cloak's docstring has a test that would fail if
the promise were broken, and the disclosed limits are pinned so nobody can quietly
narrow them without a red test.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from beacon.cloak import Cloak, CloakedVerifier, CloakLeak, Kind, build_cloak
from beacon.verifier.base import Adjudication, ModelTier, Verifier, VerifierIdentity

DOC = (
    "Plaintiff Marcus Vance, an employee of Halberd Logistics, Inc., alleges that Ms. Elena "
    "Rutherford terminated him on March 3, 2024. Vance emailed hr@halberd-logistics.com and "
    "called (206) 555-0142. His SSN is 123-45-6789 and account 4402118877 was frozen. Courts "
    "have held that retaliation requires a causal link. See Burlington N. & Santa Fe Ry. Co. v. "
    "White, 548 U.S. 53, 68 (2006). The Ninth Circuit agrees. Thai v. Ashcroft, 366 F.3d 790 "
    "(9th Cir. 2004). Rutherford disputes this. The United States Supreme Court in New York "
    "Times Co. v. Sullivan set the standard. Halberd Logistics denies it."
)


class _Auth:
    def __init__(self, case_name: str) -> None:
        self.case_name = case_name


# ---------------------------------------------------------------- round trip


def test_cloak_then_uncloak_is_the_identity():
    c = build_cloak(DOC, mode="broad")
    out = c.cloak(DOC)
    assert out != DOC
    assert c.uncloak(out) == DOC


def test_private_particulars_do_not_survive_cloaking():
    out = build_cloak(DOC, mode="broad").cloak(DOC)
    for private in ("Marcus Vance", "Vance", "Elena Rutherford", "Rutherford", "Halberd Logistics",
                    "hr@halberd-logistics.com", "555-0142", "123-45-6789", "4402118877"):
        assert not re.search(rf"(?<!\w){re.escape(private)}(?!\w)", out), private


def test_strict_mode_cloaks_only_what_the_document_marks_as_a_person_or_company():
    """The shipping mode. `Elena Rutherford` has an honorific; `Marcus Vance` has a
    party role; `Halberd Logistics, Inc.` has a suffix. `Georgica Pond` — a place,
    capitalised — is left alone, and so is every Title Case phrase."""
    doc = DOC + " The Clean Air Act applies. They met at Georgica Pond."
    c = build_cloak(doc)  # strict is the default
    out = c.cloak(doc)
    for private in ("Marcus Vance", "Elena Rutherford", "Halberd Logistics"):
        assert private not in out, private
    assert "Clean Air Act" in out and "Georgica Pond" in out
    assert "person" in c.report.substitutions and "org" in c.report.substitutions


def test_abbreviated_legal_phrases_are_never_cloaked_in_either_mode():
    doc = "Under Fed. R. Civ. P. 12(b)(6) and the Clean Air Act, Nat’l Ass’n of Mfrs. objected. **Compelling Interest:** none."
    assert build_cloak(doc, mode="broad").cloak(doc) == doc
    assert build_cloak(doc, mode="strict").cloak(doc) == doc


# ------------------------------------------------- public case names survive


def test_captions_with_abbreviations_and_ampersands_pass_byte_identical():
    """The failure this module exists to avoid: renaming a reported case.

    First smoke run of this module renamed `Burlington N. & Santa Fe Ry. Co.`
    to a synthetic person, because the caption pattern did not admit `N.`,
    `Ry.` or `&`. A cloak that does that breaks every check downstream of it.
    """
    out = build_cloak(DOC, mode="broad").cloak(DOC)
    assert "Burlington N. & Santa Fe Ry. Co. v. White, 548 U.S. 53" in out
    assert "New York Times Co. v. Sullivan" in out
    assert "Thai v. Ashcroft, 366 F.3d 790" in out


def test_an_authority_case_name_is_allowlisted_even_without_a_caption_in_the_text():
    doc = "Destfino Reiswig is the plaintiff here. The Destfino court so held."
    without = build_cloak(doc, mode="broad").cloak(doc)
    assert "Destfino Reiswig" not in without  # name-shaped, unknown: cloaked
    with_auth = build_cloak(doc, [_Auth("Destfino v. Reiswig")], mode="broad").cloak(doc)
    assert with_auth == doc  # both tokens are a cited case's parties: untouched


def test_DISCLOSED_LIMIT_a_party_sharing_a_surname_with_a_cited_case_is_not_cloaked():
    """Pinned so the limit cannot be narrowed silently. The allowlist wins."""
    doc = "Our client, Robert White, was fired. See Burlington N. & Santa Fe Ry. Co. v. White."
    out = build_cloak(doc, mode="broad").cloak(doc)
    assert "Robert White" in out


# ----------------------------------------------------------- consistency


def test_the_same_real_value_maps_to_the_same_substitute_everywhere():
    c = build_cloak(DOC, mode="broad")
    out = c.cloak(DOC)
    fake_full = c.cloak("Marcus Vance")
    fake_surname = fake_full.split()[-1]
    assert out.count(fake_full) == 1
    # the bare surname later in the document inherits the fake surname
    assert re.search(rf"\b{fake_surname} emailed", out)


def test_an_org_and_its_bare_stem_share_one_substitute():
    c = build_cloak(DOC, mode="broad")
    full = c.cloak("Halberd Logistics, Inc.")
    stem = c.cloak("Halberd Logistics")
    assert full.startswith(stem), (full, stem)
    assert full.endswith(" LLC")


def test_substitutes_are_deterministic_per_document_and_differ_across_documents():
    a = build_cloak(DOC, mode="broad").cloak("Marcus Vance")
    b = build_cloak(DOC, mode="broad").cloak("Marcus Vance")
    other = build_cloak(DOC + " Appendix A.", mode="broad").cloak("Marcus Vance")
    assert a == b
    assert a != other


# ---------------------------------------------------- structured classes


def test_structured_classes_keep_their_shape():
    c = build_cloak(DOC, mode="broad")
    out = c.cloak(DOC)
    phone = re.search(r"called (\(\d{3}\) \d{3}-\d{4})", out)
    assert phone and phone.group(1) != "(206) 555-0142"
    assert re.search(r"SSN is 900-\d{2}-\d{4}", out)  # 900-series is never issued
    assert re.search(r"account \d{10} was", out)
    assert re.search(r"emailed user\d{4}@example\.invalid", out)
    assert c.report.substitutions == {"email": 1, "org": 2, "person": 4, "phone": 1, "ssn": 1, "account": 1}


def test_citation_page_numbers_and_years_are_not_mistaken_for_accounts():
    doc = "Smith v. Jones, 548 U.S. 53, 68 (2006); 366 F.3d 790; 2024 WL 1234567."
    assert build_cloak(doc, mode="broad").cloak(doc) == doc


# ---------------------------------------------------------- fail closed


def test_assert_clean_refuses_outgoing_text_that_carries_a_real_value():
    c = Cloak({"Marcus Vance": ("Julio Schmidt", Kind.PERSON)})
    with pytest.raises(CloakLeak) as exc:
        c.assert_clean("The brief asserts Marcus Vance was fired.")
    assert "Marcus Vance" not in str(exc.value)  # the exception must not be the leak
    assert "person" in str(exc.value)


def test_assert_restored_refuses_incoming_text_where_a_substitute_survived():
    c = Cloak({"Marcus Vance": ("Julio Schmidt", Kind.PERSON)})
    with pytest.raises(CloakLeak):
        c.assert_restored("julio schmidt was terminated")  # case-insensitive


# ------------------------------------------------------------- wrapper


class _Recorder(Verifier):
    def __init__(self, reasoning_template: str) -> None:
        self.seen: dict | None = None
        self._t = reasoning_template

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity(
            provider="fake", model="fake", tier=ModelTier.REASONING,
            separately_provisioned=True, proxied_through_caller=False,
        )

    async def adjudicate(self, *, question, source_material, claim, max_tokens=1024):
        self.seen = {"question": question, "source_material": source_material, "claim": claim}
        # the model echoes the (fake) name it was given, as a real model would
        name = re.search(r"asserts: (\w+ \w+)", claim)
        return Adjudication(answer="NOT_SUPPORTED", reasoning=self._t.format(name=name.group(1) if name else "?"), confidence=0.8)


def test_wrapper_cloaks_the_claim_leaves_the_question_and_source_and_restores_the_answer():
    inner = _Recorder("The opinion says nothing about {name}.")
    v = CloakedVerifier(inner, build_cloak(DOC, mode="broad"))
    adj = asyncio.run(v.adjudicate(
        question="Does the source support the claim?",
        source_material="OPINION TEXT: the court affirmed.",
        claim="The brief asserts: Marcus Vance was fired in retaliation.",
    ))
    assert "Marcus Vance" not in inner.seen["claim"]
    assert inner.seen["question"] == "Does the source support the claim?"
    assert inner.seen["source_material"] == "OPINION TEXT: the court affirmed."
    assert adj.reasoning == "The opinion says nothing about Marcus Vance."
    assert adj.confidence == 0.8
    assert v.cloak_report.calls == 1


def test_wrapper_can_cloak_the_source_too_when_asked():
    inner = _Recorder("x")
    v = CloakedVerifier(inner, build_cloak(DOC, mode="broad"), cloak_source=True)
    asyncio.run(v.adjudicate(question="q", source_material="Marcus Vance testified.", claim="c"))
    assert "Marcus Vance" not in inner.seen["source_material"]


def test_wrapper_identity_is_the_inner_identity():
    inner = _Recorder("x")
    assert CloakedVerifier(inner, build_cloak(DOC, mode="broad")).identity == inner.identity


# --------------------------------------------------------- not wired


def test_the_cloak_is_wired_into_no_check_and_no_gate():
    """It is a prototype with an unmeasured effect on verdicts. Until
    evals/cloak_measure.py has a number, nothing constructs it."""
    src = Path(__file__).resolve().parents[1] / "src" / "beacon"
    # Searched in Python, not with grep: Windows has no grep.
    pattern = re.compile(r"CloakedVerifier|build_cloak")
    hits = {p.name for p in src.rglob("*.py") if pattern.search(p.read_text(encoding="utf-8"))}
    assert hits == {"cloak.py"}, hits
