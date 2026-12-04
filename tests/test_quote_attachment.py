"""Quote-to-citation attachment, variant 4, ported from a selftest.

Every case here is a selftest case run with `--v4`, so the src module and the measurement
that licensed it are held to the same examples.
Each withholding resolution is shown FIRING (a cross pair moves) and each kept one is
shown NOT firing (the pair stands). The last class checks the pairs the rule must never
touch: the quotation's own citation, and a citation nested in its own chain.
"""

from __future__ import annotations

import pytest

from beacon.checks.attachment import Attachment

A, B = "101 F.3d 202", "303 F.3d 404"
QA, QB = "the first quoted passage of text", "the second quoted passage of text"
IN_PASSAGE = (
    "See Alpha v. Beta, 101 F.3d 202, 205 (1st Cir. 1999) (“the first quoted passage of text”); "
    "Gamma v. Delta, 303 F.3d 404, 406 (2d Cir. 2001) (“the second quoted passage of text”)."
)
ID_OUTSIDE = (
    "“A quoted passage attributed to the antecedent.” Id. at 7; "
    "see also Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
)
STATUTE = (
    "The exemption covers “the application of a registered pesticide product,” "
    "42 U.S.C. § 9607(i); see Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
)
SHORT_BY_NAME = (
    "Courts agree that “a short-form quotation attributed elsewhere entirely.” "
    "Anago, 677 F.3d at 1278; see Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
)


def _moved(sentence: str, quote: str, citation: str) -> bool:
    return Attachment(sentence).decide(quote, citation)["moved"]


class TestWithholds:
    def test_cross_pairs_in_a_string_cite_are_withheld(self):
        assert _moved(IN_PASSAGE, QA, B)
        assert _moved(IN_PASSAGE, QB, A)
        d = Attachment(IN_PASSAGE).decide(QA, B)
        assert d["kind"] == "not_attached" and d["resolved"][0] == "group" and d["rule"] == "A1"

    def test_a_body_quote_belongs_to_the_first_citation_after_it(self):
        b = (
            "Courts hold that “a body quote attached to the first cite.” Alpha v. Beta, 101 F.3d "
            "202, 205 (1st Cir. 1999); see also Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
        )
        q = "a body quote attached to the first cite."
        assert not _moved(b, q, A)
        assert _moved(b, q, B)
        assert Attachment(b).decide(q, B)["rule"] == "A2"

    def test_a_short_form_naming_another_case_withholds(self):
        q = "a short-form quotation attributed elsewhere entirely."
        d = Attachment(SHORT_BY_NAME).decide(q, B)
        assert d["moved"] and d["resolved"][0] == "short_by_name"

    def test_a_later_string_cite_member_is_withheld_past_a_nested_source(self):
        fr = (
            "The complaint must “state where and when the statements were made.” Frank v. Dana, "
            "547 F.3d 564, 570 (6th Cir. 2008) (quoting Gupta v. Terra, 10 F. Supp. 2d 879, 883 "
            "(N.D. Ohio 1998)); see also Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
        )
        q = "state where and when the statements were made."
        assert not _moved(fr, q, "10 F. Supp. 2d 879")
        assert not _moved(fr, q, "547 F.3d 564")
        assert _moved(fr, q, B)


class TestKeepsTodaysBehaviour:
    """Variant 4 withholds only `group` and `short_by_name`. These must STAND."""

    def test_id_with_no_antecedent_in_the_sentence_keeps_the_accusation(self):
        d = Attachment(ID_OUTSIDE).decide("A quoted passage attributed to the antecedent.", B)
        assert d["resolved"] == ["outside", "antecedent_outside_sentence"]
        assert not d["moved"]

    def test_a_statute_anchor_keeps_the_accusation(self):
        d = Attachment(STATUTE).decide("the application of a registered pesticide product,", B)
        assert d["resolved"][0] == "noncase" and d["rule"].endswith("+A4")
        assert not d["moved"]

    def test_a_citation_before_a_body_quote_is_no_anchor(self):
        f = (
            "In Alpha v. Beta, 101 F.3d 202 (1st Cir. 1999), the court held “a body quotation "
            "that falls through.” Gamma v. Delta, 303 F.3d 404 (2d Cir. 2001)."
        )
        d = Attachment(f).decide("a body quotation that falls through.", B)
        assert d["located"] and not d["moved"] and d["rule"] is None

    def test_an_unlocated_quotation_or_citation_keeps_the_accusation(self):
        att = Attachment(IN_PASSAGE)
        assert att.decide("not in this sentence at all", B) == {
            "located": False, "moved": False, "rule": None, "resolved": None, "kind": None,
        }
        assert not att.decide(QA, "999 F.3d 1")["moved"]


class TestNeverTouchesTheOwnPair:
    def test_own_pairs_stay(self):
        assert not _moved(IN_PASSAGE, QA, A)
        assert not _moved(IN_PASSAGE, QB, B)

    def test_a_citation_nested_in_the_chain_is_attached(self):
        n = (
            "Carr v. Dunn, 5 F.4th 6, 9 (3d Cir. 2021) (quoting Ex v. Why, 7 U.S. 8, 10 (1990), "
            "“a nested quoted passage here”)."
        )
        q = "a nested quoted passage here"
        assert not _moved(n, q, "5 F.4th 6")
        d = Attachment(n).decide(q, "7 U.S. 8")
        assert not d["moved"] and d["kept_by"] == "nested_in_chain"

    def test_id_quoting_keeps_the_quoted_source(self):
        pio = (
            "“A quoted passage that originates in the quoted source.” Id. (quoting Pio v. Neer, "
            "47 B.R. 624, 628 (Bankr. N.D. Ill. 1985))."
        )
        assert not _moved(pio, "A quoted passage that originates in the quoted source.", "47 B.R. 624")

    @pytest.mark.parametrize(
        "sentence,quote,citation",
        [
            ("An importer can invoke the court’s “residual jurisdiction over the importer’s claims” "
             "if relief under § 1581(a) is unavailable. ARP Materials v. United States, 47 F.4th "
             "1370, 1379 (Fed. Cir. 2022).",
             "residual jurisdiction over the importer’s claims", "47 F.4th 1370"),
            ("The court must ensure “the parties are properly aligned by their interests.” "
             "Cleveland v. Deutsche Bank Tr. Co., 621 F.3d 554, 559 (6th Cir. 2010).",
             "the parties are properly aligned by their interests.", "621 F.3d 554"),
            ("The harm is irreparable “only where the loss threatens the very existence of the "
             "business.” App.734, 735 (citing Wisconsin Gas Co. v. FERC, 758 F.2d 669, 674 (D.C. "
             "Cir. 1985)).",
             "only where the loss threatens the very existence of the business.", "758 F.2d 669"),
            ("New York v. Salazar, 701 F. Supp. 2d 224, 234 (N.D.N.Y. 2010), aff’d, 2011 WL "
             "1938232 (N.D.N.Y. Mar. 8, 2011) (FOIA and discovery “are intellectually distinct in "
             "every respect”).",
             "are intellectually distinct in every respect", "701 F. Supp. 2d 224"),
            ("Baruxen v. Hacker, 2025 IL App (5th) 240701, ¶13, 263 N.E.3d 95, 100 (“Attorney "
             "fees and costs are narrowly read”).",
             "Attorney fees and costs are narrowly read", "2025 IL App (5th) 240701"),
        ],
        ids=["bare-section", "tr-co-name", "record-pin", "subsequent-history", "para-pin"],
    )
    def test_the_class_i_token_fixes(self, sentence, quote, citation):
        assert not _moved(sentence, quote, citation)
