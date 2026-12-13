"""The decided year is read from an opinion head with CRLF line ends (outside pass, claim 7).

A U.S. cite counts as the opinion's own only when it closes its line. That test allowed only
LF, so the same head with CR LF gave no year. Made-up head.
"""

import pytest

from beacon.decided_line import decided_year_from_texts

HEAD = ["BROWN v. BOARD OF EDUCATION", "347 U.S. 483 (1954)", "",
        "MR. CHIEF JUSTICE WARREN delivered the opinion of the Court."]


@pytest.mark.parametrize("eol", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_7_the_decided_year_is_read_from_a_head_with_either_line_end(eol):
    assert decided_year_from_texts([eol.join(HEAD)]) == 1954


def test_7_a_lone_cr_and_a_cite_inside_a_sentence_still_give_none():
    assert decided_year_from_texts(["\r".join(HEAD)]) is None
    assert decided_year_from_texts(["Applying Iqbal, 556 U.S. 662 (2009), we affirm.\r\nMore."]) is None
