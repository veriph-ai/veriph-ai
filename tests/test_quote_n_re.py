"""N_re: In re / Ex parte / ex rel. / et al. read as names.

Names are drawn from the same set as the prose cases; the prose cases are its 10
must-clear sentences; the residual case is a declared gap, not a target.
"""
import pytest

import beacon.checks.quote_integrity as QI

NAMES = [
    "In re Disciplinary Action Against Dwyer",
    "Robinson-Vinegar (In re Robinson-Vinegar)",
    "STATE ex rel. OKLAHOMA BAR ASSOCIATION",
    "People ex rel. Wakefield Apartment Corp",
    "Ex parte Young",
    "Tennessee Board of Parole and Pardons, et al",
    "IN RE ESTATE OF JONES",
    "EX PARTE MILLIGAN",
]

PROSE = [
    "the parties re filed the motion and the court ex parte granted it",
    "counsel moved ex parte for a stay and the clerk re docketed the order",
    "the relator brought the action ex rel the state and was joined by others",
    "plaintiffs et al. were served at the address listed in the complaint",
    "the court considered the matter ex parte and ruled on the papers alone",
    "we re examine the record and find no error in the ruling below",
    "the motion was heard ex parte without notice to the other side",
    "defendants et al. did not respond to the discovery requests in time",
    "the application was made ex parte and granted the same afternoon",
    "the agency re opened the file after the remand order issued",
]


@pytest.mark.parametrize("name", NAMES)
def test_particle_names_are_name_shaped(name):
    assert QI._u_name_shaped(name)


@pytest.mark.parametrize("text", PROSE)
def test_lowercase_prose_with_particles_is_not(text):
    assert not QI._u_name_shaped(text)


def test_residual_gap_stays_not_a_name():
    # Declared limit: a lowercase content word ("between") still breaks the name.
    assert not QI._u_name_shaped("In re the Arbitration between Strausberg & Moving Picture Machine Operators Union Local 306")


def test_landed_n_names_unchanged():
    assert QI._u_name_shaped("Sovereign Bank v. Club")
    assert not QI._u_name_shaped("the allegation in the amended complaint")


def test_glue_is_landed_n_plus_six():
    # The full set, so it fails if the six are missing (a set difference passed before N_re).
    assert QI._U_GLUE == {
        "of", "the", "and", "for", "in", "on", "at", "to", "a", "an", "v", "vs", "de", "la",
        "re", "parte", "ex", "rel", "et", "al"}
