"""The name comparison, widened by shape — and the arm that bounds it.

71-88 of 277 appellate name false flags were measured as normalization
the labeler had and `names_agree` did not. The widening is leniency at a
function with two consumers of opposite polarity (the existence clear and the
name confirmation), so every rule here carries its negative, and the arm below
pins what must NOT move: a misspelling stays caught, a bare word is never
expanded, the initialism test never sees an expansion.
"""

from __future__ import annotations

import pytest

from beacon.names import names_agree, party_tokens


# ------------------------------------------------------------ the shapes, from the 277


@pytest.mark.parametrize(
    "brief, record",
    [
        ("Meinhold v. Dep't of Def.", "Meinhold v. United States Department of Defense"),  # table, apostrophe
        ("United States v. Chem. Found.", "United States v. Chemical Foundation, Inc."),  # table, period
        ("Ervin v. OS Rest. Servs., Inc.", "Ervin v. OS Restaurant Services, Inc."),  # table plural
        ("Coro, Inc. v. F.T.C.", "Coro, Inc. v. Federal Trade Commission"),  # internal periods -> initialism
        ("Appalachian Power Co. v. E.P.A", "Appalachian Power Co v. EPA"),
        ("Oshana v. Coca–Cola Co.", "Carol B. Oshana v. Coca-Cola Company"),  # en dash vs hyphen
        ("Rockwell Int’l Corp. v. U.S.", "Rockwell International Corporation v. The United States"),  # U.S.
        ("Constien v. U.S.", "Constien v. United States"),
        ("Tucker v. Comm’r", "Tucker v. Commissioner"),
        ("Goodman v. Pa. Tpk. Comm'n", "Goodman v. Pennsylvania Turnpike Commission"),
        ("Manpower, Inc. v. Ins. Co. of Pa.", "Manpower, Incorporated v. Insurance Company of Pennsylvania"),
    ],
)
def test_an_abbreviated_form_meets_its_spelled_out_record(brief, record):
    assert names_agree(brief, record)


# ------------------------------------------------------------ the arm: what must not move


@pytest.mark.parametrize(
    "brief, record",
    [
        ("Law v. Siegal", "Law v. Siegel"),  # confirmed errors: still caught
        ("Rogers v. Bryant", "Michael Rodgers v. Bill Bryant"),
        ("Atksinon v. Sinclair Refining Co.", "Atkinson v. Sinclair Refining Co."),
        ("Curly v. Dean", "Curley v. Dean"),
        ("Heckler v. Matthews", "Heckler v. Mathews"),
        ("Smith v. Found", "Smith v. Foundation"),  # a BARE word is never expanded
        ("Smith v. Rest", "Smith v. Restaurant"),
        ("United States v. Zubia-Torres", "Cohen v. Lopez"),  # a different case stays different
    ],
)
def test_the_widening_does_not_reach_a_misspelling_or_a_bare_word(brief, record):
    assert not names_agree(brief, record)


def test_expansions_never_enter_the_initialism_test():
    """`Federal Deposit Insurance Corp.` is four words to `FDIC`'s four letters.
    Adding `corporation` beside `corp` made it five and un-cleared a correct
    citation on the eval corpus (2026-09-02). The stems carry the initialism;
    the expansions join only the intersection."""
    assert party_tokens("Federal Deposit Insurance Corp.") == {"federal", "deposit", "insurance", "corp"}
    assert names_agree("Landry v. FDIC", "Landry v. Federal Deposit Insurance Corp.")


def test_tokens_by_shape():
    assert party_tokens("Dep't of Def.") == {"dept", "def"}
    assert party_tokens("F.T.C.") == {"ftc"}
    assert party_tokens("Coca–Cola Co.") == {"coca", "cola"}
    assert party_tokens("U.S.") == {"united", "states"}
    assert party_tokens("Found") == {"found"}


# ------------------------------------------------------------ accepted hazard, measured


def test_accepted_hazard_a_sovereign_ex_rel_side_agrees_on_the_sovereign_alone():
    """ACCEPTED.

    A qui tam action and a direct government action against the same defendant are
    different cases, and this pair clears on `united`/`states`. It is pinned rather
    than fixed because narrowing it costs more than it saves: on the eval corpus
    (831 docs, local store) 28 of 336 ex rel. comparisons
    cleared this way, 53 findings, and every one read — by caption, same-lineage —
    as the right case short-cited (*Shaughnessy v. United States*, *Sweezy v. New
    Hampshire*, *Near v. Minnesota*). Narrowing would accuse those briefs.
    If this fails, someone narrowed it: re-measure before accepting the change.
    """
    assert names_agree("United States ex rel. Jones v. Acme Corp.", "United States v. Acme Corp.")
    assert names_agree("Shaughnessy v. United States", "Shaughnessy v. United States Ex Rel. Mezei")
