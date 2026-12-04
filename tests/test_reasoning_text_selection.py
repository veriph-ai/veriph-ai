"""Which sub-opinion a holding check reads — and why neither simple rule works.

Longest-wins loses the answer when the longest text is also the one truncation
cuts. On *United States v. Pack*, 612 F.3d 341:

    020lead       67,893 chars   disputed language at 54,121  (inside 60,000)
    010combined   98,807 chars   disputed language at 70,620  (outside)

Longest-wins picked `010combined`, the check never saw the sentence, and reported
it absent. But rank-wins re-breaks *Thai v. Ashcroft*, whose `020lead` is a
516-character stub — a check that reads the stub reasons about a case it cannot see.

So: highest RANK among texts that are actually SUBSTANTIVE, falling back to longest
when none is. A stub loses on substance; a real lead opinion wins on provenance.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from beacon.groundtruth.courtlistener import Resolution


def _res(subs):
    return Resolution(found=True, sub_opinions=subs)


REASONING = (
    "We hold that the district court did not abuse its discretion. "
    "Accordingly the judgment is affirmed. " * 40
)


def test_a_substantive_lead_beats_a_longer_combined():
    """Pack. The lead is shorter and is the court's own opinion."""
    lead = REASONING + "X" * 3_000
    combined = REASONING + "Y" * 40_000
    r = _res([(lead, "020lead"), (combined, "010combined")])
    assert r.best_reasoning_text == lead


def test_a_stub_lead_loses_to_a_substantive_combined():
    """Thai v. Ashcroft. The lead is a 516-char stub and must not win."""
    stub = "Affirmed for the reasons stated below."
    combined = REASONING + "Y" * 20_000
    r = _res([(stub, "020lead"), (combined, "010combined")])
    assert r.best_reasoning_text == combined


def test_a_dissent_never_wins_on_length_alone():
    """A dissent is not the court's holding, however long it runs."""
    lead = REASONING + "X" * 3_000
    dissent = REASONING + "Z" * 60_000
    r = _res([(lead, "020lead"), (dissent, "040dissent")])
    assert r.best_reasoning_text == lead


def test_falls_back_to_longest_when_nothing_is_substantive():
    a, b = "Affirmed.", "Reversed and remanded for further proceedings."
    r = _res([(a, "020lead"), (b, "010combined")])
    assert r.best_reasoning_text == b
