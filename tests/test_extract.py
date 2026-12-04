"""Claim and citation extraction.

The regression tests here cover a silent-drop bug, which is the failure mode this
system can least afford. A naive sentence splitter treats the period in "Brown v.
Board" as a sentence boundary. That severs the case name from its citation and
leaves a fragment — "Wade, 410 U.S. 113 (1973)." — short enough to fall below the
minimum-length filter, so it is discarded before any check sees it.

The observable result is a verdict that says "passed" while a citation in the
document was never examined at all. Nothing surfaces; nobody can catch it. A
verifier that quietly declines to check something is worse than one that checks
and errs.
"""

from __future__ import annotations

import pytest

from beacon.extract import extract_citations, extract_claims, split_sentences


class TestSentenceSplitting:
    def test_does_not_split_on_v_in_case_names(self) -> None:
        text = "The rule is settled. Brown v. Board of Education, 347 U.S. 483 (1954)."
        sentences = split_sentences(text)
        assert any("Brown v. Board of Education" in s for s in sentences), (
            f"case name was severed at 'v.': {sentences}"
        )

    @pytest.mark.parametrize(
        "text",
        [
            "See Roe v. Wade, 410 U.S. 113 (1973).",
            "Citing 5 U.S.C. Sec. 552 and Fed. R. Civ. P. 12(b)(6).",
            "Decided by the Ninth Cir. in 2016.",
            "Acme Corp. v. Widget Inc. resolved the question.",
            "Per Hon. J. Smith, writing for the court.",
            "Filed Jan. 5 in the N.D. Cal. docket.",
        ],
    )
    def test_legal_abbreviations_do_not_end_sentences(self, text: str) -> None:
        assert len(split_sentences(text)) == 1, (
            f"split on an abbreviation: {split_sentences(text)}"
        )

    def test_real_boundaries_still_split(self) -> None:
        text = "The motion is denied. The clerk shall enter judgment. Costs are taxed."
        assert len(split_sentences(text)) == 3

    def test_single_initials_do_not_split(self) -> None:
        assert len(split_sentences("The opinion of W. E. B. Johnson controls.")) == 1


class TestCitationExtraction:
    def test_extracts_standard_reporter_citations(self) -> None:
        text = (
            "See Brown v. Board of Education, 347 U.S. 483 (1954); "
            "Roe v. Wade, 410 U.S. 113 (1973); and 992 F.3d 1104 (9th Cir. 2021)."
        )
        citations = [a.citation for a in extract_citations(text)]
        assert "347 U.S. 483" in citations
        assert "410 U.S. 113" in citations
        assert "992 F.3d 1104" in citations

    def test_captures_case_name_and_year(self) -> None:
        authorities = extract_citations("Brown v. Board of Education, 347 U.S. 483 (1954)")
        assert len(authorities) == 1
        assert authorities[0].case_name == "Brown v. Board of Education"
        assert authorities[0].year == 1954

    def test_extracted_citations_are_not_grounded(self) -> None:
        """Extraction reports what the document asserts, never confirms it."""
        authority = extract_citations("See 347 U.S. 483.")[0]
        assert authority.is_grounded is False
        assert authority.retrieved_from is None

    def test_deduplicates_repeated_citations(self) -> None:
        text = "See 347 U.S. 483. And again, 347 U.S. 483."
        assert len(extract_citations(text)) == 1

    def test_ignores_bare_numbers(self) -> None:
        assert extract_citations("We processed 347 documents across 483 custodians.") == []


class TestClaimExtraction:
    BRIEF = (
        "The Supreme Court has long held that separate educational facilities are "
        "inherently unequal. Brown v. Board of Education, 347 U.S. 483 (1954). "
        "That principle was extended in Hartwell v. Regional Transit Authority, "
        "812 F.3d 4471 (9th Cir. 2016). The Court reaffirmed the framework in "
        "Roe v. Wade, 410 U.S. 113 (1973)."
    )

    def test_every_citation_in_the_document_is_extracted(self) -> None:
        """The regression: no citation may be dropped before checking."""
        claims = extract_claims(self.BRIEF)
        found = {a.citation for c in claims for a in c.cited_authorities}
        assert found == {"347 U.S. 483", "812 F.3d 4471", "410 U.S. 113"}, (
            f"a citation was dropped during extraction: {found}"
        )

    def test_short_sentence_with_a_citation_is_kept(self) -> None:
        """The length floor filters prose, never citations."""
        claims = extract_claims("Wade, 410 U.S. 113 (1973).")
        assert len(claims) == 1
        assert claims[0].cited_authorities[0].citation == "410 U.S. 113"

    def test_uncited_legal_positions_are_kept_for_adverse_authority(self) -> None:
        text = (
            "The doctrine of qualified immunity requires that the right be clearly "
            "established at the time of the conduct."
        )
        assert len(extract_claims(text)) == 1

    def test_short_prose_without_citations_is_dropped(self) -> None:
        assert extract_claims("We disagree. Nonetheless. Truly.") == []

    def test_quoted_text_is_captured(self) -> None:
        text = (
            'The Court explained that "separate educational facilities are inherently '
            'unequal" in this context. 347 U.S. 483.'
        )
        claims = extract_claims(text)
        assert any(c.quoted_text and "inherently unequal" in c.quoted_text for c in claims)

    def test_claim_ids_are_unique(self) -> None:
        claims = extract_claims(self.BRIEF)
        assert len({c.claim_id for c in claims}) == len(claims)


class TestCitationNormalisation:
    """Briefs cite with pincites, courts and years; indexes store volume-reporter-page.

    Querying an index with the full string as written matches nothing — and a
    verifier that reads "no match" as "fabricated" condemns every correctly formed
    citation in the document. This is the false-accusation failure mode, reached
    by a different route than the full-text-search bug.
    """

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("418 U.S. 683 (1974)", "418 U.S. 683"),
            ("853 F. Supp. 2d 86, 97 (D.D.C. 2012)", "853 F. Supp. 2d 86"),
            ("492 F.3d 460, 466 (D.C. Cir. 2007)", "492 F.3d 460"),
            ("718 F.3d 986, 987", "718 F.3d 986"),
            ("347 U.S. 483", "347 U.S. 483"),
        ],
    )
    def test_strips_pincite_court_and_year(self, raw: str, expected: str) -> None:
        from beacon.extract import normalize_citation

        base, is_short = normalize_citation(raw)
        assert base == expected
        assert is_short is False

    @pytest.mark.parametrize(
        "raw", ["492 F.3d at 466", "755 N.E.2d at 598", "347 U.S. at 495"]
    )
    def test_short_forms_are_identified_not_resolved(self, raw: str) -> None:
        """A short form points back to a full citation earlier in the document.

        It has no volume-page pair of its own. Reporting it as unresolvable would
        accuse an entirely ordinary citation form.
        """
        from beacon.extract import normalize_citation

        base, is_short = normalize_citation(raw)
        assert is_short is True
        assert base is None

    def test_non_citation_text_yields_nothing(self) -> None:
        from beacon.extract import normalize_citation

        base, is_short = normalize_citation("see the discussion above")
        assert base is None
        assert is_short is False


class TestEveryQuotationInASentence:
    """Only the first quotation per sentence was ever extracted.

    ⚠️ Both fabricated *Destfino* quotations in the Gamez brief share ONE
    sentence. The second produced no finding of any kind — and the dangerous
    shape is a sentence that quotes once genuinely and once falsely, fabrication
    second, which read entirely clean.

    `textutil.quoted_spans()` already enumerated every span — it was built for the
    article-verification path and simply never called from here. Same signature as
    the unregistered check: **implemented, not connected.**
    """

    SENTENCE = (
        'The court explained that "each count incorporates all preceding counts by '
        'reference" and that plaintiffs "fail to give the defendants adequate notice '
        'of the claims against them" in Destfino v. Reiswig, 630 F.3d 952, 958.'
    )

    def test_both_quotations_are_extracted(self):
        claim = extract_claims(self.SENTENCE)[0]
        assert len(claim.quoted_texts) == 2, claim.quoted_texts
        assert claim.quoted_texts[0].startswith("each count incorporates")
        assert claim.quoted_texts[1].startswith("fail to give the defendants")

    def test_quoted_text_still_names_the_first(self):
        """Backward compatibility: existing callers keep working."""
        claim = extract_claims(self.SENTENCE)[0]
        assert claim.quoted_text == claim.quoted_texts[0]

    def test_a_claim_built_with_only_the_singular_field_is_still_checked(self):
        """The validator closes the gap the new field could otherwise open."""
        from beacon.schema import Claim

        claim = Claim(claim_id="c1", text="x", quoted_text="a quoted passage here")
        assert claim.quoted_texts == ["a quoted passage here"]

    def test_a_claim_built_with_only_the_plural_field_exposes_the_first(self):
        from beacon.schema import Claim

        claim = Claim(claim_id="c1", text="x", quoted_texts=["first one", "second one"])
        assert claim.quoted_text == "first one"
