"""Which sub-opinion a representational check reads.

A cluster holds the court's opinion alongside concurrences and dissents. The
loader kept the longest text, on the stated assumption that "the majority is
normally the longest and the one a brief characterises."

That assumption was measured against 250,001 bulk rows on 2026-07-28
(`evals/audit_opinion_selection.py`): across 10,847 multi-opinion clusters the
longest text was a *separate writing* in **21.6%** of them — 1,576 dissents, 447
concurrences, 203 concurrences-in-part. So roughly one multi-opinion case in
five was adjudicated against something that is not the holding, with nothing in
the output saying so. That is worse than a retrieval failure: a confident wrong
verdict on correctly-retrieved text.

Selection is by opinion type now, length only breaking ties within a type, and
what was read travels to the verifier and onto the finding.
"""

from __future__ import annotations

from beacon.groundtruth.courtlistener import Resolution
from beacon.groundtruth.local_store import (
    UNKNOWN_OPINION_RANK,
    LocalOpinionStore,
    is_court_opinion,
    opinion_rank,
)
from beacon.schema import Authority, CheckClass, Determination, Finding

# --- ranking -----------------------------------------------------------------


def test_the_courts_own_opinion_outranks_separate_writings():
    assert opinion_rank("020lead") < opinion_rank("030concurrence")
    assert opinion_rank("020lead") < opinion_rank("040dissent")
    assert opinion_rank("010combined") < opinion_rank("035concurrenceinpart")


def test_separate_writings_are_not_the_courts_opinion():
    assert not is_court_opinion("030concurrence")
    assert not is_court_opinion("040dissent")
    assert not is_court_opinion("035concurrenceinpart")


def test_trial_court_opinions_are_the_courts_opinion():
    """13,290 rows in the audit sample; a rank threshold misclassified them."""
    assert is_court_opinion("100trialcourt")


def test_unknown_type_is_not_asserted_to_be_the_holding():
    assert not is_court_opinion(None)
    assert not is_court_opinion("")
    assert opinion_rank(None) == UNKNOWN_OPINION_RANK


def test_unknown_sorts_below_the_court_and_above_a_known_dissent():
    """Unknown is missing knowledge, not evidence that the text is a dissent."""
    assert opinion_rank("020lead") < opinion_rank(None) < opinion_rank("040dissent")


# --- storage -----------------------------------------------------------------


def _store(tmp_path) -> LocalOpinionStore:
    return LocalOpinionStore(tmp_path / "c.sqlite")


def test_a_long_dissent_does_not_displace_a_short_majority(tmp_path):
    """The Graham shape: the separate writing is the longer text."""
    store = _store(tmp_path)
    store._flush_opinions(
        [
            (1, "Short majority.", "020lead", opinion_rank("020lead")),
            (1, "A very long dissent " * 50, "040dissent", opinion_rank("040dissent")),
        ]
    )
    assert store.opinion_text(1) == "Short majority."
    assert store.opinion_type(1) == "020lead"


def test_order_of_arrival_does_not_matter(tmp_path):
    store = _store(tmp_path)
    store._flush_opinions(
        [(2, "A very long dissent " * 50, "040dissent", opinion_rank("040dissent"))]
    )
    store._flush_opinions([(2, "Short majority.", "020lead", opinion_rank("020lead"))])
    assert store.opinion_type(2) == "020lead"


def test_length_still_breaks_ties_within_one_type(tmp_path):
    store = _store(tmp_path)
    store._flush_opinions(
        [
            (3, "Short.", "020lead", opinion_rank("020lead")),
            (3, "Longer opinion text.", "020lead", opinion_rank("020lead")),
        ]
    )
    assert store.opinion_text(3) == "Longer opinion text."


def test_a_typed_opinion_replaces_an_untyped_one(tmp_path):
    """An existing corpus improves as it is re-loaded, without a rebuild."""
    store = _store(tmp_path)
    store._db.execute(
        "INSERT INTO opinion_text(cluster_id, plain_text) VALUES (4, ?)",
        ("Legacy text of unknown provenance.",),
    )
    store._db.commit()
    assert store.opinion_type(4) is None

    store._flush_opinions([(4, "Majority.", "020lead", opinion_rank("020lead"))])
    assert store.opinion_type(4) == "020lead"


def test_a_dissent_does_not_replace_an_untyped_row(tmp_path):
    """Unknown outranks a known dissent, so the legacy text is left alone."""
    store = _store(tmp_path)
    store._db.execute(
        "INSERT INTO opinion_text(cluster_id, plain_text) VALUES (5, ?)",
        ("Legacy text.",),
    )
    store._db.commit()
    store._flush_opinions([(5, "Dissent " * 99, "040dissent", opinion_rank("040dissent"))])
    assert store.opinion_text(5) == "Legacy text."


def test_migration_is_idempotent_on_an_existing_corpus(tmp_path):
    path = tmp_path / "c.sqlite"
    LocalOpinionStore(path).close()
    store = LocalOpinionStore(path)  # re-open runs _migrate again
    columns = {r[1] for r in store._db.execute("PRAGMA table_info(opinion_text)")}
    assert {"opinion_type", "type_rank"} <= columns


# --- what the check reports --------------------------------------------------


def test_provenance_names_the_court_opinion():
    r = Resolution(found=True, full_text="x", opinion_type="020lead")
    assert "opinion of the court" in r.opinion_provenance


def test_provenance_flags_a_separate_writing_loudly():
    r = Resolution(found=True, full_text="x", opinion_type="040dissent")
    assert "SEPARATE WRITING" in r.opinion_provenance


def test_provenance_admits_when_the_corpus_did_not_record_it():
    r = Resolution(found=True, full_text="x", opinion_type=None)
    assert "not recorded" in r.opinion_provenance


def test_the_finding_carries_the_sub_opinion_structurally():
    """Prose in `basis` cannot be acted on; nothing downstream reads it."""
    finding = Finding(
        check=CheckClass.HOLDING_MISREPRESENTATION,
        determination=Determination.VERIFIED,
        summary="s",
        basis="b",
        checked_against=[Authority(citation="1 U.S. 1", retrieved_from="cl")],
        source_opinion_type="040dissent",
    )
    assert finding.source_opinion_type == "040dissent"
    assert not is_court_opinion(finding.source_opinion_type)
