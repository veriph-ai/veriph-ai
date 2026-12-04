"""Rule U covers unmarked small wording changes.

The cases are fire-tests: twelve for U and twelve for A5, judged at the rule on
the output of chain C′ exactly as the harness judged them.
"""
import pytest

import beacon.checks.quote_integrity as QI

SRC = [("The court held that the statute applies to every contract made in the state after the date of enactment, and not before.", "lead")]
SRC_E = [("The court held that the statute applies to every contract . . . made in the state after the date of enactment, and not before.", "lead")]
SRC_E_OUT = [("The court held . . . that the statute applies to every contract made in the state after the date of enactment, and not before.", "lead")]
SRC_O = [("Sovereign Bank v. Club, 533 F.3d 162 (3d Cir. 2008) (tjhe allegation in the amended complaint is a binding judicial admission). Parilla.", "lead")]
SRC_O_THEN = [("Then the court ruled. Then we held. Sovereign Bank 533 F.3d 162 then allegation in the amended complaint is a binding judicial admission. Parilla.", "lead")]
SRC_O_ED2 = [("Sovereign Bank v. Club, 533 F.3d 162 (3d Cir. 2008) (tjhhe allegation in the amended complaint is a binding judicial admission). Parilla.", "lead")]
SRC_N = [("Briefs were filed for amicus curiae the Complex Insurance Claims Litigation Association urging affirmance.", "lead")]
Q_HDR = "the statute applies to every contract\n\n27\n\n\fCase: 25-1, 04/13/2026, DktEntry: 14.1, Page 35 of 57\n\nmade in the state after the date"
PUNCT = QI._U_PUNCT


def _u(raw, src):
    q, ts = QI._typography(raw, src)
    return QI._u_rule(raw, q, ts)


BASE_CASES = [
    ("exact words, punctuation differs", "the statute applies, to every contract made in the state after the date", True),
    ("article added", "the statute applies to every the contract made in the state after the date", True),
    ("article swapped", "the statute applies to every contract made in a state after the date", True),
    ("article dropped", "the statute applies to every contract made in state after the date", True),
    ("ellipsis gratuitous", "court held that the statute applies to every contract . . . made in the state after the date of enactment", True),
    ("ellipsis leaves a fragment under 6 content words", "the statute applies to every contract . . . made in the state after the date", False),
    ("content substituted", "the statute applies to every contract signed in the state after the date", False),
    ("not inserted", "the statute applies to not every contract made in the state after the date", False),
    ("content deleted", "the statute applies to every contract in the state after the date", False),
    ("mixed", "the statute applies to every the contract signed in the state after the date", False),
    ("source words past right edge ignored", "court held that the statute applies to every contract made in the", True),
    ("too short", "applies to every contract made", False),
]


@pytest.mark.parametrize("name,raw,want", BASE_CASES, ids=[c[0] for c in BASE_CASES])
def test_u_clears_only_small_changes(name, raw, want):
    u = _u(raw, SRC)
    assert bool(u) == want
    if u:
        assert u[0] is QI.MatchTier.NORMALISED and u[1].startswith(QI._U_NOTE) and u[2] == "lead"


A5_CASES = [
    ("N fires on an organization's name", "Amicus Curiae Complex Insurance Claims Litigation Association", SRC_N, False, None, None),
    ("N does not fire on a sentence", "the statute applies to every contract made in the state after the date", SRC, True, PUNCT, None),
    ("E fires: source mark inside, quotation without it", "the statute applies to every contract made in the state after the date", SRC_E, True, QI._U_E_NOTE, PUNCT),
    ("E does not fire: the quotation shows the mark", "court held that the statute applies to every contract . . . made in the state after the date of enactment", SRC_E, True, None, QI._U_E_NOTE),
    ("E does not fire: source mark outside the span", "that the statute applies to every contract made in the state after the date", SRC_E_OUT, True, None, QI._U_E_NOTE),
    ("O fires: 'tjhe' next to an added 'the'", "the allegation in the amended complaint is a binding judicial admission", SRC_O, True, "appears damaged here ('tjhe' where the quotation has 'the')", "has 'the' where"),
    ("O does not fire: 'then' recurs in the opinion", "the allegation in the amended complaint is a binding judicial admission", SRC_O_THEN, True, "has 'the' where the cited opinion's text does not", "damaged"),
    ("O does not fire: edit distance 2", "the allegation in the amended complaint is a binding judicial admission", SRC_O_ED2, True, "has 'the' where the cited opinion's text does not", "damaged"),
    ("D fires: the brief's page header inside the quotation", Q_HDR, SRC, True, QI._U_D_NOTE, None),
    ("D does not fire without a header", "the statute applies to every contract made in the state after the date", SRC, True, None, QI._U_D_NOTE),
    ("F: an added article in the new wording", "the statute applies to every the contract made in the state after the date", SRC, True, "small wording difference — the quotation has 'the' where the cited opinion's text does not", "unmarked"),
    ("F: punctuation-only note unchanged", "the statute applies, to every contract made in the state after the date", SRC, True, "U-note: " + PUNCT, "small wording"),
]


@pytest.mark.parametrize("name,raw,src,want,must,mustnot", A5_CASES, ids=[c[0] for c in A5_CASES])
def test_a5_note_fixes(name, raw, src, want, must, mustnot):
    u = _u(raw, src)
    assert bool(u) == want
    note = u[1] if u else ""
    if must:
        assert must in note
    if mustnot:
        assert mustnot not in note


def test_best_match_gives_a_miss_to_u():
    raw = "the statute applies to every contract made in a state after the date"
    assert QI._rank_match(*QI._typography(raw, SRC))[0] in QI._ABSENCE_TIERS
    tier, expl, ot = QI._best_match(raw, SRC)
    assert tier is QI.MatchTier.NORMALISED and expl.startswith(QI._U_NOTE) and ot == "lead"


def test_best_match_keeps_a_content_change_a_miss():
    raw = "the statute applies to every contract signed in the state after the date"
    assert QI._best_match(raw, SRC)[0] in QI._ABSENCE_TIERS


def test_u_does_not_touch_a_match():
    raw = "the statute applies to every contract made in the state after the date"
    tier, expl, _ = QI._best_match(raw, SRC)
    assert tier not in QI._ABSENCE_TIERS and QI._U_NOTE not in expl


def test_closing_sentence_text():
    t = QI.QUOTE_NOTE_TEXT[QI.QuoteNote.MARKS_NOT_PLACED]
    assert t.endswith(QI._U_CLOSE_OLD)
    assert not QI.QUOTE_NOTE_TEXT[QI.QuoteNote.MARKS_OMITTED_UNNOTED].endswith(QI._U_CLOSE_OLD)
