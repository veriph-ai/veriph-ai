"""A quotation that ends a sentence, period inside the marks, then a sentence citing another case.

The splitter does not break after `."`, so both sentences were one claim, and the quotation
bound to the next sentence's citation. Words from the next case attributed to the first read
"confirmed in" the next case: a false pass. The first case's own words read "not verified".
A bare citation sentence after the quotation still names its source. All texts are made up;
the gate tests use the local-store fixture of test_lookup_endpoint.
"""
import asyncio
import tempfile
from pathlib import Path

import pytest

from beacon.extract import extract_claims
from beacon.gate import SubmissionGate, default_registry
from beacon.provenance import AuditLog
from beacon.schema import CheckClass, Determination, VerificationRequest
from test_gate import StubVerifier
from test_lookup_endpoint import _local, world  # noqa: F401

LEAD = 'In Smith v. Jones, 111 F.3d 1, 5 (9th Cir. 1999), the court held that '
QUOTE = "the rule is plain and admits no exception"


def _bound(text):
    return [c.quote_citations for c in extract_claims(text) if c.quoted_texts]


@pytest.mark.parametrize("text", [
    f'{LEAD}"{QUOTE}." See also Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).',
    f'{LEAD}"{QUOTE}." The court in Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), agreed.',
    f'{LEAD}\u201c{QUOTE}.\u201d See also Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).',
    f'{LEAD}"{QUOTE}!" Cf. Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).',
    f'{LEAD}"{QUOTE}." See Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).',
], ids=["A see also", "C plain sentence", "D curly", "exclamation, Cf.", "See"])
def test_a_quotation_ending_its_sentence_binds_to_the_citation_before_it(text):
    assert _bound(text) == [["111 F.3d 1"]]


@pytest.mark.parametrize("text,bound", [
    (f'{LEAD}"{QUOTE}". See also Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).', [["111 F.3d 1"]]),
    (f'{LEAD}"{QUOTE}." The point is settled.', [["111 F.3d 1"]]),
    (f'Under Smith v. Jones, 111 F.3d 1 (9th Cir. 1999), courts apply the rule that "{QUOTE}." '
     'Roe v. Doe, 222 F.3d 2, 6 (9th Cir. 2000).', [["222 F.3d 2"]]),
    (f'The court held that "{QUOTE}." Roe v. Doe, 222 F.3d 2, 6 (9th Cir. 2000).', [["222 F.3d 2"]]),
    (f'{LEAD}"{QUOTE}" in Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).', [["222 F.3d 2"]]),
    ('Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), settled it. Under Smith v. Jones, 111 F.3d 1 '
     f'(9th Cir. 1999), courts apply the rule that "{QUOTE}." Roe, 222 F.3d at 6.', [["222 F.3d 2"]]),
], ids=["B period outside", "E no second cite", "bare citation sentence after a cited lead",
        "bare citation sentence, no cite before", "no sentence end", "short-form citation sentence"])
def test_the_controls_bind_as_before(text, bound):
    assert _bound(text) == bound


BROWN_Q = "Segregation of children in public schools solely on the basis of race deprives them"
AYERS_Q = "The petition is denied for want of merit here"
BROWN_LEAD = "Our reading follows Brown v. Board of Education, 347 U.S. 483, 494 (1954), which said "
SEE_AYERS = " See also Ayers v. Hilliard, 172 F.3d 867 (1999)."


def _quote_rows(world, text):  # noqa: F811
    with tempfile.TemporaryDirectory() as d:
        v = asyncio.run(SubmissionGate(registry=default_registry(), ground_truth=_local(world[0]),
                                       verifier=StubVerifier(), audit=AuditLog(Path(d) / "a.jsonl"))
                        .verify(VerificationRequest(output_text=text, checks=None)))
    return [(f.determination, f.summary) for f in v.findings
            if f.check is CheckClass.QUOTE_INTEGRITY and f.determination is not Determination.NOT_APPLICABLE]


def test_words_from_the_next_case_are_not_confirmed_against_it(world):  # noqa: F811
    rows = _quote_rows(world, f'{BROWN_LEAD}"{AYERS_Q}."{SEE_AYERS}')
    assert len(rows) == 1 and rows[0][0] is Determination.UNVERIFIED, rows
    assert "347 U.S. 483" in rows[0][1] and "172 F.3d 867" not in rows[0][1], rows


def test_the_first_case_own_words_are_confirmed_in_it(world):  # noqa: F811
    rows = _quote_rows(world, f'{BROWN_LEAD}"{BROWN_Q}."{SEE_AYERS}')
    assert rows == [(Determination.VERIFIED, "Quotation confirmed in 347 U.S. 483 (exact)")], rows


@pytest.mark.parametrize("text,determination,cite", [
    (f'{BROWN_LEAD}"{BROWN_Q}".{SEE_AYERS}', Determination.VERIFIED, "347 U.S. 483"),
    (f'{BROWN_LEAD}"{BROWN_Q}." The point is settled.', Determination.VERIFIED, "347 U.S. 483"),
    (f'{BROWN_LEAD}"{AYERS_Q}".{SEE_AYERS}', Determination.UNVERIFIED, "347 U.S. 483"),
    (f'{BROWN_LEAD}"{AYERS_Q}." The point is settled.', Determination.UNVERIFIED, "347 U.S. 483"),
], ids=["B outside", "C single", "W outside", "W single"])
def test_the_gate_controls_read_as_before(world, text, determination, cite):  # noqa: F811
    rows = _quote_rows(world, text)
    assert len(rows) == 1 and rows[0][0] is determination and cite in rows[0][1], rows


SMITH_QUOTE = f'{LEAD}"{QUOTE}." '


@pytest.mark.parametrize("name", [
    "Doe v. Roe", "In re Doe", "Ex parte Doe", "Matter of Doe", "Estate of Doe", "In re Marriage of Doe",
    "In re Application of Doe", "Doe ex rel. Roe v. Smith", "State ex rel. Doe v. Roe", "Doe v. Roe, Inc.",
    "Smith, Inc. v. Doe", "Doe v. Roe et al.", "Doe v. Roe (In re Roe)", "People v. Doe", "de la Cruz v. Doe",
    "McDonald v. City of Chicago", "Pe\u00f1a v. Doe", "Doe v. U.S. Dep't of Labor", "NLRB v. Doe", "Doe I v. Roe",
    "United States v. $124,700 in U.S. Currency",
])
def test_a_bare_citation_sentence_names_the_quotation_source_whatever_the_name_form(name):
    assert _bound(f"{SMITH_QUOTE}{name}, 222 F.3d 2, 6 (9th Cir. 2000).") == [["222 F.3d 2"]]


@pytest.mark.parametrize("tail", [
    "See, e.g., Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).", "Accord Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).",
    "But see Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).", "See generally Roe v. Doe, 222 F.3d 2 (9th Cir. 2000).",
    "However, Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), disagreed.",
    "In Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), the court agreed.",
])
def test_a_signal_or_prose_sentence_does_not_take_the_quotation(tail):
    assert _bound(SMITH_QUOTE + tail) == [["111 F.3d 1"]]


@pytest.mark.parametrize("name", ["Ayers v. Hilliard", "Ayers v. Hilliard, Inc."])
def test_a_quotation_cited_by_the_next_sentence_is_confirmed_in_that_case(world, name):  # noqa: F811
    rows = _quote_rows(world, f'{BROWN_LEAD}"{AYERS_Q}." {name}, 172 F.3d 867, 870 (1999).')
    assert len(rows) == 1 and rows[0][0] is Determination.VERIFIED and "172 F.3d 867" in rows[0][1], rows


@pytest.mark.parametrize("name", [
    "Doe, Jr. v. Roe", "Doe v. eBay, Inc.", "Doe v. Roe et ux.", "Doe d/b/a Roe Co. v. Smith",
    "Doe on behalf of Roe v. Smith", "Doe v. Roe, LLP", "Doe v. Roe, S.A.", "Doe v. Roe, P.A.", "Doe v. Roe, PLLC",
    "Roe, Ltd. v. Doe", "Commonwealth v. Doe",
])
def test_more_name_forms_bind_forward(name):
    assert _bound(f"{SMITH_QUOTE}{name}, 222 F.3d 2, 6 (9th Cir. 2000).") == [["222 F.3d 2"]]


ROE = "Roe v. Doe, 222 F.3d 2 (9th Cir. 2000)"


@pytest.mark.parametrize("tail", [
    f"The Ninth Circuit in {ROE}, agreed.", f"This Court in {ROE}, agreed.",
    f"The Supreme Court of Ohio in {ROE}, agreed.", f"Justice Roe in {ROE}, agreed.",
    f"Likewise the Ninth Circuit, in {ROE}, agreed.", f"But the Ninth Circuit in {ROE}, agreed.",
    f"Indeed {ROE}, agreed.", "Thus Roe v. Doe, 222 F.3d 2, 6 (9th Cir. 2000).", f"Later, {ROE}, followed it.",
    f"{ROE}, agreed.",
])
def test_prose_with_a_capitalized_subject_does_not_take_the_quotation(tail):
    assert _bound(SMITH_QUOTE + tail) == [["111 F.3d 1"]]


RD = "Roe v. Doe, 222 F.3d 2, 6 (9th Cir. 2000)"


@pytest.mark.parametrize("tail", [
    f"{RD}; see also Poe v. Coe, 333 F.3d 3 (2d Cir. 2001).", f"{RD}; Poe v. Coe, 333 F.3d 3 (2d Cir. 2001).",
    f"{RD}; cf. In re Poe, 333 F.3d 3 (2d Cir. 2001).", "Roe v. Doe, 222 F.3d 2, passim (9th Cir. 2000).",
    "As You Sow v. Doe, 222 F.3d 2, 6 (9th Cir. 2000).", f"{RD}, amended, 333 F.3d 3 (9th Cir. 2001).",
    f"{RD}, as amended, 333 F.3d 3 (9th Cir. 2001).", f"{RD}, cert. denied, 333 U.S. 4 (2001).",
    f"{RD}, aff'd, 333 U.S. 4 (2001).", f"{RD}, rev'd on other grounds, 333 U.S. 4 (2001).",
])
def test_string_citations_pinpoints_and_history_still_name_the_source(tail):
    assert _bound(SMITH_QUOTE + tail) == [["222 F.3d 2"]]


@pytest.mark.parametrize("tail", [
    "Roe v. Doe, 222 F.3d 2 (9th Cir. 2000); the court there agreed.",
    "Roe v. Doe, 222 F.3d 2 (9th Cir. 2000); see also Poe v. Coe, 333 F.3d 3 (2d Cir. 2001), which agreed.",
    "Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), agreed in part.",
    "Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), denied relief.",
    "As the court in Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), held, it is plain.",
    "As Roe v. Doe, 222 F.3d 2 (9th Cir. 2000), explains, it is plain.",
])
def test_prose_after_a_history_word_or_a_semicolon_does_not_take_the_quotation(tail):
    assert _bound(SMITH_QUOTE + tail) == [["111 F.3d 1"]]


@pytest.mark.parametrize("subject", ["The Fifth Circuit", "This Court", "Justice Smith"])
def test_a_capitalized_subject_in_the_next_case_does_not_confirm_its_words(world, subject):  # noqa: F811
    rows = _quote_rows(world, f'{BROWN_LEAD}"{AYERS_Q}." {subject} in Ayers v. Hilliard, 172 F.3d 867 (1999), agreed.')
    assert len(rows) == 1 and rows[0][0] is Determination.UNVERIFIED, rows
    assert "347 U.S. 483" in rows[0][1] and "172 F.3d 867" not in rows[0][1], rows


@pytest.mark.parametrize("tail", [
    f"{RD}, as in Brown.", f"{RD}, in part.", f"{RD}, on appeal.", f"{RD}, by Justice Roe.", f"{RD}, denied.",
    f"{RD}, and Doe v. Poe, 333 F.3d 3 (2d Cir. 2001), agreed.", f"{RD}, for the Ninth Circuit.",
    f"{RD}; so too Poe v. Coe, 333 F.3d 3 (2d Cir. 2001).", f"{RD}, other courts in accord.",
])
def test_history_connector_words_without_a_history_word_are_prose(tail):
    assert _bound(SMITH_QUOTE + tail) == [["111 F.3d 1"]]


@pytest.mark.parametrize("tail", [
    f"{RD}; see, e.g., Poe v. Coe, 333 F.3d 3 (2d Cir. 2001); cf. Moe v. Loe, 444 F.3d 4 (3d Cir. 2002).",
    f"{RD}, aff'd in part, rev'd in part on other grounds, 333 U.S. 4 (2001).",
    f"{RD}; In re Poe, 333 F.3d 3 (2d Cir. 2001).", f"{RD}; Doe v. Poe, 333 F.3d 3 (2d Cir. 2001).",
    f"{RD}, reh'g denied, 333 F.3d 3 (9th Cir. 2001).", f"{RD}, cert. dismissed, 333 U.S. 4 (2001).",
    f"{RD}, appeal dismissed, 333 U.S. 4 (2001).",
])
def test_history_with_a_head_word_and_string_citations_name_the_source(tail):
    assert _bound(SMITH_QUOTE + tail) == [["222 F.3d 2"]]


@pytest.mark.parametrize("tail", [
    f"{RD}, vacated as moot, 333 U.S. 4 (2001).", f"{RD}, superseded by statute, 42 U.S.C. 1983.",
])
def test_unsure_binds_back_history_words_off_the_lists_are_a_stated_cost(tail):
    # "moot" and "statute" are on neither the head nor the connector list, so these read
    # "not verified" for the earlier case: a lost VERIFIED, never a false confirmation.
    assert _bound(SMITH_QUOTE + tail) == [["111 F.3d 1"]]


@pytest.mark.parametrize("ending", ["as in Brown", "by Justice Roe"])
def test_a_prose_ending_after_the_next_case_does_not_confirm_its_words(world, ending):  # noqa: F811
    rows = _quote_rows(world, f'{BROWN_LEAD}"{AYERS_Q}." Ayers v. Hilliard, 172 F.3d 867 (1999), {ending}.')
    assert len(rows) == 1 and rows[0][0] is Determination.UNVERIFIED, rows
    assert "347 U.S. 483" in rows[0][1] and "172 F.3d 867" not in rows[0][1], rows
