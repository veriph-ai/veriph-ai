"""The Word report prints a finding's summary and basis exactly as the finding gives them.

A finding's text joins the product's words with text from the brief or a source record: a case
name, a citation, a quoted passage. Published 1.2.0 tidied that whole string for the report:
it lowered words in capitals, dropped a parenthesized word in capitals, reworded "ground truth",
wrote "This tool" for the product name at a sentence start and capitalized the first letter.
Each of those changed brief or source text. The report never alters brief or source text, so
none of them applies to a finding's text. The terminal and JSON already print it as written.
All names and texts here are made up, except the case name Beacon Theatres, Inc. v. Westover.
"""

from beacon import docx_report as R


def test_an_all_caps_caption_is_printed_as_written():
    s = "Citation 359 U.S. 500 matched BEACON THEATRES, INC. v. WESTOVER (1959)."
    assert R.plain(s) == s


def test_an_acronym_in_a_quotation_is_kept():
    for s in ('Quotation "the plan (ERISA) governs" not found in 512 F.3d 101.',
              "Citation 118 F.3d 44 matched Beacon (ERISA) Plan v. Harbor LLC (1st Cir. 1997).",
              'Quotation "the agency (EPA) and the board (NLRB) agreed" not found in 512 F.3d 101.'):
        assert R.plain(s) == s


def test_ground_truth_in_a_quotation_is_kept():
    s = ('Quotation "with ground truth unavailable, the lab lacked a ground-truth baseline" '
         "not found in 512 F.3d 101.")
    assert R.plain(s) == s


def test_the_product_name_in_a_quotation_and_a_lower_case_name_are_kept():
    for s in ('Quotation "The audit closed. veriph.ai was named as a vendor." not found in 512 F.3d 101.',
              "eBay Inc. is cited as 2007; the decision is from 2006."):
        assert R.plain(s) == s


# ---- the comment's short statement keeps an adverse authority's name (1.2.1) ----

def _adverse(name: str, citation: str = "77 F.4th 102"):
    from beacon.schema import CheckClass, Determination, Finding, Severity
    return Finding.model_construct(
        check=CheckClass.ADVERSE_AUTHORITY_OMISSION, determination=Determination.FLAGGED,
        severity=Severity.ADVISORY, basis="b",
        summary=(f"Worth a second look: {name} ({citation}) may be binding authority contrary to "
                 "this position"))


def test_a_case_name_with_a_line_break_keeps_the_adverse_authority():
    """A case name from a source record may hold a line break. 1.2.0 then printed "Adverse-
    authority search incomplete." and dropped the name, on a flagged finding."""
    from beacon import annotate as AN
    out = AN.statement(_adverse("Orton Mills Corp.\nv. Pell"))
    assert out.startswith("Possible adverse authority: "), out
    assert "Orton Mills Corp." in out and "v. Pell" in out, out


def test_control_a_one_line_case_name_keeps_the_adverse_authority():
    from beacon import annotate as AN
    assert AN.statement(_adverse("Orton v. Pell")) == "Possible adverse authority: Orton v. Pell (77 F.4th 102)."
